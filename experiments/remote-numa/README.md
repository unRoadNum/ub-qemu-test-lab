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

## unimport 之后远端节点是否被收回

接着本文件前面已经记下的 remote_numa 状态。这次重新做了 export、Decoder add、NUMA_REMOTE import，然后只 unimport，不删 Decoder，不 unexport。目的是看 unimport 之后 Linux 是否收回远端节点。这次在 unimport 之前没有做落点观察，下一节因此先重新 import。

这里记下的是这台 QEMU Guest 上读到的现象。节点 2 的 128 MiB 是这台 Guest 的 Linux 内存热插拔块大小，不是华为 UB 协议规定的长度。

下面每一步是当时实际用的命令，后面是这次贴回的日志。命令里的 mem_id、UBA、token、HPA、节点号是这次运行的值。以后重做时换成当次打印的值。Guest 里的当前目录是前面的 `ub-stage3`。

### export，并读 node_mem_size

```bash
./obmm_stage3_helper export --size 0x8000000
cat /sys/devices/obmm/obmm_shmdev1/export_info/node_mem_size
```

```text
[root@localhost ub-stage3]# ./obmm_stage3_helper export --size 0x8000000
EXPORT ok mem_id=1 uba=0xfffff8000000 tokenid=66 size=0x8000000 shmdev=/dev/obmm_shmdev1
mem_id=1
uba=0xfffff8000000
tokenid=66
size=0x8000000
shmdev=/dev/obmm_shmdev1
[root@localhost ub-stage3]# cat /sys/devices/obmm/obmm_shmdev1/export_info/node_mem_size
0x8000000
```

`node_mem_size` 按节点号从 0 开始列出长度。这次只有一项 `0x8000000`，所以这段 export 来自节点 0。

### 列出设备，读 CNA

贴回的目录列举用来找到 CNA。其中一条提示符写成了 `aroot@localhost`，是贴回时的笔误，下面按原样保留。

```bash
cat /sys/devices/
cat /sys/devices/ub_bus_controller0/
cat /sys/devices/ub_bus_controller0/00001/primary_cn
cat /sys/devices/ub_bus_controller0/00001/00002/primary_cna
```

```text
[root@localhost ub-stage3]# cat /sys/devices/
armv8_pmuv3_0/      pci0000:00/         tracepoint/
breakpoint/         platform/           ub_bus_controller0/
kprobe/             pnp0/               uprobe/
LNXSYSTM:00/        software/           virtual/
obmm/               system/
[root@localhost ub-stage3]# cat /sys/devices/ub_bus_controller0/
00001/  power/  uevent
aroot@localhost ub-stage3]# cat /sys/devices/ub_bus_controller0/00001/primary_cn
0x0001
[root@localhost ub-stage3]# cat /sys/devices/ub_bus_controller0/00001/00002/primary_cna
0x000c
```

`primary_cn` 读到 `0x0001`。`primary_cna` 读到 `0x000c`。后面 import 的 `--scna` 用 `0x1`，Decoder add 的 `--destination-cna` 用 `0xc`。

### 加 Decoder

UBA 和 token 用的是上面这次 export 打印的值。`--mar-id` 和 `--decoder-id` 这次写的是 `0x0`。

```bash
python3 /root/ub-min-ubm/ubm_client.py add \
  --socket /run/ubm/socket/ubm_nuds/restconf.sock \
  --uba 0xfffff8000000 \
  --destination-cna 0xc \
  --token-id 66 \
  --size 0x8000000 \
  --mar-id 0x0 \
  --decoder-id 0x0 \
  --handle 0 \
  --print-request
```

