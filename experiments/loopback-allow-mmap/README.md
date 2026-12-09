# loopback-allow-mmap

已跑通的单 Guest 环回，作为后面实验的基线。

顺序是：export，用活参数让最小 UBM 加 Decoder 表，再用返回的 HPA 做 import，然后 mmap 并全量比对。import 的 flags 是 `OBMM_IMPORT_FLAG_ALLOW_MMAP`。

这是非正式环回。不是正式 T02/P3，也不是 Exp13 验收。它没有验证 UBS Engine 的 FD、SHM、ADDR 三种借用。

## 文件

| 文件 | 作用 |
| --- | --- |
| `obmm_stage3_helper.c` | export、fill、import、compare、unimport、unexport |
| `stage3_loopback.py` | 读活的 CNA，调用 helper 和 `ubm_client.py`，串起环回 |
| `stage3-commands.md` | 从启动环境到跑环回的逐步命令 |

共用的最小 UBM 在 `../../control-plane/`。QEMU 补丁在 `../../qemu/patches/`。
