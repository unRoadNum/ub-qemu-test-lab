/*
 * Same-guest loopback helper for an import with OBMM_IMPORT_FLAG_NUMA_REMOTE.
 *
 * Copied from experiments/loopback-allow-mmap/obmm_stage3_helper.c.
 * export, fill, unimport, and unexport are unchanged. Export stays
 * ALLOW_MMAP. Import uses NUMA_REMOTE with numa_id -1 and prints the node
 * OLK-6.6 obmm_import() writes back. compare-node maps the export shmdev,
 * binds anonymous memory to that node, faults the pages in, and compares.
 *
 * ioctl layouts match include/uapi/ub/obmm.h (oe2403sp4 / OLK-6.6).
 * Callers pass live export / control-plane values on the command line.
 * Length is a command-line argument. The export default remains 2 MiB.
 *
 * Build on aarch64 Guest:
 *   gcc -O2 -Wall -o obmm_remote_numa_helper obmm_remote_numa_helper.c
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <unistd.h>

#define OBMM_MAX_LOCAL_NUMA_NODES 16

#define OBMM_EXPORT_FLAG_ALLOW_MMAP 0x1UL
/* ALLOW_MMAP stays 0x1. This helper's import uses NUMA_REMOTE instead. */
#define OBMM_IMPORT_FLAG_ALLOW_MMAP 0x1UL
/* include/uapi/ub/obmm.h (OLK-6.6) */
#define OBMM_IMPORT_FLAG_NUMA_REMOTE 0x4UL

_Static_assert(OBMM_IMPORT_FLAG_ALLOW_MMAP == 0x1UL, "ALLOW_MMAP is 0x1");
_Static_assert(OBMM_IMPORT_FLAG_NUMA_REMOTE == 0x4UL, "NUMA_REMOTE is 0x4");

#ifndef MPOL_BIND
#define MPOL_BIND 2
#endif

/* Kernel get_nodes() decrements maxnode, then copies that many bits.
 * A mask this wide still contains the caller's node bit.
 */
#define NODE_MASK_BITS 4096

struct obmm_cmd_export {
	uint64_t size[OBMM_MAX_LOCAL_NUMA_NODES];
	uint64_t length;
	uint64_t flags;
	uint64_t uba;
	uint64_t mem_id;
	uint32_t tokenid;
	int32_t pxm_numa;
	uint16_t priv_len;
	uint16_t vendor_len;
	uint8_t deid[16];
	uint8_t seid[16];
	const void *vendor_info;
	const void *priv;
} __attribute__((aligned(8)));

struct obmm_cmd_unexport {
	uint64_t mem_id;
	uint64_t flags;
} __attribute__((aligned(8)));

struct obmm_cmd_import {
	uint64_t flags;
	uint64_t mem_id;
	uint64_t addr;
	uint64_t length;
	uint32_t tokenid;
	uint32_t scna;
	uint32_t dcna;
	int32_t numa_id;
	uint16_t priv_len;
	uint8_t base_dist;
	uint8_t deid[16];
	uint8_t seid[16];
	const void *priv;
} __attribute__((aligned(8)));

struct obmm_cmd_unimport {
	uint64_t mem_id;
	uint64_t flags;
} __attribute__((aligned(8)));

#define OBMM_CMD_EXPORT   _IOWR('x', 0, struct obmm_cmd_export)
#define OBMM_CMD_IMPORT   _IOWR('x', 1, struct obmm_cmd_import)
#define OBMM_CMD_UNEXPORT _IOW('x', 2, struct obmm_cmd_unexport)
#define OBMM_CMD_UNIMPORT _IOW('x', 3, struct obmm_cmd_unimport)

#define DEV_PATH "/dev/obmm"
#define DEFAULT_SIZE 0x200000UL
#define MARKER "STAGE3-LB"

static uint64_t parse_u64(const char *s, const char *name)
{
	char *end = NULL;
	unsigned long long v;

	if (!s || !*s) {
		fprintf(stderr, "missing %s\n", name);
		exit(2);
	}
	errno = 0;
	v = strtoull(s, &end, 0);
	if (errno || end == s || (end && *end)) {
		fprintf(stderr, "invalid %s: %s\n", name, s);
		exit(2);
	}
	return (uint64_t)v;
}