```text
[root@localhost ub-stage3]# python3 /root/ub-min-ubm/ubm_client.py add \
> --socket /run/ubm/socket/ubm_nuds/restconf.sock \
> --uba 0xfffff8000000 \
> --destination-cna 0xc \
> --token-id 66 \
> --size 0x8000000 \
> --mar-id 0x0 \
> --decoder-id 0x0 \
> --handle 0 \
> --print-request
POST /restconf/operations/huawei-vbussw-service:ub-memory-decoder
{
  "huawei-vbussw-service:ub-memory-decoder": {
    "slot-id": 1,
    "ubpu-id": 0,
    "iou-id": 0,
    "mar-id": 0,
    "decoder-id": 0,
    "destination-cna": "0xc",
    "import-type": 0,
    "lb": 0,
    "token-id": 66,
    "flag": 0,
    "uba": "281474842492928",
    "size": 134217728,
    "handle": 0
  }
}
ub-decoder: add handle=1 hpa=0x40000000000 size=0x8000000 uba=0xfffff8000000 dcna=0xc tokenid=66 mar_id=0 decoder_id=0
HTTP 200 OK
{
  "huawei-vbussw-service:ub-memory-decoder": {
    "huawei-vbussw-service:output": {
      "result": "success",
      "hpa": "4398046511104",
      "handle": "1"
    }
  }
}
parsed: hpa=4398046511104 (0x40000000000) handle=1
```

返回的 HPA 是 `0x40000000000`，handle 是 1。

### import 之前的节点

```bash
cat /sys/devices/system/node/online
cat /sys/devices/system/node/possible
numactl --hardware
```

```text
[root@localhost ub-stage3]# cat /sys/devices/system/node/online
0-1
[root@localhost ub-stage3]# cat /sys/devices/system/node/possible
0-255
[root@localhost ub-stage3]# numactl --hardware
available: 2 nodes (0-1)
node 0 cpus: 0
node 0 size: 1953 MB
node 0 free: 1490 MB
node 1 cpus: 1
node 1 size: 1656 MB
node 1 free: 1314 MB
node distances:
node   0   1
  0:  10  20
  1:  20  10
```

这时 `online` 是 `0-1`，`numactl` 只有节点 0 和 1。

### NUMA_REMOTE import

`--addr` 用上面返回的 HPA，`--tokenid` 用这次 export 的 tokenid。

```bash
./obmm_remote_numa_helper import \
  --addr 0x40000000000 \
  --length 0x8000000 \
  --tokenid 66 \
  --scna 0x1 \
  --dcna 0xc
```

```text
[root@localhost ub-stage3]# ./obmm_remote_numa_helper import \
> --addr 0x40000000000 \
> --length 0x8000000 \
> --tokenid 66 \
> --scna 0x1 \
> --dcna 0xc
IMPORT try scna=0x1 dcna=0xc addr=0x40000000000 length=0x8000000 tokenid=66 flags=0x4 numa_id=-1
IMPORT ok mem_id=2 numa_id=2                                                  cat /sys/devices/system/node/online
0-2
```

`IMPORT ok` 那一行后面粘上了下一条命令 `cat /sys/devices/system/node/online`，下一行是 `0-2`。这是贴回时两行粘在一起。结果仍是 import 之后 `online` 为 `0-2`。`IMPORT try` 里 flags 是 `0x4`，传入的 `numa_id=-1`，返回 `numa_id=2`。

### import 之后看到的远端节点

```bash
numactl --hardware
cat /sys/devices/system/node/node2/remote
cat /sys/devices/system/node/node2/
cat /sys/devices/system/node/node2/meminfo
grep -i 'System RAM (Remote)' /proc/iomem
ls -d /sys/devices/system/node/
ls -d /sys/devices/system/node/node2/mem*
cat /sys/devices/system/memory/memory32768/state
```

