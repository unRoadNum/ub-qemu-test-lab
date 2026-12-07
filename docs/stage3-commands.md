# Route C 第三步：同 Guest 环回

非正式实验室步骤。把已经合入的控制面（最小 UBM + 宿主机代理 + SSH 反向转发）和数据面（QEMU Decoder 表）串成同一次 Guest 运行：

**export 2MiB → 用这次 export 和 sysfs 的活参数加表 → 只 import 返回的 hpa → mmap，做全量比对 → 在已经 import 的映射上写回一个标记，再从 export 的 `obmm_shmdev` 读回。**

程序在 [`guest/obmm_stage3_helper.c`](../guest/obmm_stage3_helper.c) 和 [`guest/stage3_loopback.py`](../guest/stage3_loopback.py)。控制面怎么启动，细节以 [`control-plane/README.md`](../control-plane/README.md) 为准。`run_qemu.sh` 里如果还留着 guestfwd，见 [`run_qemu-guestfwd.md`](run_qemu-guestfwd.md)。

**这是非正式记录，不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。** 本步不改 QEMU，不改 Decoder 数据面，不改最小 UBM，也不改南向脚本。公开材料里没有 UBFM 模块名或 ioctl，这里也不编造。写回只在 Guest 里对已经 import 的映射做 store，再从 export 的 shmdev 读。QEMU 里的写路径已经存在，本步不改它。

加表时若出现控制面文档里已记录的 `ub-decoder: add warning: dest CNA ... is not visible in this QEMU yet`，这是已知告警，不挡本步。不要为此加 QEMU 拓扑模型。

当前单 Guest 环回里，走表应出现 `success get tecte_tag(0x0) by dst_eid(0x2)`。这个 dest EID 来自已经合入的 UEID 同步：Guest 写到 Controller（`ubc0`）的 user 被抄到同总线上的环回 peer，不是本测试新写的常数，本步不改那条路径。2026-12-05 那次核对还在这条同步之前，日志里是 `cannot find tecte_tag by dst_eid 0x0`，见文末记录，不要把它当成现在的期望日志。

时区：Asia/Shanghai。

---

## 成功时长什么样

Guest 上 `stage3_loopback.py` 最后应出现：

```
writeback offset 0x1000 len 9 match
==== SUCCESS ====
import after add + full compare match + writeback match
```

helper 的正向比对行仍是（出现在写回之前）：

```
len 2097152 2097152 match
```

import 后第一次读的前 8 字节应是填充标记 `STAGE3-LB` 的前 8 个字符 `STAGE3-L`。写回标记是另一串 `STAGE3-WB`，写在偏移 `0x1000`，不是这 8 个字节。宿主机代理日志里应有对应的 `HMP <= ub-decoder-add ...`。脚本默认在写回成功后立刻 delete；要在表还在的时候 `ub-decoder-query`，运行时加 `--keep`。断开 `socat` 用 Ctrl-C，不要输入 `quit` / `exit`。

这次 store 在 QEMU 里应打 `ub-decoder: hit ... write`。走表仍应是 `success get tecte_tag(0x0) by dst_eid(0x2)`。标记、偏移和 `skip_cache_maintain=1` 的可见性说明见下面「写回」。

UBA、tokenid、scna、dcna、hpa、handle 每次以程序打印的活值为准。2026-12-05 那次碰巧和先前 Exp13 用过的数相同，原因写在文末的核对记录里，不是这套程序的默认值。

失败时常见的是：

- add 之前：`min UBM socket missing`。最小 UBM 没起来，或南向 `25001` 不通。
- import 时 `Bus error`，或宿主机 `ub-decoder: miss`。表没加上，或 import 的 `addr` 不是返回的 hpa。
- `len ... MISMATCH`。访问命中了，内容不一致。
- `writeback mismatch`。正向比对已经 match，export 侧没有读到 `STAGE3-WB`。先看 QEMU 有没有 `ub-decoder: hit ... write`。有的话按「写回」里的 cache 说明处理，不要立刻改 QEMU。
- `No ubc has cna of 0`，或 `not a known scna`。`scna` 没有从 sysfs 读到，被当成了 0。

