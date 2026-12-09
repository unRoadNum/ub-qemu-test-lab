# UB cache 讨论

清单第 2 条：页映射、页属性，以及 UB 底层发生了什么。清单第 3 条：一次写什么时候算写出去。第 3 条不另建目录。观察步骤在 [README.md](README.md)。

这份记录分三层。

- 这次 QEMU 实验室运行打出的 `/proc` 读数和 QEMU 日志。
- 驱动源码里的调用关系。这些是代码结论。这次运行没有把调用链逐条再打日志核对。
- 华为 UB 协议。协议文本没有确认 drain 寄存器的含义。文中的 `+0x24` 和 `+0x28` 按驱动源码和这次 QEMU stub 分开写。

## 第 2 条

### NORMAL 和 OSYNC

打开 `/dev/obmm_shmdevN` 时不带 `O_SYNC`，驱动记下 `OBMM_MMAP_NORMAL`。驱动注释写的是 cc-mmap。带 `O_SYNC` 时记下 `OBMM_MMAP_OSYNC`，注释是 nc-mmap。

`mem_state_to_pgprot` 对 NORMAL 保持普通可缓存内存，对 `NORMAL_NC` 使用 `pgprot_writecombine`。

这次 import 的 shmdev 用 `O_RDWR` 打开，没有 `O_SYNC`。按驱动代码，这次是 `OBMM_MMAP_NORMAL`。运行时 PTE 的缓存属性位没有读。`maps` 和 `smaps` 的 `VmFlags` 不记录这些位。pagemap 的 8 字节项里也没有这些位。

### MAR 的 cc 窗口和 nc 窗口

MAR 的 cc 和 nc 是两段地址窗口。同一段窗口内部没有再做一次缓存切换。窗口名字里的 cacheable 是窗口名称，和 Linux PTE 的缓存属性是两回事。

固件日志里的窗口基址以 MB 为单位，驱动左移 20 位，得到下面的字节地址。

- MAR0：cc `[0x40000000000, 0x48000000000)`，nc `[0x60000000000, 0x68000000000)`
- MAR3：cc `[0x48000000000, 0x50000000000)`，nc `[0x68000000000, 0x70000000000)`
- MAR4：cc `[0x50000000000, 0x60000000000)`，nc `[0x70000000000, 0x80000000000)`

这次 import 的 HPA `0x40000000000` 在 MAR0 cc 窗口的起点。

### MAR 编号

MAR0、MAR3、MAR4 是同一个控制器上的 UB memory decoder 编号。编号是 decoder id。它们不是缓存模式的名字。固件填写 `mar_id` 0 到 4。MAR1 和 MAR2 的 size 为 0，启动日志里因此只出现 MAR0、MAR3、MAR4。驱动 v1 的 `ub_mem_num` 是 5，drain 扫描这 5 个 decoder。

### 关闭映射时的 flush 和 drain

`munmap` 或进程退出走到 `remove_vma`，然后是 `obmm_vma_close`、`obmm_region_flush_range`、`flush_import_region`、`flush_cache_by_pa`。`flush_cache_by_pa` 做 CPU 侧 cache 维护。之后是 `ub_write_queue_flush`、`ub_mem_drain_start`、`hi_mem_drain_start`。`hi_mem_drain_start` 对每个 MAR 的 `+0x24` 先写 0，再写 1。

drain 嵌在同一次 close 的调用链里。它不是 close 完成之后另一次独立动作。

不是每次 close 都会 drain。`obmm_vma_close` 要求 `mmap_mode == OBMM_MMAP_NORMAL`。`flush_import_region` 只在 `cache_ops` 为 `OBMM_SHM_CACHE_WB_INVAL` 或 `OBMM_SHM_CACHE_WB_ONLY` 时调用 `ub_write_queue_flush`。`OBMM_SHM_CACHE_INVAL` 做 CPU cache 维护，不启动 drain。

### cache_ops

权限变化之后，`cache_ops` 由 reader、writer 计数决定：

```c
if (old_w > 0 && new_w == 0)
    return new_r > 0 ? OBMM_SHM_CACHE_WB_ONLY : OBMM_SHM_CACHE_WB_INVAL;
if (old_r > 0 && new_r == 0 && new_w == 0)
    return OBMM_SHM_CACHE_INVAL;
return OBMM_SHM_CACHE_NONE;
```

