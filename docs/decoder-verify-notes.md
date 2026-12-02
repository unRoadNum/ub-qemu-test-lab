# Decoder 表验证过程（非正式实验记录）

这是 2026-12-02（Asia/Shanghai）在单 Guest 环回环境里，验证 QEMU 可编程 UB Memory Decoder 数据面的过程记录。不是正式 P3，不替代 T02。结论先说：空表访问是 `ub-decoder: miss` + SIGBUS；配表后是 `ub-decoder: hit`，走现有 UMMU 页表到达 export 页；开头 8 字节和整段 2MiB 都与 export 侧一致（`len 2097152 2097152 match`）。没有做成 PA↔UBA 硬编码别名。

环境：openEuler 宿主机 x86_64 上的 QEMU 8.2（`/root/ub-qemu/qemu-system-aarch64`，源码树 `/root/rpmbuild/BUILD/qemu-8.2.0`），客户机 openEuler aarch64 TCG，`ummu=on`，已有 `ubc` + `ub-endp`，drain 存根和 MAR access-log 补丁事先已在树上。

---

## 解释

### 要验证什么

Decoder 是 QEMU 里一张可编程的表。CPU 访问 MAR CC 窗口（本实验是 `0x40000000000` 起 2MiB）时按本端 PA 查表；命中后用表项里的 (UBA, dest CNA, tokenid) 走本 QEMU 已有的 UMMU/export 映射，再读写对应 Guest RAM；未命中或走表失败仍是 `MEMTX_DECODE_ERROR` / SIGBUS。配表通道是 monitor 命令，不造假硬件 cmdq。

### 总顺序

1. 确认 drain、access-log 还在，按 openEuler 的 `hmp.h` 调整补丁后打上、只编 `qemu-system-aarch64`，拷到 `/root/ub-qemu/`（不 `ninja install`，不 `rpmbuild -bc`）。
2. 启动参数加 monitor 套接字；在**宿主机**上用 `socat` 连接（不要在 aarch64 Guest 里连）。
3. `ub-decoder-query` 先看到空表。
4. Guest export，记下 UBA / tokenid；此时若先 import 再访问，应看到 `miss` + SIGBUS（本次确实如此）。
5. monitor 里 `ub-decoder-add`，再 `query` 确认表项。
6. 卸掉崩溃残留的 import，保留 export，再只做 import + mmap + 第一次读。
7. 对比 export / import 开头 8 字节，再对比整段 2MiB。

### 过程中踩过的点

- 第一次 dry-run 时，上游风格的 `include/monitor/hmp.h` hunk 失败：openEuler 在 `hmp_info_cryptodev` 后多了 `#ifdef CONFIG_UB`。补丁已改成把三个声明加进这段，之后 `patch -p1` 一次打干净。提交 GitHub 的也是这份。
- `socat` 必须装在 x86_64 宿主机。曾在 Guest 里 `dnf install socat`，解析出 `socat.aarch64`，那是连错机器。
- `/dev/obmm_shmdev*` 是字符设备，`os.pread` 会 `EINVAL`，要用 `mmap` 再读。
- monitor 里敲 `quit` / `exit` 会关掉整台 QEMU，表也在进程里一起丢掉。断开 `socat` 只用 `Ctrl-C`。重启后要重新 export、重新配表。
- 完整跑 `./obmm_exp13_import` 会再次 export。验证命中时应保留已有 export，只 unimport 残留 import，再跑 import-only。
- 走表时每次访问都会打 `cannot find tecte_tag by dst_eid 0x0`，随后仍能找到 tokenid 66 的 TCTE 并 `hit`。这是告警，不是失败。整段比对日志会很长，结果以最后一行 `match` / `MISMATCH` 为准。
- 比对结束会出现 drain 寄存器读写日志，这是访问后的正常收尾，不是失败。

### 关键结果（以本次打印为准）

- 空表：`ub-decoder: miss pa=0x40000000000 size=8 read`，然后 `Bus error`，Guest 仍活着，drain stub 正常。
- 配表：`handle=1 hpa=0x40000000000 size=0x200000 uba=0xffffffe00000 dcna=0xc tokenid=66 mar_id=0 decoder_id=0`
- 命中（重启后再跑的一次）：`ub-decoder: hit pa=0x40000000000 size=8 ... uba=0xffffffe00000 dcna=0xc tokenid=66 gpa=0x4b600000 read`，`read ok val=0x4d492d3331505845`（小端 ASCII 为 `EXP13-IM`）
- export 侧 mmap 读开头 8 字节：`b'EXP13-IM' 45585031332d494d 0x4d492d3331505845`，一致
- 2MiB：`len 2097152 2097152 match`；日志里 PA/UBA/GPA 按 8 字节递增连续 `hit`

---

## 命令与源码

### 1. 确认前两张补丁还在（宿主机，源码树根目录）

```bash
cd /root/rpmbuild/BUILD/qemu-8.2.0
grep -n 'ub-mar.*drain' hw/ub/ub_ubc.c
grep -n 'ub-mar-log: mem_cc' hw/arm/virt.c
```

本次输出：`ub_ubc.c:343` 有 `ub-mar%u-drain`，`virt.c:1848` 有 `ub-mar-log: mem_cc`。

### 2. 打 Decoder 表补丁并编译（宿主机）

补丁文件：`ub-mar-decoder-table.patch`（已按 openEuler `hmp.h` 的 `#ifdef CONFIG_UB` 段改过）。QEMU 侧新增/修改的源码以该补丁为准，不要再手工改 `hmp.h`。