---

## 0. 前置（本步不重装环境）

- QEMU aarch64 Guest 按现有 `/root/ub-qemu/run_qemu.sh` 运行（`ubc` + `ub-endp`、`ummu=on`、monitor 套接字已开）。
- 宿主机 `hostfwd`：`127.0.0.1:2222` → Guest 22。`scp` 用 `-P`，`ssh` 用 `-p`。
- Guest 上 `/dev/obmm` 要在。若不在，按此前非正式实验的同一行加载：

```bash
modprobe obmm mempool_size=16M skip_cache_maintain=1
```

mempool 用 `16M` 就够这次 2MiB。加载后再确认 `/dev/obmm` 存在。`skip_cache_maintain=1` 会跳过内核 cache 维护。QEMU 已经打出 `ub-decoder: hit ... write` 而 export 侧仍是旧填充时，先当成可见性 / cache 问题，不要立刻改 QEMU。说明见「写回」。

- 最小 UBM 已经在 Guest：`/root/ub-min-ubm/min_ubm.py`、`/root/ub-min-ubm/ubm_client.py`。仓库里的对应文件是 `control-plane/guest/`。
- 宿主机代理：`/root/ub-qemu/min-ubm/ub_decoder_proxy.py`（仓库里是 `control-plane/host/ub_decoder_proxy.py`）。
- 宿主机一条命令：`/root/ub-qemu/min-ubm/start_southbound.sh`（仓库里是 `control-plane/host/start_southbound.sh`）。
- Guest sshd 的生效配置：`AllowTcpForwarding yes`（用 `sshd -T` 看，不要只在文件里搜一行）。`GatewayPorts` 保持 `no`。改法和原因在 [`control-plane/README.md`](../control-plane/README.md)。

当前实验室的 `run_qemu.sh` 已经没有 guestfwd，网卡参数是 `-netdev user,id=n0,hostfwd=tcp::2222-:22`。这种情况下先开 QEMU，不必预先启动代理。等 `ssh -p 2222 root@127.0.0.1` 能登录，再在宿主机跑 [`control-plane/host/start_southbound.sh`](../control-plane/host/start_southbound.sh) 的 `start`（代理、SSH `-R`、最小 UBM 一次拉起）。手动分终端的等价步骤仍写在下面第 1 节。

若 `run_qemu.sh` 仍保留

```
guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000
```

必须先开代理，再开 QEMU。否则 QEMU 报 `Connection refused` / `Could not open guest forwarding device`。guestfwd 不是数据通路。握手成功也会在代理上留下一次大约 10 秒的读超时，请求缓冲里没有 JSON。南向仍然走 SSH `-R`。2026-12-05 下午第三步环回那次，命令行里还留着 guestfwd，所以当时代理是先开的。当天稍后已经从脚本里去掉，用 `start_southbound.sh` 在 QEMU 起来之后拉起南向，记录在 [`control-plane/README.md`](../control-plane/README.md)。那是另一次核对，不是这次环回。

---

## 1. 启动顺序

推荐：QEMU 起来、`ssh -p 2222 root@127.0.0.1` 能登录之后，在宿主机执行。脚本在仓库 `control-plane/host/start_southbound.sh`，实验室拷贝与下面的路径一致：

```bash
bash /root/ub-qemu/min-ubm/start_southbound.sh start
bash /root/ub-qemu/min-ubm/start_southbound.sh status
bash /root/ub-qemu/min-ubm/start_southbound.sh stop
```

`start` 按顺序做下面 1.1、1.3、1.5：代理听 `127.0.0.1:25000`，SSH ControlMaster 带 `-R 25001:127.0.0.1:25000`（密码最多一次），Guest 里 `min_ubm.py --proxy-host 127.0.0.1 --proxy-port 25001`。不启动 QEMU，不改 sshd，不往 monitor 写 `quit` / `exit`。`AllowTcpForwarding yes` 仍是前提，见 1.2。