```text
[root@localhost ub-stage3]# numactl --hardware
available: 3 nodes (0-2)
node 0 cpus: 0
node 0 size: 1953 MB
node 0 free: 1486 MB
node 1 cpus: 1
node 1 size: 1656 MB
node 1 free: 1300 MB
node 2 cpus:
node 2 size: 128 MB
node 2 free: 128 MB
node distances:
node   0   1   2
  0:  10  20  100
  1:  20  10  100
  2:  100  100  10
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/remote
1
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/
compact         distance        memory_failure/ subsystem/
cpulist         hugepages/      numastat        uevent
cpumap          meminfo         power/          vmstat
critical_err    memory32768/    remote
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/
compact         distance        memory_failure/ subsystem/
cpulist         hugepages/      numastat        uevent
cpumap          meminfo         power/          vmstat
critical_err    memory32768/    remote
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/meminfo
Node 2 MemTotal:         131072 kB
Node 2 MemFree:          131072 kB
Node 2 MemUsed:               0 kB
Node 2 SwapCached:            0 kB
Node 2 Active:                0 kB
Node 2 Inactive:              0 kB
Node 2 Active(anon):          0 kB
Node 2 Inactive(anon):        0 kB
Node 2 Active(file):          0 kB
Node 2 Inactive(file):        0 kB
Node 2 Unevictable:           0 kB
Node 2 Mlocked:               0 kB
Node 2 Dirty:                 0 kB
Node 2 Writeback:             0 kB
Node 2 FilePages:             0 kB
Node 2 Mapped:                0 kB
Node 2 AnonPages:             0 kB
Node 2 Shmem:                 0 kB
Node 2 KernelStack:           0 kB
Node 2 PageTables:            0 kB
Node 2 SecPageTables:         0 kB
Node 2 NFS_Unstable:          0 kB
Node 2 Bounce:                0 kB
Node 2 WritebackTmp:          0 kB
Node 2 KReclaimable:          0 kB
Node 2 Slab:                  0 kB
Node 2 SReclaimable:          0 kB
Node 2 SUnreclaim:            0 kB
Node 2 AnonHugePages:         0 kB
Node 2 ShmemHugePages:        0 kB
Node 2 ShmemPmdMapped:        0 kB
Node 2 FileHugePages:         0 kB
Node 2 FilePmdMapped:         0 kB
Node 2 HugePages_Total:     0
Node 2 HugePages_Free:      0
Node 2 HugePages_Surp:      0
Node 2 RemoteMemPreonline:    0 kB
[root@localhost ub-stage3]# grep -i 'System RAM (Remote)' /proc/iomem
  40000000000-40007ffffff : System RAM (Remote)
[root@localhost ub-stage3]# ls -d /sys/devices/system/node/
has_cpu                node0/                 possible
has_generic_initiator  node1/                 power/
has_memory             node2/                 uevent
has_normal_memory      online
[root@localhost ub-stage3]# ls -d /sys/devices/system/node/node2/mem*
/sys/devices/system/node/node2/meminfo
/sys/devices/system/node/node2/memory32768
/sys/devices/system/node/node2/memory_failure
[root@localhost ub-stage3]# cat /sys/devices/system/memory/memory32768/state
online
```

`numactl` 是三个节点。节点 2 没有 CPU，size 是 128 MB，free 是 128 MB。`remote` 为 1。`meminfo` 里 `MemTotal` 是 131072 kB，`MemUsed` 和 `AnonPages` 都是 0。`/proc/iomem` 有 `40000000000-40007ffffff : System RAM (Remote)`。`memory32768` 的 `state` 是 `online`。`node2` 的目录列举贴了两遍，内容相同。

### unimport

只 unimport 这次的 `mem_id=2`。不删 Decoder，不 unexport。

```bash
./obmm_remote_numa_helper unimport 2
```

```text
[root@localhost ub-stage3]# ./obmm_remote_numa_helper unimport 2
UNIMPORT ok mem_id=2
```

### unimport 之后

```bash
numactl --hardware
cat /sys/devices/system/node/online
ls /sys/devices/system/node/
ls /sys/devices/system/node/node2 2>&1
cat /sys/devices/system/node/node2/online 2>&1
cat /sys/devices/system/node/node2/remote 2>&1
grep -i 'System RAM (Remote)' /proc/iomem
ls -l /dev/obmm_shmdev1
```

```text
[root@localhost ub-stage3]# numactl --hardware
available: 2 nodes (0-1)
node 0 cpus: 0
node 0 size: 1953 MB
node 0 free: 1485 MB
node 1 cpus: 1
node 1 size: 1656 MB
node 1 free: 1234 MB
node distances:
node   0   1
  0:  10  20
  1:  20  10
[root@localhost ub-stage3]# cat /sys/devices/system/node/online
0-1
[root@localhost ub-stage3]# ls /sys/devices/system/node/
has_cpu                has_memory         node0  online    power
has_generic_initiator  has_normal_memory  node1  possible  uevent
[root@localhost ub-stage3]# ls /sys/devices/system/node/node2 2>&1
ls: cannot access '/sys/devices/system/node/node2': No such file or directory
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/online 2>&1
cat: /sys/devices/system/node/node2/online: No such file or directory
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/remote 2>&1
cat: /sys/devices/system/node/node2/remote: No such file or directory
[root@localhost ub-stage3]# grep -i 'System RAM (Remote)' /proc/iomem
[root@localhost ub-stage3]# ls -l /dev/obmm_shmdev1
crw------- 1 root root 241, 1 Dec 15 02:23 /dev/obmm_shmdev1
```