```bash
cd /root/rpmbuild/BUILD/qemu-8.2.0
patch -p1 --dry-run < /root/ub-mar-decoder-table.patch
patch -p1 < /root/ub-mar-decoder-table.patch
cd /root/rpmbuild/BUILD/qemu-8.2.0/build
ninja qemu-system-aarch64
cp -a qemu-system-aarch64 /root/ub-qemu/qemu-system-aarch64
```

不要 `ninja install`，不要 `rpmbuild -bc`。

### 3. 启动参数

在 `/root/ub-qemu/run_qemu.sh` 的 `-nographic` 之前加一行（行尾要有续行反斜杠）：

```
-monitor unix:/root/ub-qemu/monitor.sock,server,nowait \
```

停掉旧 QEMU 后再用该脚本启动。加了这行之后，终端上的 `Ctrl-A C` 通常切不到 monitor。

### 4. 在宿主机连接 monitor（不要在 Guest 里做）

```bash
uname -m    # 应为 x86_64
ls -l /root/ub-qemu/monitor.sock
# 若没有 socat：dnf install -y socat
socat - UNIX-CONNECT:/root/ub-qemu/monitor.sock
```

连上后应看到 `(qemu)`。先查空表：

```
ub-decoder-query
```

本次为空表。断开连接用 `Ctrl-C`，不要敲 `quit`。

### 5. Guest 里 export，然后（配表前）观察到 miss

本次使用已有的 `./obmm_exp13_import`，输出要点：

```
EXPORT ok mem_id=1 uba=0xffffffe00000 tokenid=66
IMPORT try scna=0x1 dcna=0xc addr=0x40000000000 length=0x200000 tokenid=66 flags=0x1
IMPORT ioctl ok mem_id=2
import: mmap /dev/obmm_shmdev2 ok ...
ub-decoder: miss pa=0x40000000000 size=8 read
Bus error (core dumped)
```

这是空表时的预期。export 仍在（`/dev/obmm_shmdev1`，`obmm-0` used=`0x200000`），失败的 import（`shmdev2`）也还在，需要先卸 import。

### 6. 只卸残留 import 的源码（`/root/obmm_unimport.c`）

ioctl 定义来自官方同版本 `include/uapi/ub/obmm.h`：`OBMM_CMD_UNIMPORT` 是 `_IOW('x', 3, struct obmm_cmd_unimport)`，结构是 `mem_id` + `flags`。

```c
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
```

```bash
gcc -O2 -o /root/obmm_unimport /root/obmm_unimport.c
/root/obmm_unimport 2
ls -l /dev/obmm_shmdev*
cat /sys/kernel/obmm_mempool/obmm-0/used
```

本次：`UNIMPORT ok mem_id=2`，只剩 `/dev/obmm_shmdev1`，`obmm-0` used 仍为 `0x200000`。

### 7. 配表（宿主机 monitor，用这次 export 打出的数）

```
ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0
ub-decoder-query
```

本次表项为 handle=1，字段与上面一致。这些常数不要写进 QEMU 模型，只作为测试命令。

### 8. 只做 import + 第一次读的源码（`/root/obmm_import_only.c`）

`OBMM_CMD_IMPORT` 是 `_IOWR('x', 1, struct obmm_cmd_import)`，flags 用 `ALLOW_MMAP=0x1`。不要再 export。

```c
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
```

```bash
gcc -O2 -o /root/obmm_import_only /root/obmm_import_only.c
./obmm_import_only
```

第一次在配表后跑通：`IMPORT ok mem_id=2`，`ub-decoder: hit ... gpa=0x52e00000`，`read ok val=0x4d492d3331505845`。中途曾在 monitor 里 `exit` 关掉 QEMU，重启后按同样顺序重做，再次 hit，`gpa=0x4b600000`，读值相同。

### 9. 对比开头 8 字节（必须用 mmap，不要 pread）

```bash
python3 - <<'PY'
import mmap, os
fd = os.open('/dev/obmm_shmdev1', os.O_RDWR)
m = mmap.mmap(fd, 0x200000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
data = bytes(m[:8])
m.close(); os.close(fd)
print('export first8:', data, data.hex(), hex(int.from_bytes(data, 'little')))
PY
```

本次：`export first8: b'EXP13-IM' 45585031332d494d 0x4d492d3331505845`。

### 10. 整段 2MiB 比对

日志会很多。可将 stdout/stderr 分开：

```bash
python3 /dev/stdin > /tmp/cmp.out 2>/tmp/cmp.err <<'PY'
import mmap, os
def load(path):
    fd = os.open(path, os.O_RDWR)
    m = mmap.mmap(fd, 0x200000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    data = bytes(m[:])
    m.close(); os.close(fd)
    return data
a, b = load('/dev/obmm_shmdev1'), load('/dev/obmm_shmdev2')
print('len', len(a), len(b), 'match' if a == b else 'MISMATCH')
if a != b:
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            print('first diff offset', hex(i), 'exp', hex(x), 'imp', hex(y))
            break
PY
cat /tmp/cmp.out
```

本次：`len 2097152 2097152 match`。

---

## 还不在本次范围内

最小 UBM（用 RESTCONF 自动配表）、NC 窗口、QUERY opcode 1、TCG USI、同节点 SHARE、多节点真实远端，都还没做。走表告警 `dst_eid 0x0` 可以以后再收干净，但不否定这次 match。