static void usage(const char *argv0)
{
	fprintf(stderr,
		"usage:\n"
		"  %s export [--size BYTES]\n"
		"  %s fill <mem_id> <size> [marker]\n"
		"  %s import --addr HPA --length SIZE --tokenid T --scna S --dcna D\n"
		"  %s compare <export_mem_id> <import_mem_id> <size>\n"
		"  %s compare-node <export_mem_id> <returned_numa_id> <size>\n"
		"  %s unimport <mem_id>\n"
		"  %s unexport <mem_id>\n"
		"\n"
		"Import sets OBMM_IMPORT_FLAG_NUMA_REMOTE and numa_id -1.\n"
		"compare-node maps the export shmdev, mbinds anonymous memory to\n"
		"the returned numa id, faults those pages in, and byte-compares.\n"
		"Pass live HPA/UBA/tokenid/CNA values. Length is a command-line argument.\n",
		argv0, argv0, argv0, argv0, argv0, argv0, argv0);
}

static int32_t parse_i32(const char *s, const char *name)
{
	char *end = NULL;
	long v;

	if (!s || !*s) {
		fprintf(stderr, "missing %s\n", name);
		exit(2);
	}
	errno = 0;
	v = strtol(s, &end, 0);
	if (errno || end == s || (end && *end) ||
	    v < (-2147483647L - 1) || v > 2147483647L) {
		fprintf(stderr, "invalid %s: %s\n", name, s);
		exit(2);
	}
	return (int32_t)v;
}

static int open_ctrl(void)
{
	int fd = open(DEV_PATH, O_RDWR);

	if (fd < 0) {
		perror("open /dev/obmm");
		exit(1);
	}
	return fd;
}

static int open_shm(uint64_t mem_id, int *fd_out, char *path, size_t path_len)
{
	int fd;

	snprintf(path, path_len, "/dev/obmm_shmdev%" PRIu64, mem_id);
	fd = open(path, O_RDWR);
	if (fd < 0) {
		fprintf(stderr, "open %s: %s\n", path, strerror(errno));
		return -1;
	}
	*fd_out = fd;
	return 0;
}

static int cmd_export(int argc, char **argv)
{
	struct obmm_cmd_export exp;
	uint64_t size = DEFAULT_SIZE;
	int fd, i;
	char path[64];

	for (i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--size") && i + 1 < argc) {
			size = parse_u64(argv[++i], "size");
		} else {
			fprintf(stderr, "unknown export arg: %s\n", argv[i]);
			return 2;
		}
	}
	if (size == 0 || (size % DEFAULT_SIZE) != 0) {
		fprintf(stderr, "size must be a positive multiple of 2MiB\n");
		return 2;
	}

	memset(&exp, 0, sizeof(exp));
	exp.length = 1;
	exp.pxm_numa = 0;
	exp.size[0] = size;
	exp.flags = OBMM_EXPORT_FLAG_ALLOW_MMAP;

	fd = open_ctrl();
	if (ioctl(fd, OBMM_CMD_EXPORT, &exp) < 0) {
		fprintf(stderr, "EXPORT fail: %s\n", strerror(errno));
		close(fd);
		return 1;
	}
	close(fd);

	snprintf(path, sizeof(path), "/dev/obmm_shmdev%" PRIu64, (uint64_t)exp.mem_id);
	printf("EXPORT ok mem_id=%" PRIu64 " uba=0x%" PRIx64 " tokenid=%u size=0x%" PRIx64 " shmdev=%s\n",
	       (uint64_t)exp.mem_id, (uint64_t)exp.uba, exp.tokenid,
	       (uint64_t)exp.size[0], path);
	/* machine-readable lines for the orchestrator */
	printf("mem_id=%" PRIu64 "\n", (uint64_t)exp.mem_id);
	printf("uba=0x%" PRIx64 "\n", (uint64_t)exp.uba);
	printf("tokenid=%u\n", exp.tokenid);
	printf("size=0x%" PRIx64 "\n", (uint64_t)exp.size[0]);
	printf("shmdev=%s\n", path);
	return 0;
}