下面分终端的命令和脚本等价。需要看着某个窗口时用这些。命令行里若还留着 guestfwd，不要用「先 QEMU 再脚本」，改回先开代理再开 QEMU，见上一节。

### 1.0 宿主机：启动 QEMU（推荐配置，没有 guestfwd）

```bash
cd /root/ub-qemu
./run_qemu.sh
```

等 Guest sshd：`ssh -p 2222 root@127.0.0.1`。`hostfwd=tcp::2222-:22` 留着，后面的 SSH `-R` 靠它。

### 1.1 宿主机：开代理（保持这个窗口）

```bash
python3 /root/ub-qemu/min-ubm/ub_decoder_proxy.py \
  --listen-host 127.0.0.1 \
  --listen-port 25000 \
  --monitor /root/ub-qemu/monitor.sock
```

应看到它在 `127.0.0.1:25000` 监听。最小 UBM 的南向最终落到这台代理，再写 HMP Decoder 表。代理只放宿主机。

推荐配置下 QEMU 已经在 1.0 起来。命令行里若仍有 guestfwd，把本步挪到 `./run_qemu.sh` 之前。

### 1.2 宿主机：确认 Guest sshd 允许反向转发

```bash
ssh -p 2222 root@127.0.0.1 "sshd -T | grep -E 'allowtcpforwarding|gatewayports'"
```

需要：

```
allowtcpforwarding yes
gatewayports no
```

若是 `allowtcpforwarding no`，在 Guest 里改生效配置后 `systemctl reload sshd`，再查一次。步骤见 [`control-plane/README.md`](../control-plane/README.md)。

### 1.3 宿主机：SSH 反向转发（保持这个窗口）

在宿主机执行：

```bash
ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1
```

窗口应停住，且没有 `remote port forwarding failed`。Guest 的 `127.0.0.1:25001` 经这条 SSH 转到宿主机代理 `127.0.0.1:25000`。端口用 25001，和代理的 25000、残留 guestfwd 错开。

### 1.4 Guest：确认南向能到代理（可选）

登录 Guest 后用 heredoc。不要写成 `ssh ... python3 -c '...'`，引号会被剥掉。

```bash
python3 << 'EOF'
import socket
s = socket.create_connection(("127.0.0.1", 25001), 5)
s.sendall(b'{"op":"query"}\n')
s.settimeout(10)
print(s.recv(65536).decode(errors="replace"))
s.close()
EOF
```

应收到 JSON。宿主机代理应出现 `HMP <= ub-decoder-query`。

### 1.5 Guest：启动最小 UBM（保持这个窗口）

```bash
sudo python3 /root/ub-min-ubm/min_ubm.py \
  --socket /run/ubm/socket/ubm_nuds/restconf.sock \
  --proxy-host 127.0.0.1 \
  --proxy-port 25001
```

仓库里的默认值已经是 `127.0.0.1:25001`。写出来是为了和上一步的 `-R` 对上。北向听官方 RESTCONF 套接字，南向走已经核对过的 25001 隧道。

---

## 2. 把第三步程序拷进 Guest 并编译

在宿主机上。`$REPO` 换成这份仓库的检出目录。

```bash
REPO=/path/to/ub-qemu-test-lab
ssh -p 2222 root@127.0.0.1 "mkdir -p /root/ub-stage3"
scp -P 2222 \
  "$REPO/guest/obmm_stage3_helper.c" \
  "$REPO/guest/stage3_loopback.py" \
  root@127.0.0.1:/root/ub-stage3/
```

`ubm_client.py` 继续用 Guest 里已有的 `/root/ub-min-ubm/ubm_client.py`。编排脚本也会在同目录、`/root/ub-min-ubm/`，以及仓库里的 `control-plane/guest/ubm_client.py` 这几处查找。

在 Guest 里编译：

```bash
cd /root/ub-stage3
gcc -O2 -Wall -o obmm_stage3_helper obmm_stage3_helper.c
chmod +x stage3_loopback.py obmm_stage3_helper
```

