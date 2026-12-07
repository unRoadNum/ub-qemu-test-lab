/*
 * Route C plan stage 3 — small OBMM helper for the same-guest loopback.
 *
 * Informal lab tool. Not formal T02/P3. Not stage-4 Exp13 acceptance.
 *
 * ioctl layouts match include/uapi/ub/obmm.h and the already-verified
 * guest/obmm_import_only.c / obmm_unimport.c in this repo:
 *   OBMM_CMD_EXPORT   _IOWR('x', 0, struct obmm_cmd_export)
 *   OBMM_CMD_IMPORT   _IOWR('x', 1, struct obmm_cmd_import)
 *   OBMM_CMD_UNEXPORT _IOW('x', 2, struct obmm_cmd_unexport)
 *   OBMM_CMD_UNIMPORT _IOW('x', 3, struct obmm_cmd_unimport)
 * Import and export flags use ALLOW_MMAP=0x1. No Exp13 UBA, tokenid, CNA,
 * or HPA defaults: callers pass live export / topology / control-plane values.
 *
 * poke / readback are the informal writeback check, not new ioctls.
 * After the forward compare, poke stores a marker on an existing shmdev
 * mapping (the import) and msyncs it; readback reads that offset from
 * another shmdev (the export). Same open/mmap path as fill and compare.
 *
 * Build on the aarch64 Guest:
 *   gcc -O2 -Wall -o obmm_stage3_helper obmm_stage3_helper.c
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
#include <unistd.h>

#define OBMM_MAX_LOCAL_NUMA_NODES 16

#define OBMM_EXPORT_FLAG_ALLOW_MMAP 0x1UL
#define OBMM_IMPORT_FLAG_ALLOW_MMAP 0x1UL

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
/* Distinct from MARKER and from the 0xA5 fill. Script passes this explicitly. */
#define WRITEBACK_MARKER "STAGE3-WB"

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
        "  %s poke <mem_id> <size> <offset> [marker]\n"
        "  %s readback <mem_id> <size> <offset> <nbytes>\n"
        "  %s unimport <mem_id>\n"
        "  %s unexport <mem_id>\n"
        "\n"
        "No Exp13 HPA/UBA/tokenid/CNA defaults. Pass live values.\n"
        "poke default marker is %s and must not equal the fill marker %s.\n"
        "poke/readback map <size> bytes of an existing shmdev; offset is\n"
        "inside that live mapping.\n",
        argv0, argv0, argv0, argv0, argv0, argv0, argv0, argv0,
        WRITEBACK_MARKER, MARKER);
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
        usage("obmm_stage3_helper");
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
    int fd, ifd, i;
    char path[64];
    void *p;
    uint64_t v;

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
    cmd.flags = OBMM_IMPORT_FLAG_ALLOW_MMAP;
    cmd.addr = addr;
    cmd.length = length;
    cmd.tokenid = tokenid;
    cmd.scna = scna;
    cmd.dcna = dcna;

    printf("IMPORT try scna=0x%x dcna=0x%x addr=0x%" PRIx64
           " length=0x%" PRIx64 " tokenid=%u flags=0x1\n",
           scna, dcna, addr, length, tokenid);
    fflush(stdout);

    fd = open_ctrl();
    if (ioctl(fd, OBMM_CMD_IMPORT, &cmd) < 0) {
        fprintf(stderr, "IMPORT fail: %s\n", strerror(errno));
        close(fd);
        return 1;
    }
    close(fd);

    snprintf(path, sizeof(path), "/dev/obmm_shmdev%" PRIu64, (uint64_t)cmd.mem_id);
    printf("IMPORT ok mem_id=%" PRIu64 " shmdev=%s\n", (uint64_t)cmd.mem_id, path);
    printf("mem_id=%" PRIu64 "\n", (uint64_t)cmd.mem_id);
    printf("shmdev=%s\n", path);

    ifd = open(path, O_RDWR);
    if (ifd < 0) {
        perror("open import shmdev");
        return 1;
    }
    p = mmap(NULL, length, PROT_READ | PROT_WRITE, MAP_SHARED, ifd, 0);
    if (p == MAP_FAILED) {
        perror("mmap import");
        close(ifd);
        return 1;
    }
    printf("mmap ok ptr=%p, first read...\n", p);
    fflush(stdout);
    v = *(volatile uint64_t *)p;
    printf("read ok val=0x%" PRIx64 "\n", v);
    printf("first8=");
    fwrite(p, 1, 8 < length ? 8 : length, stdout);
    printf("\n");
    munmap(p, length);
    close(ifd);
    return 0;
}