static int cmd_fill(int argc, char **argv)
{
	uint64_t mem_id, size, off;
	const char *marker = MARKER;
	char path[64];
	int shm;
	void *p;
	size_t mlen;

	if (argc < 2) {
		usage("obmm_remote_numa_helper");
		return 2;
	}
	mem_id = parse_u64(argv[0], "mem_id");
	size = parse_u64(argv[1], "size");
	if (argc >= 3)
		marker = argv[2];
	mlen = strlen(marker);
	if (mlen == 0 || mlen > 64) {
		fprintf(stderr, "bad marker\n");
		return 2;
	}
	if (open_shm(mem_id, &shm, path, sizeof(path)) < 0)
		return 1;
	p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, shm, 0);
	if (p == MAP_FAILED) {
		perror("mmap export");
		close(shm);
		return 1;
	}
	memset(p, 0, size);
	memcpy(p, marker, mlen);
	/* fill the rest with a deterministic pattern so full-compare is meaningful */
	for (off = mlen; off < size; off++)
		((unsigned char *)p)[off] = (unsigned char)(0xA5 ^ (off & 0xff));
	msync(p, size, MS_SYNC);
	printf("FILL ok mem_id=%" PRIu64 " size=0x%" PRIx64 " marker=%s first8=",
	       mem_id, size, marker);
	fwrite(p, 1, 8 < size ? 8 : size, stdout);
	printf("\n");
	munmap(p, size);
	close(shm);
	return 0;
}

static int cmd_import(int argc, char **argv)
{
	struct obmm_cmd_import cmd;
	uint64_t addr = 0, length = 0;
	uint32_t tokenid = 0, scna = 0, dcna = 0;
	int have_addr = 0, have_len = 0, have_tid = 0, have_scna = 0, have_dcna = 0;
	int fd, i;

	for (i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--addr") && i + 1 < argc) {
			addr = parse_u64(argv[++i], "addr");
			have_addr = 1;
		} else if (!strcmp(argv[i], "--length") && i + 1 < argc) {
			length = parse_u64(argv[++i], "length");
			have_len = 1;
		} else if (!strcmp(argv[i], "--tokenid") && i + 1 < argc) {
			tokenid = (uint32_t)parse_u64(argv[++i], "tokenid");
			have_tid = 1;
		} else if (!strcmp(argv[i], "--scna") && i + 1 < argc) {
			scna = (uint32_t)parse_u64(argv[++i], "scna");
			have_scna = 1;
		} else if (!strcmp(argv[i], "--dcna") && i + 1 < argc) {
			dcna = (uint32_t)parse_u64(argv[++i], "dcna");
			have_dcna = 1;
		} else {
			fprintf(stderr, "unknown import arg: %s\n", argv[i]);
			return 2;
		}
	}
	if (!(have_addr && have_len && have_tid && have_scna && have_dcna)) {
		fprintf(stderr,
			"import requires --addr --length --tokenid --scna --dcna "
			"(all from live export / topology / control-plane return)\n");
		return 2;
	}
	if (addr == 0) {
		fprintf(stderr, "addr must not be 0 (PA=0 unexpected)\n");
		return 2;
	}

	memset(&cmd, 0, sizeof(cmd));
	cmd.flags = OBMM_IMPORT_FLAG_NUMA_REMOTE;
	/* memset leaves 0. Node 0 is local, and add_memory_remote rejects it.
	 * -1 asks the kernel to choose a remote node.
	 */
	cmd.numa_id = -1;
	cmd.addr = addr;
	cmd.length = length;
	cmd.tokenid = tokenid;
	cmd.scna = scna;
	cmd.dcna = dcna;

	printf("IMPORT try scna=0x%x dcna=0x%x addr=0x%" PRIx64
	       " length=0x%" PRIx64 " tokenid=%u flags=0x%" PRIx64
	       " numa_id=%d\n",
	       scna, dcna, addr, length, tokenid, (uint64_t)cmd.flags, cmd.numa_id);
	fflush(stdout);

	fd = open_ctrl();
	if (ioctl(fd, OBMM_CMD_IMPORT, &cmd) < 0) {
		fprintf(stderr, "IMPORT fail: %s\n", strerror(errno));
		close(fd);
		return 1;
	}
	close(fd);

	/* NUMA_REMOTE does not allow shmdev mmap. obmm_import() writes the
	 * chosen node back into cmd.numa_id.
	 */
	printf("IMPORT ok mem_id=%" PRIu64 " numa_id=%d\n",
	       (uint64_t)cmd.mem_id, cmd.numa_id);
	printf("mem_id=%" PRIu64 "\n", (uint64_t)cmd.mem_id);
	printf("numa_id=%d\n", cmd.numa_id);
	return 0;
}