export / import / mmap 走 `/dev/obmm`。ioctl 号和结构与 `guest/obmm_import_only.c`、`guest/obmm_unimport.c` 以及同版本 `include/uapi/ub/obmm.h` 一致：`OBMM_CMD_EXPORT` 是 `_IOWR('x', 0, ...)`，`OBMM_CMD_IMPORT` 是 `_IOWR('x', 1, ...)`，`OBMM_CMD_UNEXPORT` 是 `_IOW('x', 2, ...)`，`OBMM_CMD_UNIMPORT` 是 `_IOW('x', 3, ...)`，flags 用 `ALLOW_MMAP=0x1`。`/dev/obmm_shmdev*` 是字符设备，用 `mmap`，不要 `pread`。helper 没有写死 Exp13 的 UBA、tokenid、CNA 或 HPA。

---

## 3. Guest：跑环回

另开一个 Guest shell。最小 UBM 那个窗口保持开着。

```bash
cd /root/ub-stage3
python3 stage3_loopback.py \
  --helper /root/ub-stage3/obmm_stage3_helper \
  --ubm-client /root/ub-min-ubm/ubm_client.py \
  --socket /run/ubm/socket/ubm_nuds/restconf.sock
```

程序会：

1. 从 sysfs 读这次拓扑的 `scna`（`/sys/devices/ub_bus_controller0/00001/primary_cna`）和 dest CNA（`/sys/devices/ub_bus_controller0/00001/00002/primary_cna`）。这两个路径缺失时，才会在 `ub_bus_controller*` 下各做一次 glob。读不到就退出，不会改用写死的 `0x1` / `0xc`。
2. `export` 2MiB，打印这次的 `uba` / `tokenid` / `size` / `mem_id`。
3. 在 export 侧写入标记 `STAGE3-LB` 和一段确定的填充。
4. 调用现有 `ubm_client.py add`，带上这些活参数，并打印完整请求 JSON。解析响应里的十进制 `hpa` / `handle`。
5. import 的 `addr` 只用这个 `hpa`，再加上活的 tokenid / scna / dcna / size。然后 mmap，做第一次读，再比对整段。长度用这次 export 打印的 size。
6. 比对成功后、unimport 之前做写回：在 import 映射的偏移 `0x1000` 写入 `STAGE3-WB`，`msync`，再从 export 的 `obmm_shmdev` 读同一偏移。细节、期望的 QEMU 日志和 cache 说明见「写回」。
7. 写回成功后 unimport、按返回的 handle delete、再 unexport。失败时（含写回失败），已经做出来的 import 会 unimport，export 和 decoder 表项留着，便于在宿主机看 `ub-decoder-query` 和 `ub-decoder: hit ... write`。

成功后若要暂时留着设备节点：

```bash
python3 stage3_loopback.py \
  --helper /root/ub-stage3/obmm_stage3_helper \
  --ubm-client /root/ub-min-ubm/ubm_client.py \
  --keep
```

只有 sysfs 路径和上面两个文件不一致时，才把你刚读到的数传进去：

```bash
python3 stage3_loopback.py \
  --helper /root/ub-stage3/obmm_stage3_helper \
  --ubm-client /root/ub-min-ubm/ubm_client.py \
  --scna <sysfs 里读到的 scna> \
  --dcna <sysfs 里读到的 dcna>
```

不要因为以前某次打印过某对 CNA，就把它们写成命令行默认值。

---

## 写回

全量比对成功之后、unimport 之前，`stage3_loopback.py` 做一次反向检查。正向路径已经确认：export 填好之后，import 映射经 QEMU Decoder / UMMU 环回能读到同一份内容。反向路径是：对 import 映射的 store，应走同一条翻译，出现在 export 侧的 `obmm_shmdev` 页上。

这仍是非正式实验，不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。不改 `qemu/`，不改最小 UBM，不改南向脚本。不新造 UBFM 模块名或 ioctl。

脚本使用的固定位置和标记：

