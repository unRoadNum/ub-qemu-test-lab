# page-attrs-allow-mmap

第 2 条：在 `ALLOW_MMAP` 的 import 路径上，看页映射、页属性，以及 UB 底层发生了什么。

第 3 条（一次写什么时候算写出去）也记在这个目录，不另建目录。代码结论和这次运行看到的现象在 [ub-cache-discussion.md](ub-cache-discussion.md)。`remote_numa` 不在这里做，它是清单第 4 条。

基线环回见 [../loopback-allow-mmap/](../loopback-allow-mmap/)。

## 要看的三样

映射还在时看前两样。第三样是关掉映射的时候。

1. `/proc/<pid>/maps` 和 `smaps` 把这段 import 记成什么 VMA。
2. 页表项指向的物理地址，是不是这次 Decoder 用的那个 HPA。
3. 关掉映射时，为什么会走到 MAR 的 drain。源码调用链已经对过。drain 在协议里具体清的是 CPU cache，还是总线上尚未完成的写，文档里还没有对上，不能当成已经确认。

## 第 1 样：映射还在时看 maps 和 smaps

现有 helper 在比对之后马上 `munmap`。`stage3_loopback.py --keep` 只留下 export/import 区域和 Decoder 表，不会留下一个还握着映射的进程。所以要另开一个进程，用 `O_RDWR`、不带 `O_SYNC` 打开 import 的 `/dev/obmm_shmdevN`，mmap 之后停住。

`/dev/obmm_*` 匹配不到控制设备 `/dev/obmm`。`/dev/obmm` 在 obmm 模块加载时出现。`/dev/obmm_shmdevN` 要等一次 export 或 import 建出 region 之后才出现。环回脚本默认结束时会清理区域。Guest 上如果只看到 `/dev/obmm_*` 不存在，还要再看 `/dev/obmm` 在不在。

在环回已经成功、import 的 shmdev 还在时：

```bash
python3 - <<'PY'
import mmap, os, time
path = "/dev/obmm_shmdev2"   # 换成这次 import 打出的 shmdev
size = 0x200000
fd = os.open(path, os.O_RDWR)  # 不带 O_SYNC，对应 ALLOW_MMAP 下的 NORMAL
m = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
print("pid=%d path=%s" % (os.getpid(), path), flush=True)
time.sleep(3600)
PY
```

另开一个终端：

```bash
grep obmm_shmdev /proc/<pid>/maps
grep -A 20 obmm_shmdev /proc/<pid>/smaps
```

`maps` 和 `smaps` 的 `VmFlags` 不记录页表里的缓存属性位。这一步只回答 VMA 是什么映射，不回答这一页能不能进 CPU cache。

### 这次第 1 样的读数

这次握着 import 映射的进程是 pid 4316，设备是 `/dev/obmm_shmdev2`。`maps` 一行：

```text
ffffb0c00000-ffffb0e00000 rw-s 00000000 00:05 428 /dev/obmm_shmdev2
```

区间长度 `0x200000`（2 MiB），共享，可读写。`smaps` 里 Rss 为 0，这个进程只 sleep。

## 第 2 样：pagemap，以及经 /proc 读一个字节

第 2 样要看页表项里的物理地址是不是这次 Decoder 的 HPA。这次用 pagemap 读，并经 `/proc/<pid>/mem` 读映射起始处的 1 字节。

pid 和虚拟地址换成那次运行自己的值：pid 用握着映射的进程打印的 pid，虚拟地址用 `maps` 里该 shmdev 行的起始地址。下面两段是这次实际用的，pid 为 `4316`，虚拟地址为 `0xffffb0c00000`。

先读 pagemap。读一个字节之后，用同一段再读一次。

```bash
python3 - <<'PY'
import os, struct
pid = 4316
va = 0xffffb0c00000
page = 4096
off = (va // page) * 8
with open("/proc/%d/pagemap" % pid, "rb") as f:
    f.seek(off)
    entry = struct.unpack("<Q", f.read(8))[0]
present = (entry >> 63) & 1
pfn = entry & ((1 << 55) - 1)
print("entry=0x%x present=%d pfn=0x%x pa=0x%x" % (entry, present, pfn, pfn * page))
PY
```

经 `/proc/<pid>/mem` 读一个字节：

```bash
python3 - <<'PY'
import os
fd = os.open("/proc/4316/mem", os.O_RDONLY)
os.lseek(fd, 0xffffb0c00000, os.SEEK_SET)
b = os.read(fd, 1)
print("read1=%r" % b)
os.close(fd)
PY
```

这次读字节之前和之后，pagemap 都是 `entry=0x0 present=0 pfn=0x0 pa=0x0`。全 0 不表示没有映射。对这个设备映射，pagemap 读不到 PFN。全 0 是 `VM_PFNMAP` 在 pagemap 里的洞，物理页不是 0。`read1=b'S'` 是 `STAGE3-LB` 的第一个字节，这一字节从映射里读到了。

同一时间 QEMU 打出 `success get tecte_tag(0x0) by dst_eid(0x2)`，以及 `ub-decoder: hit pa=0x40000000000 size=1 hpa=0x40000000000 uba=0xffffffe00000 dcna=0xc tokenid=66 gpa=0x4f200000 read`。这是 QEMU 记下的这次访问。Linux PTE 的 PFN 不在这行日志里，所以第 2 样没有从 PTE 读到 HPA。

运行时 PTE 的缓存属性位这次没有读。按驱动代码，不带 `O_SYNC` 的这次打开是 `OBMM_MMAP_NORMAL`。调用链、MAR 窗口和 drain 寄存器的说明在 [ub-cache-discussion.md](ub-cache-discussion.md)。

## 第 3 条：一次写什么时候算写出去

一次写什么时候算写出去，看两个时刻：写完立刻从 export 侧读回，以及 `munmap` 之后再读回。

立刻这一下已经对上。import 偏移 `0x1000` 写入 `STAGE3-WB`，export 侧读回打印 `writeback offset 0x1000 len 9 match`。QEMU 记下了 decoder 的 write hit。

这次 QEMU 没有 CPU cache。TCG 不模拟 CPU cache，Guest 的 store 直接进入后端。`munmap` 之后再读一次，看不到关闭时把一条脏的 CPU cache line 写出去。第 3 条在这个目的上停在这里。pid 4316 继续留着。

`maps` 和 `smaps` 显示 VMA 还在不在。`/proc/<pid>/mem` 能通过该进程读映射里的字节。pagemap 给不出 PFN。这几处都看不到 CPU cache 的脏行。`/proc/kpageflags` 按 PFN 索引，和这次对不上。它的标志是 Linux 页标志，不是 CPU cache line 的脏状态。

export 侧内容用现有 readback，读 export 的 `/dev/obmm_shmdev1`。关闭时的 drain 日志在 QEMU 日志里。关掉映射时为什么会走到 MAR drain，调用链在 [ub-cache-discussion.md](ub-cache-discussion.md)。drain 寄存器在华为 UB 协议文本里的含义没有确认。
