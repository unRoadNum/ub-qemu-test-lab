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

## 第三步：同 Guest 环回

非正式实验。把已经合入的最小 UBM 控制面和 Decoder 数据面串起来：export 2MiB，从这次 export 读出 uba / tokenid / size，从 sysfs 读出 scna / dcna，调用已有的 `ubm_client.py add`，再只 import 返回的 hpa，mmap 后做全量比对。比对成功后、unimport 之前，在 import 映射的偏移 `0x1000` 写入标记 `STAGE3-WB`，不 `msync`，再从 export 的 `obmm_shmdev` 读回同一偏移。不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。可复制的宿主机 / Guest 启动顺序、期望的 QEMU 日志（`ub-decoder: hit ... write`，走表 `success get tecte_tag(0x0) by dst_eid(0x2)`）和 `skip_cache_maintain=1` 的可见性说明在 [`docs/stage3-commands.md`](../docs/stage3-commands.md)。

| 文件 | 作用 |
| --- | --- |
| `obmm_stage3_helper.c` | export / fill / import / compare / poke / readback / unimport / unexport。ioctl 布局与上面的 `obmm_import_only.c`、`obmm_unimport.c` 以及同版本 `include/uapi/ub/obmm.h` 一致。`poke` / `readback` 不是新 ioctl，只是按 fill/compare 的方式 mmap 已有 shmdev：`poke` 在给定偏移写入标记，不 `msync`，`readback` 读同一偏移。没有把 Exp13 的 UBA、tokenid、CNA、HPA 写成默认值。 |
| `stage3_loopback.py` | 编排：读 sysfs 活 CNA，调 helper export，调现有 `control-plane/guest/ubm_client.py`（Guest 上通常是 `/root/ub-min-ubm/ubm_client.py`）做 add，用返回的 hpa 做 import，再 compare。compare 成功后对 import mem_id 做 `poke`，再对 export mem_id 做 `readback`。 |

在 aarch64 Guest 里编译并运行（最小 UBM 已经按 `control-plane/README.md` 听在官方套接字上）：

```bash
gcc -O2 -Wall -o obmm_stage3_helper obmm_stage3_helper.c
python3 stage3_loopback.py \
  --helper ./obmm_stage3_helper \
  --ubm-client /root/ub-min-ubm/ubm_client.py
```

`/dev/obmm_shmdev*` 仍是字符设备，helper 用 `mmap` 读写，不要 `pread`。import 的 `addr` 来自 add 响应里的 hpa；响应里的 handle 只用于事后 delete。写回标记 `STAGE3-WB` 和填充标记 `STAGE3-LB` 不是同一串，偏移固定在这次映射内部的 `0x1000`。QEMU 已经打出 `ub-decoder: hit ... write` 而 export 仍是旧数据时，先看 `modprobe` 的 `skip_cache_maintain=1`，不要为此改 QEMU。