`numactl` 回到节点 0 和 1。`online` 回到 `0-1`。`node2` 目录不存在，`node2/online` 和 `node2/remote` 也读不到。`grep` 没有再打出 `System RAM (Remote)`。`/dev/obmm_shmdev1` 还在。

### dmesg 末尾

```bash
dmesg | tail -n 40
```

```text
[root@localhost ub-stage3]# dmesg | tail -n 40
[ 1086.921699] Fallback order for Node 218: 218 0 1 2
[ 1086.921894] Fallback order for Node 219: 219 1 0 2
[ 1086.922068] Fallback order for Node 220: 220 0 1 2
[ 1086.922226] Fallback order for Node 221: 221 1 0 2
[ 1086.922327] Fallback order for Node 222: 222 0 1 2
[ 1086.922435] Fallback order for Node 223: 223 1 0 2
[ 1086.922523] Fallback order for Node 224: 224 0 1 2
[ 1086.922610] Fallback order for Node 225: 225 1 0 2
[ 1086.922698] Fallback order for Node 226: 226 0 1 2
[ 1086.922785] Fallback order for Node 227: 227 1 0 2
[ 1086.922872] Fallback order for Node 228: 228 0 1 2
[ 1086.922963] Fallback order for Node 229: 229 1 0 2
[ 1086.923050] Fallback order for Node 230: 230 0 1 2
[ 1086.923169] Fallback order for Node 231: 231 1 0 2
[ 1086.923260] Fallback order for Node 232: 232 0 1 2
[ 1086.923348] Fallback order for Node 233: 233 1 0 2
[ 1086.923445] Fallback order for Node 234: 234 0 1 2
[ 1086.923525] Fallback order for Node 235: 235 1 0 2
[ 1086.923604] Fallback order for Node 236: 236 0 1 2
[ 1086.923684] Fallback order for Node 237: 237 1 0 2
[ 1086.923763] Fallback order for Node 238: 238 0 1 2
[ 1086.923842] Fallback order for Node 239: 239 1 0 2
[ 1086.923923] Fallback order for Node 240: 240 0 1 2
[ 1086.924002] Fallback order for Node 241: 241 1 0 2
[ 1086.924115] Fallback order for Node 242: 242 0 1 2
[ 1086.924201] Fallback order for Node 243: 243 1 0 2
[ 1086.924282] Fallback order for Node 244: 244 0 1 2
[ 1086.924362] Fallback order for Node 245: 245 1 0 2
[ 1086.924442] Fallback order for Node 246: 246 0 1 2
[ 1086.924522] Fallback order for Node 247: 247 1 0 2
[ 1086.924602] Fallback order for Node 248: 248 0 1 2
[ 1086.924682] Fallback order for Node 249: 249 1 0 2
[ 1086.924762] Fallback order for Node 250: 250 0 1 2
[ 1086.924841] Fallback order for Node 251: 251 1 0 2
[ 1086.924921] Fallback order for Node 252: 252 0 1 2
[ 1086.925001] Fallback order for Node 253: 253 1 0 2
[ 1086.925117] Fallback order for Node 254: 254 0 1 2
[ 1086.925219] Fallback order for Node 255: 255 1 0 2
[ 1086.925296] Built 3 zonelists, mobility grouping on.  Total pages: 898932
[ 1086.926247] Policy zone: ExtMem
```

这段末尾仍是节点 2 上线时的回退顺序，以及 `Built 3 zonelists`。这是上线时的日志，不是 unimport 收回时的日志。

### 补看内存块目录

```bash
cat /sys/devices/system/memory/memory*
```