/* A load of fresh anonymous memory hits the shared zero page and does not
 * allocate. Store once per page so the fault comes from the bound node.
 */
static void fault_in_pages(unsigned char *p, uint64_t size)
{
	long page = sysconf(_SC_PAGESIZE);
	uint64_t off;

	if (page <= 0)
		page = 4096;
	for (off = 0; off < size; off += (uint64_t)page)
		((volatile unsigned char *)p)[off] =
			((volatile unsigned char *)p)[off];
}

static int bind_to_node(void *addr, uint64_t len, int node)
{
	unsigned long mask[NODE_MASK_BITS / (8 * sizeof(unsigned long))];
	long ret;

	if (node < 0 || node >= NODE_MASK_BITS - 1) {
		fprintf(stderr, "numa id %d out of range\n", node);
		return -1;
	}
	memset(mask, 0, sizeof(mask));
	mask[node / (8 * sizeof(unsigned long))] |=
		1UL << (node % (8 * sizeof(unsigned long)));
	ret = syscall(SYS_mbind, addr, (unsigned long)len, MPOL_BIND,
		      mask, (unsigned long)NODE_MASK_BITS, 0);
	if (ret < 0) {
		fprintf(stderr, "mbind numa_id=%d: %s\n", node, strerror(errno));
		return -1;
	}
	return 0;
}

static int cmd_compare_node(int argc, char **argv)
{
	uint64_t exp_id, size, i;
	int32_t numa_id;
	char path[64];
	int fd;
	unsigned char *exp, *node_mem;
	int rc;

	if (argc != 3) {
		usage("obmm_remote_numa_helper");
		return 2;
	}
	exp_id = parse_u64(argv[0], "export_mem_id");
	numa_id = parse_i32(argv[1], "numa_id");
	size = parse_u64(argv[2], "size");
	if (numa_id < 0) {
		fprintf(stderr, "numa_id must be the node returned by import\n");
		return 2;
	}
	if (size == 0) {
		fprintf(stderr, "size must be non-zero\n");
		return 2;
	}

	if (open_shm(exp_id, &fd, path, sizeof(path)) < 0)
		return 1;
	exp = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (exp == MAP_FAILED) {
		perror("mmap export");
		close(fd);
		return 1;
	}
	node_mem = mmap(NULL, size, PROT_READ | PROT_WRITE,
			MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (node_mem == MAP_FAILED) {
		perror("mmap anonymous");
		munmap(exp, size);
		close(fd);
		return 1;
	}
	if (bind_to_node(node_mem, size, numa_id) < 0) {
		munmap(node_mem, size);
		munmap(exp, size);
		close(fd);
		return 1;
	}
	fault_in_pages(node_mem, size);

	if (memcmp(exp, node_mem, size) == 0) {
		printf("compare-node numa_id=%d len %" PRIu64 " match\n",
		       numa_id, size);
		rc = 0;
	} else {
		printf("compare-node numa_id=%d len %" PRIu64 " MISMATCH\n",
		       numa_id, size);
		for (i = 0; i < size; i++) {
			if (exp[i] != node_mem[i]) {
				printf("first diff offset 0x%" PRIx64
				       " exp 0x%02x node 0x%02x\n",
				       i, exp[i], node_mem[i]);
				break;
			}
		}
		rc = 1;
	}
	munmap(node_mem, size);
	munmap(exp, size);
	close(fd);
	return rc;
}

static int cmd_compare(int argc, char **argv)
{
	uint64_t exp_id, imp_id, size, i;
	char path_a[64], path_b[64];
	int fa, fb;
	unsigned char *a, *b;

	if (argc != 3) {
		usage("obmm_remote_numa_helper");
		return 2;
	}
	exp_id = parse_u64(argv[0], "export_mem_id");
	imp_id = parse_u64(argv[1], "import_mem_id");
	size = parse_u64(argv[2], "size");

	if (open_shm(exp_id, &fa, path_a, sizeof(path_a)) < 0)
		return 1;
	if (open_shm(imp_id, &fb, path_b, sizeof(path_b)) < 0) {
		close(fa);
		return 1;
	}
	a = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fa, 0);
	b = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
	if (a == MAP_FAILED || b == MAP_FAILED) {
		perror("mmap compare");
		return 1;
	}
	if (memcmp(a, b, size) == 0) {
		printf("len %" PRIu64 " %" PRIu64 " match\n", size, size);
		munmap(a, size);
		munmap(b, size);
		close(fa);
		close(fb);
		return 0;
	}
	printf("len %" PRIu64 " %" PRIu64 " MISMATCH\n", size, size);
	for (i = 0; i < size; i++) {
		if (a[i] != b[i]) {
			printf("first diff offset 0x%" PRIx64 " exp 0x%02x imp 0x%02x\n",
			       i, a[i], b[i]);
			break;
		}
	}
	munmap(a, size);
	munmap(b, size);
	close(fa);
	close(fb);
	return 1;
}