- 偏移 `0x1000`。落在这次 import 的长度里面。默认 export 是 2MiB，实际长度用 helper 打印的 size，不另假设一份大小。这个偏移过了开头的 `STAGE3-LB`。该处的填充字节是 `0xA5 ^ (offset & 0xff)`，不是标记本身。
- 标记 `STAGE3-WB`（9 字节）。和填充标记 `STAGE3-LB` 不同。按现有 fill 规则生成的 2MiB 里也没有这 9 个字节。

helper 没有新的 ioctl。`poke <import_mem_id> <size> 0x1000 STAGE3-WB` 按 fill/compare 的方式打开 `/dev/obmm_shmdev<import_mem_id>`，`mmap` 这次的 size，在该偏移写入标记并 `msync(..., MS_SYNC)`。`readback <export_mem_id> <size> 0x1000 9` 同样 `mmap` export 的 shmdev，读同一偏移，打出 `hex=`。编排脚本比较这两边。UBA、tokenid、scna、dcna、hpa 仍只用本次 export、sysfs 和控制面返回值。不把 Exp13 的 tokenid 66、uba、scna/dcna 或 HPA `0x40000000000` 写成新的默认值。`0x1000` 和 `STAGE3-WB` 只是这次写回实验自己的位置和标记。

成功时 Guest 上应出现：

```
writeback offset 0x1000 len 9 match
==== SUCCESS ====
import after add + full compare match + writeback match
```

QEMU 日志：

- 这次 store 应有 `ub-decoder: hit ... write`。实验里的 Decoder 在表命中后把写字节交给 `ummu_loopback_translate()`，再 `address_space_rw(..., is_write)`，日志带 `write`。本步不改这段数据面。
- 走表仍应是 `success get tecte_tag(0x0) by dst_eid(0x2)`。这个 dest EID 来自已经合入的 UEID 同步，本步不改那条路径，也不把 `0x2` 写进测试程序。

### cache / 可见性

非正式加载是：

```bash
modprobe obmm mempool_size=16M skip_cache_maintain=1
```

`skip_cache_maintain=1` 会跳过内核 cache 维护。QEMU 的设备写通常进同一块 RAM，多数时候 export 侧马上能看见新标记。若 QEMU 已经打出 `ub-decoder: hit ... write`，export 侧读回的仍是旧填充，先当成可见性 / cache 问题，不要立刻当成 Decoder 缺陷，也不要为此改 QEMU。

写回失败时脚本打印 `writeback mismatch`（并说明上面这条 cache 判断），然后按现有失败路径清理：unimport 已经做成的 import；decoder 表项和 export 留着，便于在宿主机看 `ub-decoder-query` 和 write 日志。正向比对失败时也是这条清理。写回成功则 unimport、按 handle delete、再 unexport。

---

## 4. 成功后可选核对（宿主机）

代理按次连接 monitor。查询前不要长时间占着 monitor。

```bash
socat - UNIX-CONNECT:/root/ub-qemu/monitor.sock
```

```
ub-decoder-query
```

应能看到与这次 add 一致的表项。断开用 Ctrl-C。没有 `socat` 时可以用 `nc -U /root/ub-qemu/monitor.sock`。

默认清理会在写回成功后立刻 delete。要在表还在的时候查询，用上一节的 `--keep`，看完再在 Guest 里：

```bash
python3 /root/ub-min-ubm/ubm_client.py delete --handle <返回的 handle>
```

---

## 5. 2026-12-05 核对过的一次

Asia/Shanghai，用户实验室的 Guest。按此前非正式实验加载了 `modprobe obmm mempool_size=16M skip_cache_maintain=1` 之后，`stage3_loopback.py` 成功。下面这些数是这次运行读到或返回的，程序没有把它们写成默认值。