```text
[root@localhost ub-stage3]# cat /sys/devices/system/memory/memory*
cat: /sys/devices/system/memory/memory10: Is a directory
cat: /sys/devices/system/memory/memory11: Is a directory
cat: /sys/devices/system/memory/memory12: Is a directory
cat: /sys/devices/system/memory/memory13: Is a directory
cat: /sys/devices/system/memory/memory14: Is a directory
cat: /sys/devices/system/memory/memory15: Is a directory
cat: /sys/devices/system/memory/memory16: Is a directory
cat: /sys/devices/system/memory/memory17: Is a directory
cat: /sys/devices/system/memory/memory18: Is a directory
cat: /sys/devices/system/memory/memory19: Is a directory
cat: /sys/devices/system/memory/memory20: Is a directory
cat: /sys/devices/system/memory/memory21: Is a directory
cat: /sys/devices/system/memory/memory22: Is a directory
cat: /sys/devices/system/memory/memory23: Is a directory
cat: /sys/devices/system/memory/memory24: Is a directory
cat: /sys/devices/system/memory/memory25: Is a directory
cat: /sys/devices/system/memory/memory26: Is a directory
cat: /sys/devices/system/memory/memory27: Is a directory
cat: /sys/devices/system/memory/memory28: Is a directory
cat: /sys/devices/system/memory/memory29: Is a directory
cat: /sys/devices/system/memory/memory30: Is a directory
cat: /sys/devices/system/memory/memory31: Is a directory
cat: /sys/devices/system/memory/memory32: Is a directory
cat: /sys/devices/system/memory/memory33: Is a directory
cat: /sys/devices/system/memory/memory34: Is a directory
cat: /sys/devices/system/memory/memory35: Is a directory
cat: /sys/devices/system/memory/memory36: Is a directory
cat: /sys/devices/system/memory/memory37: Is a directory
cat: /sys/devices/system/memory/memory38: Is a directory
cat: /sys/devices/system/memory/memory39: Is a directory
cat: /sys/devices/system/memory/memory8: Is a directory
cat: /sys/devices/system/memory/memory9: Is a directory
```

这些名字都是目录，所以 `cat` 报 `Is a directory`，读不出 `state`。列表里有 `memory8` 到 `memory39`，没有 `memory32768`。如果这个块只是下线，目录还会在。所以 unimport 之后 `memory32768` 目录已经不在了。

unimport 之后，`numactl` 回到节点 0 和 1，`online` 回到 `0-1`，`node2` 目录不存在，`System RAM (Remote)` 消失，`memory32768` 目录也不在。`/dev/obmm_shmdev1` 还在，export 没有被这次 unimport 删掉。

## 从远端节点分配的页落在哪个节点

上一节已经 unimport，节点 2 不在了。落点观察要在远端节点还在线时做，所以先用仍在的 export 和 Decoder 重新做 NUMA_REMOTE import。这次没有重新 export，也没有重新加 Decoder。返回的仍是 `numa_id=2`。

这一页是新分配的匿名页，只看落点，不和 export 内容比较。

### 重新 import 之前

```bash
cat /sys/devices/system/node/online
grep -i 'System RAM (Remote)' /proc/iomem
```

```text
[root@localhost ub-stage3]# cat /sys/devices/system/node/online
0-1
[root@localhost ub-stage3]# grep -i 'System RAM (Remote)' /proc/iomem
```

`online` 仍是 `0-1`。上面这条 `grep` 没有打出 `System RAM (Remote)`。

### 重新做 NUMA_REMOTE import

地址、长度、token、scna、dcna 沿用上一节还在的 export 和 Decoder，没有重新 export，也没有重新 add。

```bash
./obmm_remote_numa_helper import \
  --addr 0x40000000000 \
  --length 0x8000000 \
  --tokenid 66 \
  --scna 0x1 \
  --dcna 0xc
numactl --hardware
cat /sys/devices/system/node/node2/remote
grep -i 'System RAM (Remote)' /proc/iomem
cat /sys/devices/system/node/node2/meminfo
```

