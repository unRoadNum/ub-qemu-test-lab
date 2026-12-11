# remote-numa

清单第 4 条。同一条单 Guest 环回：export，用本次运行读到的参数加 Decoder 表，再用返回的 HPA 做 import。import 的 flags 从 `OBMM_IMPORT_FLAG_ALLOW_MMAP` 改为 `OBMM_IMPORT_FLAG_NUMA_REMOTE`。程序是 `obmm_remote_numa_helper.c`。

## helper

`obmm_remote_numa_helper.c` 从 `experiments/loopback-allow-mmap/obmm_stage3_helper.c` 复制。export、fill、unimport、unexport 保持原样。export 仍用 `OBMM_EXPORT_FLAG_ALLOW_MMAP`（`0x1`）。长度在命令行传入，helper 里 export 的默认长度仍是 2 MiB。128 MiB 写作 `0x8000000`，原因见下面。

在 aarch64 Guest 上编译：

```
gcc -O2 -Wall -o obmm_remote_numa_helper obmm_remote_numa_helper.c
```

import 把 `flags` 设成 `OBMM_IMPORT_FLAG_NUMA_REMOTE`（`0x4`，OLK-6.6 `include/uapi/ub/obmm.h`）。`memset` 之后把 `numa_id` 设成 `-1`：`memset` 留下的 0 是本地节点，`add_memory_remote` 会拒绝。命令行打印实际使用的 flags。ioctl 成功后打印内核写回的 `cmd.numa_id`。NUMA_REMOTE 不能 mmap import shmdev，所以成功后不再打开、映射或读取它。

```
./obmm_remote_numa_helper import --addr <HPA> --length 0x8000000 --tokenid <T> --scna <S> --dcna <D>
```

compare-node 映射 export shmdev（export 仍是 ALLOW_MMAP），按返回的远端 numa id 对匿名内存做 mbind，按页触碰让页面从该节点缺页进入，再与 export 映射逐字节比较。匿名读会落在共享零页上，所以触碰是每页写一个字节。

```
./obmm_remote_numa_helper compare-node <export_mem_id> <returned_numa_id> 0x8000000
```

## 为什么要改启动参数

2026-12-10 在 Guest 上读到的 `/proc/cmdline` 里没有 `numa_remote`，也没有 `nofallback`。

OLK-6.6 的 `drivers/base/numa_remote.c` 用 `early_param("numa_remote", ...)` 打开 `numa_remote_enabled`。这个开关为假时，`add_memory_remote()` 直接返回 `NUMA_NO_NODE`。`setup_remote_numa()` 把小于 0 的返回值当成失败，打印 `Remote NUMA creation failed`，用户态得到 `-EPERM`。预留远端节点也是这个启动参数解析之后才登记的。

同一次 `numactl --hardware` 是 `available: 2 nodes (0-1)`，没有第三个节点。

所以要在 Guest 的启动参数里加上 `numa_remote`，并重启。这是 Guest 内核启动参数，不是 QEMU 补丁。加上之后要再看 `/proc/cmdline`，确认这个词在。

## 为什么长度从 2 MiB 改成 128 MiB

同一次 Guest 上，`/sys/devices/system/memory/block_size_bytes` 读到 `8000000`。这个文件按十六进制打印，`0x8000000` 是 128 MiB。

普通 import 只要求 OBMM 的基本粒度对齐。把这段地址加成系统内存时，Linux 的 `check_hotplug_memory_range()` 要求起始地址和长度都按 `memory_block_size_bytes()` 对齐，否则日志是 `unaligned hotplug range`。

之前环回用的 2 MiB 是 `0x200000`，不是 128 MiB 的整数倍。所以这次导出和导入的长度改为 128 MiB。起始地址用这次 Decoder 返回的 HPA。之前那次是 `0x40000000000`，对 128 MiB 对齐，但仍以本次运行读到的值为准。

这个 128 MiB 是这台 Guest 上 Linux 内存热插拔的块大小，不是华为 UB 协议规定的长度。

## 操作步骤

这次实际按下面 7 步做。命令里的 mem_id、UBA、token、HPA、shmdev 凡是某一次运行打印出来的，都换成当前这次运行打印的值。

### 1. 宿主机启动 QEMU，SSH 进 Guest，再启动 southbound 并看状态

宿主机上：

```bash
cd /root/ub-qemu
./run_qemu.sh
```

