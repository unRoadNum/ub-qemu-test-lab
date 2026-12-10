# remote-numa

清单第 4 条。同一条单 Guest 环回：export，用本次运行读到的参数加 Decoder 表，再用返回的 HPA 做 import。import 的 flags 从 `OBMM_IMPORT_FLAG_ALLOW_MMAP` 改为 `OBMM_IMPORT_FLAG_NUMA_REMOTE`。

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