```text
[root@localhost ub-stage3]# ./obmm_remote_numa_helper import \
> --addr 0x40000000000 \
> --length 0x8000000 \
> --tokenid 66 \
> --scna 0x1 \
> --dcna 0xc
IMPORT try scna=0x1 dcna=0xc addr=0x40000000000 length=0x8000000 tokenid=66 flags=0x4 numa_id=-1
IMPORT ok mem_id=2 numa_id=2
mem_id=2
numa_id=2
[root@localhost ub-stage3]# numactl --hardware
available: 3 nodes (0-2)
node 0 cpus: 0
node 0 size: 1953 MB
node 0 free: 1413 MB
node 1 cpus: 1
node 1 size: 1656 MB
node 1 free: 1300 MB
node 2 cpus:
node 2 size: 128 MB
node 2 free: 128 MB
node distances:
node   0   1   2
  0:  10  20  100
  1:  20  10  100
  2:  100  100  10
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/remote
1
[root@localhost ub-stage3]# grep -i 'System RAM (Remote)' /proc/iomem
  40000000000-40007ffffff : System RAM (Remote)
[root@localhost ub-stage3]# cat /sys/devices/system/node/node2/meminfo
Node 2 MemTotal:         131072 kB
Node 2 MemFree:          131072 kB
Node 2 MemUsed:               0 kB
Node 2 SwapCached:            0 kB
Node 2 Active:                0 kB
Node 2 Inactive:              0 kB
Node 2 Active(anon):          0 kB
Node 2 Inactive(anon):        0 kB
Node 2 Active(file):          0 kB
Node 2 Inactive(file):        0 kB
Node 2 Unevictable:           0 kB
Node 2 Mlocked:               0 kB
Node 2 Dirty:                 0 kB
Node 2 Writeback:             0 kB
Node 2 FilePages:             0 kB
Node 2 Mapped:                0 kB
Node 2 AnonPages:             0 kB
Node 2 Shmem:                 0 kB
Node 2 KernelStack:           0 kB
Node 2 PageTables:            0 kB
Node 2 SecPageTables:         0 kB
Node 2 NFS_Unstable:          0 kB
Node 2 Bounce:                0 kB
Node 2 WritebackTmp:          0 kB
Node 2 KReclaimable:          0 kB
Node 2 Slab:                  0 kB
Node 2 SReclaimable:          0 kB
Node 2 SUnreclaim:            0 kB
Node 2 AnonHugePages:         0 kB
Node 2 ShmemHugePages:        0 kB
Node 2 ShmemPmdMapped:        0 kB
Node 2 FileHugePages:         0 kB
Node 2 FilePmdMapped:         0 kB
Node 2 HugePages_Total:     0
Node 2 HugePages_Free:      0
Node 2 HugePages_Surp:      0
Node 2 RemoteMemPreonline:    0 kB
```

返回 `mem_id=2`、`numa_id=2`。节点 2 重新在线，没有 CPU，size 是 128 MB，`remote` 为 1。`System RAM (Remote)` 回到 `40000000000-40007ffffff`。这时还没有从节点 2 分配页：`MemFree` 是 131072 kB，`MemUsed` 和 `AnonPages` 都是 0。

### 从节点 2 分配一页

脚本 mmap 一页匿名内存，用 mbind 绑到节点 2，再写一个字节。末尾 `sleep` 让这个进程留着，以便接着读它的 `numa_maps`。命令末尾的 `&` 把它放到后台。会话里后台作业是 `[1] 1748`，和后面读取的 pid 1748 对得上。

```bash
python3 - <<'PY' &
import ctypes, os, time

node = 2
libc = ctypes.CDLL(None, use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.syscall.restype = ctypes.c_long

addr = libc.mmap(None, 4096, 1 | 2, 0x02 | 0x20, -1, 0)
if addr is None or addr == ctypes.c_void_p(-1).value:
    raise SystemExit("mmap failed")

# aarch64 的 mbind 系统调用号是 235。MPOL_BIND = 2。
bits = 4096
words = bits // 64
mask = (ctypes.c_ulong * words)()
mask[node // 64] |= 1 << (node % 64)
ret = libc.syscall(235, ctypes.c_void_p(addr), ctypes.c_ulong(4096),
                   ctypes.c_int(2), mask, ctypes.c_ulong(bits), ctypes.c_uint(0))
if ret != 0:
    err = ctypes.get_errno()
    raise SystemExit(f"mbind failed errno={err} {os.strerror(err)}")

ctypes.c_char.from_address(addr).value = b"x"
print(f"pid={os.getpid()} addr=0x{addr:x} node={node}", flush=True)
time.sleep(600)
PY
```

