# Route C 第三步：同 Guest 环回

非正式实验室步骤。把已经合入的控制面（最小 UBM + 宿主机代理 + SSH 反向转发）和数据面（QEMU Decoder 表）串成同一次 Guest 运行：

**export 2MiB → 用这次 export 和 sysfs 的活参数加表 → 只 import 返回的 hpa → mmap，再做全量比对。**

程序在 [`guest/obmm_stage3_helper.c`](../guest/obmm_stage3_helper.c) 和 [`guest/stage3_loopback.py`](../guest/stage3_loopback.py)。控制面怎么启动，细节以 [`control-plane/README.md`](../control-plane/README.md) 为准。`run_qemu.sh` 里如果还留着 guestfwd，见 [`run_qemu-guestfwd.md`](run_qemu-guestfwd.md)。

**这是非正式记录，不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。** 本步不改 QEMU，不改 Decoder 数据面，不改最小 UBM 的实现。公开材料里没有 UBFM 模块名或 ioctl，这里也不编造。加表时若出现控制面文档里已记录的 `ub-decoder: add warning: dest CNA ... is not visible in this QEMU yet`，以及走表时的 `cannot find tecte_tag by dst_eid 0x0`，都是已知告警，不挡本步。不要为此加 QEMU 拓扑模型。

时区：Asia/Shanghai。

---

## 成功时长什么样

Guest 上 `stage3_loopback.py` 最后应出现：

```
==== SUCCESS ====
import after add + full compare match
```

helper 的比对行是：

```
len 2097152 2097152 match
```

import 后第一次读的前 8 字节应是填充标记 `STAGE3-LB` 的前 8 个字符 `STAGE3-L`。宿主机代理日志里应有对应的 `HMP <= ub-decoder-add ...`。脚本默认在比对成功后立刻 delete；要在表还在的时候 `ub-decoder-query`，运行时加 `--keep`。断开 `socat` 用 Ctrl-C，不要输入 `quit` / `exit`。

UBA、tokenid、scna、dcna、hpa、handle 每次以程序打印的活值为准。2026-12-05 那次碰巧和先前 Exp13 用过的数相同，原因写在文末的核对记录里，不是这套程序的默认值。

失败时常见的是：

- add 之前：`min UBM socket missing`。最小 UBM 没起来，或南向 `25001` 不通。
- import 时 `Bus error`，或宿主机 `ub-decoder: miss`。表没加上，或 import 的 `addr` 不是返回的 hpa。
- `len ... MISMATCH`。访问命中了，内容不一致。
- `No ubc has cna of 0`，或 `not a known scna`。`scna` 没有从 sysfs 读到，被当成了 0。

---

## 0. 前置（本步不重装环境）

- QEMU aarch64 Guest 按现有 `/root/ub-qemu/run_qemu.sh` 运行（`ubc` + `ub-endp`、`ummu=on`、monitor 套接字已开）。
- 宿主机 `hostfwd`：`127.0.0.1:2222` → Guest 22。`scp` 用 `-P`，`ssh` 用 `-p`。
- Guest 上 `/dev/obmm` 要在。若不在，按此前非正式实验的同一行加载：

```bash
modprobe obmm mempool_size=16M skip_cache_maintain=1
```

mempool 用 `16M` 就够这次 2MiB。加载后再确认 `/dev/obmm` 存在。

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
5. import 的 `addr` 只用这个 `hpa`，再加上活的 tokenid / scna / dcna / size。然后 mmap，做第一次读，再比对整段 2MiB。
6. 成功后 unimport、按返回的 handle delete、再 unexport。失败时，已经做出来的 import 会 unimport，export 和 decoder 表项留着，便于在宿主机 `ub-decoder-query`。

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

## 4. 成功后可选核对（宿主机）

代理按次连接 monitor。查询前不要长时间占着 monitor。

```bash
socat - UNIX-CONNECT:/root/ub-qemu/monitor.sock
```

```
ub-decoder-query
```

应能看到与这次 add 一致的表项。断开用 Ctrl-C。没有 `socat` 时可以用 `nc -U /root/ub-qemu/monitor.sock`。

默认清理会在比对成功后立刻 delete。要在表还在的时候查询，用上一节的 `--keep`，看完再在 Guest 里：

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

这次只说明第三步环回在这台 Guest 上跑通。不是正式 T02/P3，也不是阶段 4 的 Exp13 验收。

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

本步不加新南向，不接真实 UBFM，不改 QEMU Decoder 数据面。
