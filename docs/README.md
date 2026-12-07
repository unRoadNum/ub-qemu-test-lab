# docs

存放四阶段计划、社区邮件笔记和接口设计。

已约定的阶段划分见 [PLAN.md](PLAN.md)。

[decoder-table.md](decoder-table.md) 记录已经放进 `qemu/patches/` 的可编程 Decoder 表：查表之后走现有 UMMU walker，以及用户机上已经看到的命中结果。[decoder-verify-notes.md](decoder-verify-notes.md) 是同一次实验的过程记录，保持非正式，不作为正式 P3，也不替代阶段计划里尚未做的验收。

[最小UBM控制面方案.md](最小UBM控制面方案.md) 把官方三层（UBS Engine → UBM 北向 RESTCONF → UBFM 管控驱动经内核写硬件）和实验室替身（小客户端、最小 UBM、SSH 反向转发加本机代理、QEMU HMP）分开写。这也不是正式 P3，不替代 T02。操作步骤在 [../control-plane/README.md](../control-plane/README.md)：guestfwd 已从 `run_qemu.sh` 去掉、只留 `hostfwd=tcp::2222-:22` 时，先启动 QEMU，再在宿主机跑 [../control-plane/host/start_southbound.sh](../control-plane/host/start_southbound.sh)。[run_qemu-guestfwd.md](run_qemu-guestfwd.md) 说明 guestfwd 为什么不能当数据通道，以及推荐把它从启动参数里去掉，这样代理不必先于 QEMU。若命令行里还留着它，地址是 `10.0.2.100`，代理仍须先于 QEMU，数据通道仍以 SSH `-R` 为准。

[stage3-commands.md](stage3-commands.md) 是第三步同 Guest 环回的可复制命令：export 2MiB，从本次 export 和 sysfs 取活参数，调用已有的 `ubm_client.py add`，只 import 返回的 HPA，再 mmap 做全量比对；比对成功后在 import 映射上写回标记 `STAGE3-WB`，并从 export 的 shmdev 读回。期望的 QEMU 日志是 `ub-decoder: hit ... write`，走表仍是 `success get tecte_tag(0x0) by dst_eid(0x2)`。`skip_cache_maintain=1` 下若 write 已打出而 export 仍是旧数据，先看可见性。程序在 [../guest/](../guest/)。这是非正式记录，不是正式 T02/P3，也不是 [PLAN.md](PLAN.md) 里阶段 4 的 Exp13 验收。