static int cmd_compare(int argc, char **argv)
{
    uint64_t exp_id, imp_id, size, i;
    char path_a[64], path_b[64];
    int fa, fb;
    unsigned char *a, *b;

    if (argc != 3) {
        usage("obmm_stage3_helper");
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

static int range_fits(uint64_t size, uint64_t offset, uint64_t len, const char *what)
{
    if (len == 0 || offset > size || len > size - offset) {
        fprintf(stderr, "%s range does not fit in map size 0x%" PRIx64
                " (offset 0x%" PRIx64 " len %" PRIu64 ")\n",
                what, size, offset, len);
        return 0;
    }
    return 1;
}

static int cmd_poke(int argc, char **argv)
{
    uint64_t mem_id, size, offset;
    const char *marker = WRITEBACK_MARKER;
    char path[64];
    int shm;
    void *p;
    size_t mlen;

    if (argc < 3 || argc > 4) {
        usage("obmm_stage3_helper");
        return 2;
    }
    mem_id = parse_u64(argv[0], "mem_id");
    size = parse_u64(argv[1], "size");
    offset = parse_u64(argv[2], "offset");
    if (argc == 4)
        marker = argv[3];
    mlen = strlen(marker);
    if (mlen == 0 || mlen > 64) {
        fprintf(stderr, "bad marker\n");
        return 2;
    }
    if (!strcmp(marker, MARKER)) {
        fprintf(stderr, "poke marker must differ from fill marker %s\n", MARKER);
        return 2;
    }
    if (!range_fits(size, offset, (uint64_t)mlen, "poke"))
        return 2;

    printf("poke mem_id=%" PRIu64 " offset=0x%" PRIx64 " len=%zu marker=%s\n",
           mem_id, offset, mlen, marker);
    fflush(stdout);

    if (open_shm(mem_id, &shm, path, sizeof(path)) < 0)
        return 1;
    p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, shm, 0);
    if (p == MAP_FAILED) {
        perror("mmap poke");
        close(shm);
        return 1;
    }
    memcpy((unsigned char *)p + offset, marker, mlen);
    if (msync(p, size, MS_SYNC) < 0) {
        perror("msync poke");
        munmap(p, size);
        close(shm);
        return 1;
    }
    printf("POKE ok mem_id=%" PRIu64 " offset=0x%" PRIx64 " len=%zu marker=%s\n",
           mem_id, offset, mlen, marker);
    munmap(p, size);
    close(shm);
    return 0;
}

static int cmd_readback(int argc, char **argv)
{
    uint64_t mem_id, size, offset, nbytes, i;
    char path[64];
    int shm;
    void *p;
    const volatile unsigned char *vp;

    if (argc != 4) {
        usage("obmm_stage3_helper");
        return 2;
    }
    mem_id = parse_u64(argv[0], "mem_id");
    size = parse_u64(argv[1], "size");
    offset = parse_u64(argv[2], "offset");
    nbytes = parse_u64(argv[3], "nbytes");
    if (nbytes == 0 || nbytes > 64) {
        fprintf(stderr, "nbytes must be 1..64\n");
        return 2;
    }
    if (!range_fits(size, offset, nbytes, "readback"))
        return 2;

    printf("readback mem_id=%" PRIu64 " offset=0x%" PRIx64 " len=%" PRIu64 "\n",
           mem_id, offset, nbytes);
    fflush(stdout);

    if (open_shm(mem_id, &shm, path, sizeof(path)) < 0)
        return 1;
    p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, shm, 0);
    if (p == MAP_FAILED) {
        perror("mmap readback");
        close(shm);
        return 1;
    }
    vp = (const volatile unsigned char *)p;
    printf("READBACK ok mem_id=%" PRIu64 " offset=0x%" PRIx64
           " len=%" PRIu64 " hex=",
           mem_id, offset, nbytes);
    for (i = 0; i < nbytes; i++)
        printf("%02x", vp[offset + i]);
    printf("\n");
    munmap(p, size);
    close(shm);
    return 0;
}

static int cmd_unimport(int argc, char **argv)
{
    struct obmm_cmd_unimport cmd;
    int fd;

    if (argc != 1) {
        usage("obmm_stage3_helper");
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
        usage("obmm_stage3_helper");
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
    if (!strcmp(cmd, "poke"))
        return cmd_poke(argc - 2, argv + 2);
    if (!strcmp(cmd, "readback"))
        return cmd_readback(argc - 2, argv + 2);
    if (!strcmp(cmd, "unimport"))
        return cmd_unimport(argc - 2, argv + 2);
    if (!strcmp(cmd, "unexport"))
        return cmd_unexport(argc - 2, argv + 2);
    usage(argv[0]);
    return 2;
}
