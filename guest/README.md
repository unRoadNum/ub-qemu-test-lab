# guest

存放我们自己的 export/import 测试程序和构建说明。不要在这里提交 Guest 内核源码或磁盘镜像。

## 本次验证用的两个小程序

| 文件 | 作用 |
| --- | --- |
| `obmm_unimport.c` | 只对指定 `mem_id` 做 `OBMM_CMD_UNIMPORT`。用来卸掉崩溃残留的 import，保留已经做好的 export。 |
| `obmm_import_only.c` | Decoder 表已经配好之后，只做 import + mmap + 第一次读。不再 export。 |

ioctl 号和结构来自同版本 `include/uapi/ub/obmm.h`：`OBMM_CMD_UNIMPORT` 是 `_IOW('x', 3, struct obmm_cmd_unimport)`，`OBMM_CMD_IMPORT` 是 `_IOWR('x', 1, struct obmm_cmd_import)`，import flags 用 `ALLOW_MMAP=0x1`。`/dev/obmm_shmdev*` 是字符设备，用 `mmap` 读，不要 `pread`。

在 aarch64 Guest 里编译：

```bash
gcc -O2 -o obmm_unimport obmm_unimport.c
gcc -O2 -o obmm_import_only obmm_import_only.c
```

用法：

1. 完整的 export/import 程序若在空表上 SIGBUS，失败的 import 会留在 `/dev/obmm` 上，export 通常还在。只卸这个残留 import，例如本次验证里是 `mem_id=2`：`./obmm_unimport 2`。确认 export 的 shmdev 还在，不要把 export 也卸掉。
2. 在宿主机 monitor 里 `ub-decoder-add` 并 `ub-decoder-query` 确认表项之后，再跑 `./obmm_import_only`。

`obmm_import_only.c` 里的 `tokenid`（66）、`addr`（`0x40000000000`）、`length`（`0x200000`）、`scna`（`0x1`）、`dcna`（`0xc`）是这次 Exp13 验证时 export 打出来、并且和 `ub-decoder-add` 对上的测试值。下一次跑如果 tokenid 或地址变了，改这份源码再编译。这些数不是 QEMU 模型里的常数。