Guest 起来之后，另开一个宿主机终端：

```bash
ssh -p 2222 root@127.0.0.1
```

southbound 在宿主机上启动。脚本在宿主机的 `/root/ub-qemu/min-ubm/`，拉起宿主机代理、SSH 反向转发，并在 Guest 里启动最小 UBM：

```bash
bash /root/ub-qemu/min-ubm/start_southbound.sh start
bash /root/ub-qemu/min-ubm/start_southbound.sh status
```

Guest 最小 UBM 经这条路径把 Decoder add 发给 QEMU。QEMU 退出之后，代理和 SSH 反向转发可能还留着，所以要看 status。

### 2. 在 Guest 里确认启动参数，并加载 obmm

以下在刚才的 Guest SSH 会话里。

```bash
cat /proc/cmdline
lsmod | awk 'NR==1 || /ubfi|ubus|hisi_ubus|ummu|obmm/'
modprobe obmm mempool_size=256M skip_cache_maintain=1
ls -l /dev/obmm
```

`cmdline` 里必须有 `numa_remote`。

### 3. 导出 128 MiB，并看源 NUMA 节点

```bash
cd /root/ub-stage3
./obmm_stage3_helper export --size 0x8000000
cat /sys/devices/obmm/obmm_shmdev1/export_info/node_mem_size
```

记下这次运行打印的 mem_id、uba、tokenid 和 shmdev。上面 sysfs 路径里的 `obmm_shmdev1` 是某一次的设备名；这次 export 如果打出别的 shmdev，路径换成这次的。`node_mem_size` 显示这段 export 来自哪个节点。记下的那次是 node 0；以后各次以自己的输出为准。

### 4. 在 export 一侧写入标记

把 `1` 换成这次 export 的 mem_id。

```bash
./obmm_remote_numa_helper fill 1 0x8000000
```

fill 在开头写入 `STAGE3-LB`，其余填 `0xA5 ^ (off & 0xff)`，然后调用 msync。

### 5. 用这次 export 的参数加 Decoder

下面的 UBA 和 token 是上一次运行的值。这次 export 如果打印了不同的值，就换成这次的。

```bash
python3 /root/ub-min-ubm/ubm_client.py add \
  --socket /run/ubm/socket/ubm_nuds/restconf.sock \
  --uba 0xfffff8000000 \
  --destination-cna 0xc \
  --token-id 66 \
  --size 0x8000000 \
  --mar-id 0 \
  --decoder-id 0 \
  --handle 0 \
  --print-request
```

记下返回的 HPA 和 handle。上一次运行返回的 HPA 是 `0x40000000000`。下次仍以本次 add 打印的 HPA 为准。

### 6. 用返回的 HPA 做 NUMA_REMOTE import，再看远端节点

```bash
./obmm_remote_numa_helper import \
  --addr 0x40000000000 \
  --length 0x8000000 \
  --tokenid 66 \
  --scna 1 \
  --dcna 0xc
numactl --hardware
cat /sys/devices/system/node/node2/remote
grep -i 'System RAM (Remote)' /proc/iomem
```

`--addr` 换成这次返回的 HPA。`--tokenid` 换成这次 export 打印的 tokenid。返回的 numa_id 如果不是 2，`node2` 换成那个节点。确认 import 成功、打印的 numa_id，以及该节点的 `remote` 为 1。不要 mmap import 出来的 shmdev，也不要从这个远端节点分配内存。

helper 的 import 使用 `OBMM_IMPORT_FLAG_NUMA_REMOTE`，并传入 `numa_id = -1`。驱动挑选一个尚未使用的预留远端节点，再把它写回。

### 7. 采样比对

下面脚本里的 HPA `0x40000000000` 和 export 设备 `/dev/obmm_shmdev1` 是上一次的值。这次不同的话，改脚本开头的 `PA` 和设备名。

每个采样点读 64 字节：

- 开头 `0x0`
- 靠近先前整段读取停住的位置 `0xcde6c0`
- 中部 `0x4000000`
- 最后 64 字节 `0x7ffffc0`

内容检查换过方法，记在这里。

上面 helper 一节的 compare-node 用法保留。它从远端节点新分配匿名页，再按页触碰。内核交给匿名映射的页是清零的，读到的是 0。触碰这些页还会把先前的内容清掉。所以 compare-node 的读数不能说明导入的远端内存里还留着 export 的内容。