### skip_cache_maintain

`skip_cache_maintain` 是 obmm 的模块加载参数。值为 1 时，`flush_cache_by_pa` 返回 0，跳过 `hisi_soc_cache_maintain`。后面的 drain 仍会执行。对过的那棵内核树里有 `hisi_soc_cache_maintain` 的调用，没有这个函数的实现。

这次没有重新核对当时的模块参数。更早的实验加载时用的是 `skip_cache_maintain=1`。

### close 以外的 flush

- `OBMM_SHMDEV_UPDATE_RANGE`：所有权更新。
- unimport 时 `release_import_memory` 在丢掉 import PA 之前做 `OBMM_SHM_CACHE_INVAL`。`INVAL` 不 drain。
- `alloc_export_memory_pid` 对导出的用户页做 `WB_INVAL`。
- `clear_block` 先 `memset` 池内存，再做 `WB_INVAL`。

export 侧这些 flush 只做 CPU cache 维护。drain 出现在 import 侧的 `flush_import_region`，并且只在 `WB_INVAL` 或 `WB_ONLY` 时出现。

### ub_write_queue_flush 和这次的 QEMU stub

`ub_write_queue_flush` 不做 CPU cache 维护。它按 scna 找到本端 UB 控制器，启动 MAR drain，并轮询完成，上限 1000 ms。`hi_mem_drain_state` 读 `+0x28` 的低位。

`obmm_region_flush_range` 上的注释是 “clear cache and ubus queue”。这是驱动注释。华为 UB 协议文本没有确认 drain 寄存器的含义，这里不把该注释写成协议规定。

这次 QEMU 的 drain stub 把 `+0x24` 做成可写，`+0x28` 读回 1。写队列被排空这件事，stub 没有模拟。

### 这次运行看到的

握着映射的进程是 pid 4316，import 设备是 `/dev/obmm_shmdev2`。`maps` 一行：

```text
ffffb0c00000-ffffb0e00000 rw-s 00000000 00:05 428 /dev/obmm_shmdev2
```

区间 2 MiB，共享，可读写。`smaps` 里 Rss 为 0，因为这个进程只 sleep。

读一个字节之前和之后，pagemap 都是 `entry=0x0 present=0 pfn=0x0 pa=0x0`。经 `/proc/4316/mem` 读 1 字节，打印 `read1=b'S'`，这是 `STAGE3-LB` 的第一个字节。

对这个设备映射，pagemap 读不到 PFN。全 0 是 `VM_PFNMAP` 在 pagemap 里的洞，对应的物理页不是 0。映射还在：`maps` 有这行 VMA，这一字节也读到了数据。非官方 OBMM 笔记写 shmdev 的 mmap 使用 `remap_pfn_range`。

这次 1 字节读期间，QEMU 打出：

```text
success get tecte_tag(0x0) by dst_eid(0x2)
ub-decoder: hit pa=0x40000000000 size=1 hpa=0x40000000000 uba=0xffffffe00000 dcna=0xc tokenid=66 gpa=0x4f200000 read
```

这是 QEMU 对这次访问的记录。Linux PTE 里的 PFN 不在这行日志里。

## 第 3 条

一次写什么时候算写出去，这里有两个时刻：写完立刻从 export 侧读回，以及 `munmap` 之后再读回。

立刻这一下已经对上。import 偏移 `0x1000` 写入 `STAGE3-WB`，export 侧读回是 `writeback offset 0x1000 len 9 match`。QEMU 记下了 decoder 的 write hit。

这次 QEMU 环境没有 CPU cache。TCG 不模拟 CPU cache，Guest 的 store 直接进入后端。`munmap` 之后再读一次，看不到关闭时有一条脏的 CPU cache line 被写出去。第 3 条在这个目的上停在这里。不为这个目的结束 pid 4316。

`/proc/<pid>/maps` 和 `smaps` 显示 VMA 还在不在。`/proc/<pid>/mem` 可以经这个进程读映射里的字节。pagemap 给不出 PFN。这三处都看不到 CPU cache 的脏行。`/proc/kpageflags` 按 PFN 索引，和这次的映射接不上。它的标志是 Linux 页标志，不是 CPU cache line 的脏状态。

export 侧的内容用现有 readback，读 export 的 `/dev/obmm_shmdev1`。关闭时的 drain 日志在 QEMU 日志里。