static int cmd_unimport(int argc, char **argv)
{
	struct obmm_cmd_unimport cmd;
	int fd;

	if (argc != 1) {
		usage("obmm_remote_numa_helper");
		return 2;
	}
	memset(&cmd, 0, sizeof(cmd));
	cmd.mem_id = parse_u64(argv[0], "mem_id");
	fd = open_ctrl();
	if (ioctl(fd, OBMM_CMD_UNIMPORT, &cmd) < 0) {
		fprintf(stderr, "UNIMPORT mem_id=%" PRIu64 " fail: %s\n",
			(uint64_t)cmd.mem_id, strerror(errno));
		close(fd);
		return 1;
	}
	close(fd);
	printf("UNIMPORT ok mem_id=%" PRIu64 "\n", (uint64_t)cmd.mem_id);
	return 0;
}

static int cmd_unexport(int argc, char **argv)
{
	struct obmm_cmd_unexport cmd;
	int fd;

	if (argc != 1) {
		usage("obmm_remote_numa_helper");
		return 2;
	}
	memset(&cmd, 0, sizeof(cmd));
	cmd.mem_id = parse_u64(argv[0], "mem_id");
	fd = open_ctrl();
	if (ioctl(fd, OBMM_CMD_UNEXPORT, &cmd) < 0) {
		fprintf(stderr, "UNEXPORT mem_id=%" PRIu64 " fail: %s\n",
			(uint64_t)cmd.mem_id, strerror(errno));
		close(fd);
		return 1;
	}
	close(fd);
	printf("UNEXPORT ok mem_id=%" PRIu64 "\n", (uint64_t)cmd.mem_id);
	return 0;
}

int main(int argc, char **argv)
{
	const char *cmd;

	if (argc < 2) {
		usage(argv[0]);
		return 2;
	}
	cmd = argv[1];
	if (!strcmp(cmd, "export"))
		return cmd_export(argc - 2, argv + 2);
	if (!strcmp(cmd, "fill"))
		return cmd_fill(argc - 2, argv + 2);
	if (!strcmp(cmd, "import"))
		return cmd_import(argc - 2, argv + 2);
	if (!strcmp(cmd, "compare"))
		return cmd_compare(argc - 2, argv + 2);
	if (!strcmp(cmd, "compare-node"))
		return cmd_compare_node(argc - 2, argv + 2);
	if (!strcmp(cmd, "unimport"))
		return cmd_unimport(argc - 2, argv + 2);
	if (!strcmp(cmd, "unexport"))
		return cmd_unexport(argc - 2, argv + 2);
	usage(argv[0]);
	return 2;
}