`/dev/obmm_shmdev*` 是字符设备，用 mmap 且 `MAP_SHARED` 访问，不是 `read()`。对它用 `dd` 会失败，报 `Invalid argument`。

`devmem` 和 `dd if=/dev/mem` 都走 `/dev/mem`。这台 Guest 是 `CONFIG_STRICT_DEVMEM=y`，读系统 RAM 被拒绝，报 `Operation not permitted`。这是 `/dev/mem` 的拒绝。标记可以仍在内存里，用下面的 kcore 采样看。

`/proc/kcore` 是内核内存的实时视图。它的文件偏移不是物理地址。文件偏移等于 `p_offset + (PA - p_paddr)`，取 `p_paddr` 为本次 import HPA 的那个 LOAD 段。采样脚本找的就是这个段。

整段 128 MiB 的 kcore 读取变得很慢。decoder 日志停在偏移 `0xcde6c0` 附近，随后 Guest 失去 SSH，QEMU 退出。检查因此改成下面这四个 64 字节采样。

比对通过 kcore 读远端物理内存，再和 export shmdev 的 mmap 比较。它不从远端节点分配页。

```bash
python3 - <<'PY'
import mmap, os, struct

PA = 0x40000000000
SIZE = 0x8000000
N = 64
OFFSETS = [0x0, 0xcde6c0, 0x4000000, 0x7ffffc0]
EXPORT = "/dev/obmm_shmdev1"

with open("/proc/kcore", "rb") as f:
    eh = f.read(64)
    e_phoff = struct.unpack_from("<Q", eh, 32)[0]
    e_phentsize = struct.unpack_from("<H", eh, 54)[0]
    e_phnum = struct.unpack_from("<H", eh, 56)[0]
    base = None
    for i in range(e_phnum):
        f.seek(e_phoff + i * e_phentsize)
        ph = f.read(e_phentsize)
        p_type = struct.unpack_from("<I", ph, 0)[0]
        p_offset, p_vaddr, p_paddr, p_filesz, p_memsz = struct.unpack_from("<QQQQQ", ph, 8)
        if p_type == 1 and p_paddr == PA:
            base = p_offset
            print(f"segment paddr=0x{p_paddr:x} memsz=0x{p_memsz:x} off=0x{p_offset:x}")
    if base is None:
        raise SystemExit("no kcore segment starts at the import HPA")

    fd = os.open(EXPORT, os.O_RDONLY)
    m = mmap.mmap(fd, SIZE, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ)
    all_match = True
    for off in OFFSETS:
        f.seek(base + off)
        remote = f.read(N)
        export = m[off:off + N]
        same = remote == export
        all_match = all_match and same
        print(f"offset=0x{off:x} match={same}")
        print("  kcore :", remote.hex())
        print("  export:", export.hex())
    m.close()
    os.close(fd)

print("all sampled offsets match" if all_match else "some sampled offsets differ")
PY
```

## 结果

import 成功，返回 `numa_id=2`。

先前核对过的那次，export 的源节点是 node 0。`node_mem_size` 以后以当次输出为准。

node 2 在线，`remote` 为 1。`/proc/iomem` 显示 `40000000000-40007ffffff : System RAM (Remote)`。这一行对应该次 add 返回的 HPA；HPA 仍以当次打印为准。

四个采样偏移上，kcore 和 export mmap 的字节一致，打出的字节符合 fill 的图案。脚本打印了 `all sampled offsets match`。贴出的片段里，`offset=0xcde6c0`、`offset=0x4000000`、`offset=0x7ffffc0` 都是 `match=True`。起始偏移 `0x0` 不在那段粘贴里。脚本只有列出的每一个偏移都一致时，才会打印 `all sampled offsets match`。更早一次运行已经对上过开头 64 字节。

采样说明这四个位置对得上。整段 128 MiB 没有逐字节比较。比对读的是 kcore 里的远端物理内存和 export shmdev 的 mmap，没有 mmap import 的 shmdev，也没有从该远端节点分配页。

这里记下的是这台 QEMU Guest 上读到的现象。128 MiB 仍是这台 Guest 的 Linux 内存热插拔块大小，见上一节，不是华为 UB 协议规定的长度。kcore 的文件偏移、`CONFIG_STRICT_DEVMEM` 对 `/dev/mem` 的拒绝、字符设备只能 mmap，都是这台 Linux Guest 上的行为。
