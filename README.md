# ub-qemu-test-lab

QEMU 上的 UB/OBMM 实验仓库：记录对 openEuler QEMU 与 Guest 的改动，对接公开 UBS Engine，以及 Decoder 数据面和最小 UBM 控制面的设计与代码。

QEMU 侧已放入 drain stub、MAR access log 和可编程 Decoder 表三张补丁；Guest 侧有卸残留 import、配表之后只做 import 的两个小程序，以及第三步同 Guest 环回（export、用本次活参数加表、只 import 返回的 HPA、全量比对，再在 import 映射上写回并从 export shmdev 读回）。最小 UBM 控制面在 `control-plane/`，是实验室替身，不是正式 P3，也不替代 T02。第三步环回是非正式实验，不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。完整 UBS Engine 源码仍不放进本仓库。

## 目录

- `qemu/patches/`：我们自己的 QEMU 补丁（drain stub、access log、Decoder 表）。这里只放补丁，不放完整 QEMU 源码树。应用顺序和 monitor 命令见 `qemu/patches/README.md`。
- `guest/`：我们自己的 export/import 测试程序和构建说明，含第三步环回的 `obmm_stage3_helper.c` 与 `stage3_loopback.py`。不放 Guest 内核或磁盘镜像。启动顺序见 `docs/stage3-commands.md`。
- `control-plane/`：最小 UBM、对照用小客户端，以及宿主机上只转发 add/del/query 的窄通道代理。南向用 SSH 反向转发，不把 guestfwd 当数据通道。guestfwd 已从实验室 `run_qemu.sh` 去掉、只留 `hostfwd=tcp::2222-:22` 时，先启动 QEMU，等 `ssh -p 2222` 能登录，再在宿主机跑 `control-plane/host/start_southbound.sh`。命令行里若还留着 guestfwd，代理仍须先于 QEMU。运行顺序见 `control-plane/README.md`。
- `docs/`：四阶段计划、社区邮件笔记和接口设计。阶段划分见 `docs/PLAN.md`。Decoder 表的行为说明和一次非正式验证记录也在这里。最小 UBM 的方案是 `docs/最小UBM控制面方案.md`，guestfwd 为什么不能当数据通道、以及为什么推荐从 `run_qemu.sh` 去掉它，见 `docs/run_qemu-guestfwd.md`。第三步同 Guest 环回的命令、写回步骤、期望的 QEMU 日志和 2026-12-05 核对记录在 `docs/stage3-commands.md`。
- `experiments/`：按实验分的目录。每个子目录只放该实验自己的程序、步骤和记录。共用的 QEMU 补丁、Guest 小程序和最小 UBM 仍在原来的位置。清单见 `experiments/README.md`。
- `third_party/`：第三方依赖的位置。UBS Engine 以后以 submodule 放在这里，不把上游源码直接拷进本仓库。

## 不要提交的内容

不要提交完整的 QEMU 或内核源码树、磁盘镜像、RPM、原始日志或构建产物。对应规则写在 `.gitignore` 中。

公开的 UBS Engine 以后应作为 submodule 加到 `third_party/`，指向 <https://github.com/openeuler-mirror/ubs-engine>，不要把该仓库 vendor 进本仓库。
