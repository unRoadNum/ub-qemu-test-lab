#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#define OBMM_IMPORT_FLAG_ALLOW_MMAP 0x1UL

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

#define OBMM_CMD_IMPORT _IOWR('x', 1, struct obmm_cmd_import)

int main(void)
{
    struct obmm_cmd_import cmd = {0};
    int fd, ifd;
    void *p;
    uint64_t v;

    cmd.flags = OBMM_IMPORT_FLAG_ALLOW_MMAP;
    cmd.addr = 0x40000000000ULL;
    cmd.length = 0x200000ULL;
    cmd.tokenid = 66;
    cmd.scna = 0x1;
    cmd.dcna = 0xc;

    fd = open("/dev/obmm", O_RDWR);
    if (fd < 0) { perror("open /dev/obmm"); return 1; }
    if (ioctl(fd, OBMM_CMD_IMPORT, &cmd) < 0) {
        perror("IMPORT"); close(fd); return 1;
    }
    printf("IMPORT ok mem_id=%llu\n", (unsigned long long)cmd.mem_id);

    char path[64];
    snprintf(path, sizeof(path), "/dev/obmm_shmdev%llu",
             (unsigned long long)cmd.mem_id);
    ifd = open(path, O_RDWR);
    if (ifd < 0) { perror("open shmdev"); return 1; }
    p = mmap(NULL, 0x200000, PROT_READ | PROT_WRITE, MAP_SHARED, ifd, 0);
    if (p == MAP_FAILED) { perror("mmap"); return 1; }
    printf("mmap ok ptr=%p, first read...\n", p);
    fflush(stdout);
    v = *(volatile uint64_t *)p;
    printf("read ok val=0x%llx\n", (unsigned long long)v);
    return 0;
}
