# ub-qemu-test-lab

QEMU 上的 UB/OBMM 实验仓库：记录对 openEuler QEMU 与 Guest 的改动，对接公开 UBS Engine，以及后续 Decoder 数据面和最小 UBM 控制面的设计与代码。

当前提交只建立目录脚手架，不含补丁、测试程序、控制面实现或上游源码。

## 目录

- `qemu/patches/`：我们自己的 QEMU 补丁。计划放置 drain stub、access log，以及后续 Decoder 相关改动。这里只放补丁，不放完整 QEMU 源码树。
- `guest/`：我们自己的 export/import 测试程序和构建说明。不放 Guest 内核或磁盘镜像。
- `control-plane/`：后续的最小 UBM，以及给 Decoder 下发配置的客户端。
- `docs/`：四阶段计划、社区邮件笔记和接口设计。阶段划分见 `docs/PLAN.md`。
- `third_party/`：第三方依赖的位置。UBS Engine 以后以 submodule 放在这里，不把上游源码直接拷进本仓库。

## 不要提交的内容

不要提交完整的 QEMU 或内核源码树、磁盘镜像、RPM、原始日志或构建产物。对应规则写在 `.gitignore` 中。

公开的 UBS Engine 以后应作为 submodule 加到 `third_party/`，指向 <https://github.com/openeuler-mirror/ubs-engine>，不要把该仓库 vendor 进本仓库。