- 活 scna=`0x1`，来自 `/sys/devices/ub_bus_controller0/00001/primary_cna`。活 dcna=`0xc`，来自 `/sys/devices/ub_bus_controller0/00001/00002/primary_cna`。都是 sysfs 读出来的。
- export：`mem_id=1`，`uba=0xffffffe00000`，`tokenid=66`，`size=0x200000`。填充标记 `STAGE3-LB`。
- `ubm_client.py add` HTTP 200，`hpa=4398046511104`（`0x40000000000`），`handle=1`。和先前 Exp13 用过的数相同，是因为这台 Guest 的拓扑没变，最小 UBM 的 first-fit 仍从已记载的 MAR CC 窗口起点分配。import 用的是这次返回的 hpa。
- import 该 hpa 之后：`first8=STAGE3-L`，`len 2097152 2097152 match`。
- 清理全部成功：unimport、delete handle 1、unexport。
- QEMU 在 import 窗口里打了很多 `ub-decoder: hit` 的 8 字节读。其中一条的字段是 `pa=0x400001fa0d8 hpa=0x40000000000 uba=0xffffffffa0d8 dcna=0xc tokenid=66 gpa=0x415fa0d8 read`。已知告警 `cannot find tecte_tag by dst_eid 0x0` 仍出现；走表仍然取到 tcte(66) 并 hit。这条告警不挡结果。没有为它加 QEMU 拓扑模型。
- 宿主机代理：16:41:56 开始监听。16:42:10 的 client timed out 是 QEMU 留下的 guestfwd 连接，忽略，不是数据通路。当次 `run_qemu.sh` 里还留着 guestfwd，所以代理先于 QEMU。16:50:48 的 HMP `ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0` 加上了 handle=1。16:50:59 的 HMP `ub-decoder-del 1` 成功。删表日志原文里仍能看到 ANSI/回显粘连 `deleted handle=1-decoder-del 1`；删除本身成功。代理在解析 handle 之前会去掉控制序列，本步不改代理。当天稍后 guestfwd 已从 `run_qemu.sh` 去掉，并用 `start_southbound.sh` 在 QEMU 起来之后拉起南向，见 [`control-plane/README.md`](../control-plane/README.md)。那次只核对启动顺序，不是这次环回，也不是正式 T02/P3 或阶段 4 的 Exp13 验收。

这次脚本还没有写回，所以上面没有 `writeback ... match`，也没有 `ub-decoder: hit ... write`。走表日志是 UEID 同步合入之前的 `cannot find tecte_tag by dst_eid 0x0`。当前单 Guest 环回的期望走表日志是 `success get tecte_tag(0x0) by dst_eid(0x2)`，写回时期望另有 `ub-decoder: hit ... write`，见「成功时长什么样」和「写回」。

这次只说明第三步正向环回在这台 Guest 上跑通。不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。写回还没有在这台 Guest 上核对过。

---

## 路径速查

| 角色 | 路径 / 地址 |
| --- | --- |
| 仓库里的 helper / 编排 | `guest/obmm_stage3_helper.c`、`guest/stage3_loopback.py` |
| Guest 上的第三步目录 | `/root/ub-stage3/` |
| 宿主机一条命令拉起南向 | `/root/ub-qemu/min-ubm/start_southbound.sh start`（仓库：`control-plane/host/start_southbound.sh`）。`status` / `stop` 同一条脚本 |
| 宿主机代理 | `/root/ub-qemu/min-ubm/ub_decoder_proxy.py`，听 `127.0.0.1:25000` |
| SSH 反向转发 | 宿主机：`ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1`（脚本用 ControlMaster 做同一条 `-R`） |
| Guest 最小 UBM | `/root/ub-min-ubm/min_ubm.py --proxy-host 127.0.0.1 --proxy-port 25001` |
| Guest 客户端 | `/root/ub-min-ubm/ubm_client.py` |
| 官方 UBM 套接字 | `/run/ubm/socket/ubm_nuds/restconf.sock` |
| monitor | `unix:/root/ub-qemu/monitor.sock` |
| 进 Guest 的 SSH | 宿主机 `127.0.0.1:2222` |

本步不加新南向，不接真实 UBFM，不改 QEMU Decoder 数据面。写回是 Guest 侧的 `poke` / `readback`，不改 QEMU。