```text
[1] 1748
```

### 读 numa_maps 和分配后的 meminfo

提示符从 `ub-stage3` 换成了 `~`。读的仍是这台 Guest 上 pid 1748 的 `numa_maps`。

```bash
grep -n . /proc/1748/numa_maps
cat /sys/devices/system/node/node2/meminfo
```

```text
[root@localhost ~]# grep -n . /proc/1748/numa_maps
1:aaaade060000 default file=/usr/bin/python3.11 mapped=1 mapmax=2 N1=1 kernelpagesize_kB=4
2:aaaade07f000 default file=/usr/bin/python3.11 anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
3:aaaade080000 default file=/usr/bin/python3.11 anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
4:aaab08e00000 default heap anon=163 dirty=163 active=0 N0=163 kernelpagesize_kB=4
5:ffff857a0000 default file=/usr/lib64/python3.11/lib-dynload/_struct.cpython-311-aarch64-linux-gnu.so mapped=10 mapmax=2 N1=10 kernelpagesize_kB=4
6:ffff857aa000 default file=/usr/lib64/python3.11/lib-dynload/_struct.cpython-311-aarch64-linux-gnu.so
7:ffff857bf000 default file=/usr/lib64/python3.11/lib-dynload/_struct.cpython-311-aarch64-linux-gnu.so anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
8:ffff857c0000 default file=/usr/lib64/python3.11/lib-dynload/_struct.cpython-311-aarch64-linux-gnu.so anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
9:ffff857d0000 default file=/usr/lib64/libffi.so.8.1.2 mapped=8 mapmax=2 N1=8 kernelpagesize_kB=4
10:ffff857d8000 default file=/usr/lib64/libffi.so.8.1.2
11:ffff857ef000 default file=/usr/lib64/libffi.so.8.1.2 anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
12:ffff857f0000 default file=/usr/lib64/libffi.so.8.1.2 anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
13:ffff85800000 default anon=512 dirty=512 active=0 N0=512 kernelpagesize_kB=4
14:ffff85a00000 default file=/usr/lib/locale/locale-archive mapped=2064 mapmax=8 active=16 N0=512 N1=1552 kernelpagesize_kB=4
15:ffff86c50000 default file=/usr/lib64/python3.11/lib-dynload/_ctypes.cpython-311-aarch64-linux-gnu.so mapped=26 active=0 N0=26 kernelpagesize_kB=4
16:ffff86c6a000 default file=/usr/lib64/python3.11/lib-dynload/_ctypes.cpython-311-aarch64-linux-gnu.so
17:ffff86c7f000 default file=/usr/lib64/python3.11/lib-dynload/_ctypes.cpython-311-aarch64-linux-gnu.so anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
18:ffff86c80000 default file=/usr/lib64/python3.11/lib-dynload/_ctypes.cpython-311-aarch64-linux-gnu.so anon=4 dirty=4 active=0 N0=4 kernelpagesize_kB=4
19:ffff86c8e000 default anon=4 dirty=4 active=0 N0=4 kernelpagesize_kB=4
20:ffff86cf0000 default file=/usr/lib64/libc.so.6 mapped=314 mapmax=21 N0=201 N1=113 kernelpagesize_kB=4
21:ffff86e71000 default file=/usr/lib64/libc.so.6
22:ffff86e8d000 default file=/usr/lib64/libc.so.6 anon=3 dirty=3 active=0 N0=3 kernelpagesize_kB=4
23:ffff86e90000 default file=/usr/lib64/libc.so.6 anon=2 dirty=2 active=0 N0=2 kernelpagesize_kB=4
24:ffff86e92000 default anon=4 dirty=4 active=0 N0=4 kernelpagesize_kB=4
25:ffff86ea0000 default file=/usr/lib64/libm.so.6 mapped=16 mapmax=12 N1=16 kernelpagesize_kB=4
26:ffff86f20000 default file=/usr/lib64/libm.so.6
27:ffff86f2f000 default file=/usr/lib64/libm.so.6 anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
28:ffff86f30000 default file=/usr/lib64/libm.so.6 anon=1 dirty=1 active=0 N0=1 kernelpagesize_kB=4
29:ffff86f40000 default file=/usr/lib64/libpython3.11.so.1.0 mapped=798 mapmax=2 active=797 N0=531 N1=267 kernelpagesize_kB=4
30:ffff872df000 default file=/usr/lib64/libpython3.11.so.1.0
31:ffff872e1000 default file=/usr/lib64/libpython3.11.so.1.0 anon=22 dirty=22 mapped=36 mapmax=2 active=14 N0=36 kernelpagesize_kB=4
32:ffff87310000 default file=/usr/lib64/libpython3.11.so.1.0 anon=291 dirty=291 active=0 N0=291 kernelpagesize_kB=4
33:ffff87433000 default anon=4 dirty=4 active=0 N0=4 kernelpagesize_kB=4
34:ffff87483000 default file=/usr/lib/ld-linux-aarch64.so.1 mapped=36 mapmax=21 N0=5 N1=31 kernelpagesize_kB=4
35:ffff874ae000 default file=/usr/lib64/gconv/gconv-modules.cache mapped=7 mapmax=8 N1=7 kernelpagesize_kB=4
36:ffff874b5000 default anon=2 dirty=2 active=0 N0=2 kernelpagesize_kB=4
37:ffff874b7000 bind:2 anon=1 dirty=1 active=0 N2=1 kernelpagesize_kB=4
38:ffff874b8000 default anon=3 dirty=3 active=0 N0=3 kernelpagesize_kB=4
39:ffff874be000 default
40:ffff874c0000 default
41:ffff874c1000 default file=/usr/lib/ld-linux-aarch64.so.1 anon=2 dirty=2 active=0 N0=2 kernelpagesize_kB=4
42:ffff874c3000 default file=/usr/lib/ld-linux-aarch64.so.1 anon=2 dirty=2 active=0 N0=2 kernelpagesize_kB=4
43:fffffa6ef000 default stack anon=10 dirty=10 active=1 N0=10 kernelpagesize_kB=4
[root@localhost ~]# cat /sys/devices/system/node/node2/meminfo
Node 2 MemTotal:         131072 kB
Node 2 MemFree:          131068 kB
Node 2 MemUsed:               4 kB
Node 2 SwapCached:            0 kB
Node 2 Active:                0 kB
Node 2 Inactive:              4 kB
Node 2 Active(anon):          0 kB
Node 2 Inactive(anon):        4 kB
Node 2 Active(file):          0 kB
Node 2 Inactive(file):        0 kB
Node 2 Unevictable:           0 kB
Node 2 Mlocked:               0 kB
Node 2 Dirty:                 0 kB
Node 2 Writeback:             0 kB
Node 2 FilePages:             0 kB
Node 2 Mapped:                0 kB
Node 2 AnonPages:             4 kB
Node 2 Shmem:                 0 kB
Node 2 KernelStack:           0 kB
Node 2 PageTables:            0 kB
Node 2 SecPageTables:         0 kB
Node 2 NFS_Unstable:          0 kB
Node 2 Bounce:                0 kB
Node 2 WritebackTmp:          0 kB
Node 2 KReclaimable:          0 kB
Node 2 Slab:                  0 kB
Node 2 SReclaimable:          0 kB
Node 2 SUnreclaim:            0 kB
Node 2 AnonHugePages:         0 kB
Node 2 ShmemHugePages:        0 kB
Node 2 ShmemPmdMapped:        0 kB
Node 2 FileHugePages:         0 kB
Node 2 FilePmdMapped:         0 kB
Node 2 HugePages_Total:     0
Node 2 HugePages_Free:      0
Node 2 HugePages_Surp:      0
Node 2 RemoteMemPreonline:    0 kB
```

对得上的一行是 `ffff874b7000 bind:2 anon=1 dirty=1 active=0 N2=1 kernelpagesize_kB=4`。`bind:2` 表示这段映射只从节点 2 分配。`N2=1` 表示这一页在节点 2。分配前节点 2 的 `MemUsed` 和 `AnonPages` 是 0，分配后都是 4 kB，`MemFree` 从 131072 kB 变成 131068 kB，正好一页。Python 自己的堆、栈和库映射大多是 `N0` 或 `N1`，那些不是这次 mbind 的那一页。

命令里的 mem_id、节点号、pid 是这次运行的值。以后重做时换成当次打印的值。
