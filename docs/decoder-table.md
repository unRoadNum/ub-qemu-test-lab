# UB Memory Decoder 表

补丁在 `qemu/patches/`，应用顺序、编译方式和 monitor 命令以 [qemu/patches/README.md](../qemu/patches/README.md) 为准。本文只记数据面在做什么，以及已经在用户机上看到的结果。

Decoder 是 QEMU 里一张可查询、由控制面写入的表。CPU 访问 MAR CC 窗口时按本端 PA 查表；命中后用表项里的 (UBA, dest CNA, tokenid) 走本 Guest 已有的 UMMU/export 映射；未命中或翻译失败仍返回 `MEMTX_DECODE_ERROR`（Guest 侧 SIGBUS）。没有把 `0x40000000000` 写死到某块 export UBA 上。配表通道是 monitor 命令 `ub-decoder-add` / `ub-decoder-del` / `ub-decoder-query`，不造假硬件 cmdq。

表项字段：本端 HPA 范围（`hpa_base` + `size`）、UBA、destination CNA、tokenid，以及可选的 `mar_id` / `decoder_id`（记账用；CC 默认 decoder 0）。这些值由配表写入。Exp13 用过的 `0x40000000000` / `0xffffffe00000` / CNA `0xc` / tokenid `66` 只出现在测试命令和 `guest/obmm_import_only.c` 里。

命中之后：

1. CPU 访问 `VIRT_UB_MEM_CC` 窗口内的 PA。
2. 按 PA 查表。未命中或访问跨出表项范围 → `MEMTX_DECODE_ERROR`。
3. 命中：`uba_access = entry.uba + (pa - entry.hpa_base)`。
4. `ummu_loopback_translate()` 用 dest CNA 找到本 QEMU 里的设备，再用 tokenid + UBA 走现有 TECT → TCT → stage-1 页表。这是 Guest 已经编程的 UMMU 表，不是 PA↔UBA 别名。
5. 得到 GPA 后 `address_space_rw()` 读写 Guest RAM。

单 Guest 环回：dest CNA 必须是本 QEMU 里已有的实体或端口 CNA。没有实现官方硬件 cmdq、MATT、`QUERY_UB_MEM_ROUTE_CMD`、TCG USI 或同节点 SHARE。NC 窗口仍未映射。没有 Decoder TLB，每次访问都走表。

<p style="color: red; font-weight: bold;">在只有一个 Guest、一条 ubus.0、一台 ummu.0 的情况下，又用环回把「对端」做在本机里，所以走表才落回这台本机 UMMU。这是同机模拟对端的接法，是我们自己的模拟环境导致的，并不是理论上合理的做法。按协议，对端设备的 UMMU 和本机 UBC 的 UMMU 不是同一台。</p>

在单 Guest 环回里，走表按 dest CNA 找到 peer 后，用 `ub_dev_get_ueid()` 读 peer 的 `ueid_low`，再到本机 `ummu.0` 的 kvtbl 里查 `dst_eid → tecte_tag`。kvtbl 里现有的 `0x2` 对上的是 Guest 写在 Controller（`ubc0`）上的 user，不是 peer 的 entity ID（加载驱动后 `cfg0:eid` 是 `0x3`），也不是命令行 `eid=`。原先加载驱动后 peer 的 `ueid_low` 仍是 0，所以会先出现 `cannot find tecte_tag by dst_eid 0x0`，再靠 tokenid 回退命中。

按协议，UEID 是「谁在使用这个 entity」。这套环回只有一个 Guest，对端做在本机，这个 user 就是 Controller 上已经写下的那个。因此 QEMU 在 Guest 把 UEID 写入 `ubc0` 的配置空间之后，把同一个值同步到同总线上的环回 peer，不在设备初始化时写，不写死 `0x2`，也不把命令行 `eid=` 填进 `ueid_low`。这是同机环回的实验室接法，不是协议要求对端必须抄一份本地 Controller 的 UEID；真对端会由那边的软件写自己的 user。走表路径本身不变。

## 已经看到的结果

2026-12-02 在用户的 openEuler QEMU 8.2 树上打过这张补丁（`patch -p1`，`ninja qemu-system-aarch64`，`cp -a` 到 `/root/ub-qemu/qemu-system-aarch64`，没有 `ninja install`，没有 `rpmbuild -bc`），并在单 Guest 环回里跑过。过程是非正式记录，不是正式 P3，见 [decoder-verify-notes.md](decoder-verify-notes.md)。

- 空表：`ub-decoder: miss pa=0x40000000000 size=8 read`，然后 SIGBUS（`Bus error`）。Guest 仍活着。
- `ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0` 之后，访问命中，日志是 `ub-decoder: hit`，并带上 `gpa=`，走的是现有 UMMU walker。
- 开头 8 字节读回 `0x4d492d3331505845`，小端 ASCII 为 `EXP13-IM`，与 export 侧 mmap 一致。
- 整段 2MiB 比对打印 `len 2097152 2097152 match`。

2026-12-05 另有一次非正式同 Guest 环回：经已经合入的最小 UBM 加表，再 import 返回的 HPA，整段比对仍是 `len 2097152 2097152 match`。走表时仍会打 `cannot find tecte_tag by dst_eid 0x0`，随后取到 tcte 并 `hit`。命令和当次打印见 [stage3-commands.md](stage3-commands.md)。这次不是阶段 4 的 Exp13 验收。
