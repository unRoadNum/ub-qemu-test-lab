# qemu/patches

存放我们自己的 QEMU 补丁。这里只放补丁，不放完整 QEMU 源码树。

这三张补丁针对用户机上的 openEuler QEMU 8.2 源码树 `/root/rpmbuild/BUILD/qemu-8.2.0`，用 `patch -p1` 打上。`ub-mar-decoder-table.patch` 里 `include/monitor/hmp.h` 的三个声明写在已有的 `#ifdef CONFIG_UB` 段内、紧挨 `hmp_info_ub*`。这是已经在该树上打过并编过的版本，不要换成上游 8.2 的 hunk（上游文件里没有这段 `#ifdef`，会打不上）。

## 补丁与顺序

必须按这个顺序叠加上去，不要打乱：

1. `ub-mar-drain-stub.patch` — MAR drain 寄存器存根（`+0x24` 可写，`+0x28` 读回 1）。
2. `ub-mar-access-log.patch` — MAR 窗口访问日志。`VIRT_UB_MEM_CC` 在这张补丁里已经是 I/O 区，未命中时记日志并返回 `MEMTX_DECODE_ERROR`。
3. `ub-mar-decoder-table.patch` — 可编程 UB Memory Decoder 表，以及 monitor 配表。CC 窗口的读写下改为先查这张表。

Decoder 是 QEMU 里一张可查询、由控制面写入的表。CPU 访问 MAR CC 窗口时按本端 PA（`obmm_import` mmap 的那份 PA）查表；命中后用表项里的 (UBA, dest CNA, tokenid) 走本 Guest 已有的 UMMU walker（`ummu_loopback_translate()`）；未命中或走表失败仍是 `MEMTX_DECODE_ERROR`，Guest 侧仍是 SIGBUS。路径是可编程表加上现有 UMMU 走表，不是把某段 PA 别名到某段 UBA。HPA、UBA、CNA、tokenid 都由配表写入，不写死在模型里。Exp13 用过的数值只出现在测试命令和 Guest 测试程序里。

同一张补丁还有一处同机环回接法：Guest 把 UEID 写入本机 Controller（`ubc0`）配置空间之后，把刚写下的 `ueid_low` / `ueid_high` 抄到同总线上的 `ub-endp`。不在设备初始化时写，不写死 `0x2`，也不把命令行 `eid=` 填进 `ueid_low`。走表仍按 dest CNA 找到 peer，再用 `ub_dev_get_ueid()` 读 peer。这不是协议要求真对端抄本地 Controller 的 UEID。说明见 [docs/decoder-table.md](../../docs/decoder-table.md)。

## 应用与编译

不要 `ninja install`，不要 `rpmbuild -bc`（会重新解包，丢掉已经打上的补丁），不要覆盖 `/usr/bin`。只编 `qemu-system-aarch64`，再拷到现有启动脚本用的绝对路径。继续用 `/root/ub-qemu/qemu-system-aarch64` 和 `-L /usr/share/qemu`。

```bash
cd /root/rpmbuild/BUILD/qemu-8.2.0
patch -p1 < /path/to/ub-mar-drain-stub.patch
patch -p1 < /path/to/ub-mar-access-log.patch
patch -p1 < /path/to/ub-mar-decoder-table.patch

cd /root/rpmbuild/BUILD/qemu-8.2.0/build
ninja qemu-system-aarch64
cp -a qemu-system-aarch64 /root/ub-qemu/qemu-system-aarch64
```

若前两张已经在树上，只打第三张。打之前可以用 `patch -p1 --dry-run`。换二进制之前先停掉正在跑的 `qemu-system-aarch64`。

## Monitor 命令

启动参数里需要 monitor 套接字（加在宿主机的 `run_qemu.sh` 上，不要在 aarch64 Guest 里连），例如：

```
-monitor unix:/root/ub-qemu/monitor.sock,server,nowait
```

然后在宿主机上 `socat - UNIX-CONNECT:/root/ub-qemu/monitor.sock`。断开用 `Ctrl-C`。在 monitor 里敲 `quit` 或 `exit` 会关掉整台 QEMU。

```
ub-decoder-add hpa_base size uba dcna tokenid [mar_id] [decoder_id]
ub-decoder-del handle
ub-decoder-query
```

- `ub-decoder-add` 成功后打印 `handle=`（从 1 起）。范围重叠、size 为 0、地址溢出，或 tokenid 超过 20 bit 会失败。
- 添加时若 dest CNA 在本 QEMU 里还看不到，只打警告，表项仍写入。真正访问时 CNA 必须能解析到本机设备，且 UMMU 走表必须成功，否则仍是 SIGBUS。
- `ub-decoder-del` 按 handle 删除。`ub-decoder-query` 列出当前表。
- 查找只按本端 PA 范围，不按 `decoder_id` 过滤（当前只接了 CC 窗口）。

Exp13 对照试验的一组值只作为测试例子，没有写进 QEMU 模型。下一次 export 如果打出不同的 UBA 或 tokenid，改的是这条命令，不是模型：

```
ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0
```

含义：本端 HPA `[0x40000000000, 0x40000000000+2MiB)` → UBA `0xffffffe00000`，dest CNA `0xc`，tokenid `66`，MAR0 / decoder 0。

建议顺序：Guest 先完成 export（记下 UBA / tokenid）→ monitor 配表 → 把同一段 HPA 交给 import。配表前访问 import PA，预期是 `ub-decoder: miss` 加 SIGBUS。

行为、限制和这次已经跑通的结果见 [docs/decoder-table.md](../../docs/decoder-table.md)。非正式过程记录在 [docs/decoder-verify-notes.md](../../docs/decoder-verify-notes.md)，那不是正式 P3。
