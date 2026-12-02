#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <stdint.h>

struct obmm_cmd_unimport {
    uint64_t mem_id;
    uint64_t flags;
} __attribute__((aligned(8)));

#define OBMM_CMD_UNIMPORT _IOW('x', 3, struct obmm_cmd_unimport)

int main(int argc, char **argv)
{
    struct obmm_cmd_unimport cmd = {0};
    int fd, ret;

    if (argc != 2) {
        fprintf(stderr, "usage: %s <mem_id>\n", argv[0]);
        return 1;
    }
    cmd.mem_id = strtoull(argv[1], NULL, 0);

    fd = open("/dev/obmm", O_RDWR);
    if (fd < 0) {
        perror("open /dev/obmm");
        return 1;
    }
    ret = ioctl(fd, OBMM_CMD_UNIMPORT, &cmd);
    if (ret < 0) {
        fprintf(stderr, "UNIMPORT mem_id=%llu failed: %s\n",
                (unsigned long long)cmd.mem_id, strerror(errno));
        close(fd);
        return 1;
    }
    printf("UNIMPORT ok mem_id=%llu\n", (unsigned long long)cmd.mem_id);
    close(fd);
    return 0;
}
