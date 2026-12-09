# Route C 第三步：Guest 环回测试命令（可复制）

非正式实验室步骤。把已经核对过的控制面（最小 UBM + 宿主机代理 + SSH 反向转发）和数据面（QEMU Decoder 表）串起来：

**export 2MiB → 用本次 export / sysfs 的活参数加表 → 用返回的 hpa 做 import → mmap 读写比对。**

不是第四步 Exp13 验收，不是正式 T02/P3。不要改 QEMU，不要开 PR。QEMU 若打印 `dest CNA is not visible in this QEMU yet`，本步已知且不挡；不要为此加 QEMU 拓扑模型。

时区：Asia/Shanghai。

---

## 成功长什么样

Guest 测试程序最后应出现类似：

```
==== SUCCESS ====
import after add + full compare match
...
len 2097152 2097152 match
```

同时宿主机代理日志里应有对应的 `HMP <= ub-decoder-add ...`。宿主机可用 `ub-decoder-query` 看到表项（断开 socat 用 Ctrl-C，**不要**输入 `quit` / `exit`）。

失败常见信号：

- add 前：`min UBM socket missing` → 没起 `min_ubm.py`，或南向 `25001` 不通
- import 时 `Bus error` / 宿主机 `ub-decoder: miss` → 表没加上，或 import 的 `addr` 不是返回的 hpa
- `len ... MISMATCH` → 命中了但内容不一致
- `No ubc has cna of 0` / `not a known scna` → `scna` 没从 sysfs 读到，被当成 0

请把测试程序的完整 stdout、以及宿主机代理里与本次 add 相关的几行，贴回来。

---

## 0. 前置条件（本步不重复装环境）

- QEMU aarch64 Guest 已按现有 `run_qemu.sh` 跑着（`ubc` + `ub-endp`、`ummu=on`、monitor 套接字已开）。
- 宿主机 `hostfwd`：`127.0.0.1:2222` → Guest 22。`scp` 用 `-P`，`ssh` 用 `-p`。
- Guest 里 **obmm 已经加载**（非正式 1:1 第三步允许；本步不 `modprobe` 教学、也不因此责备）。`/dev/obmm` 存在；mempool 足够（此前常用 `mempool_size=16M`）。
- 最小 UBM 文件已在 Guest：`/root/ub-min-ubm/min_ubm.py`、`ubm_client.py`。
- 宿主机代理：`/root/ub-qemu/min-ubm/host/ub_decoder_proxy.py`（或你实际放置的路径）。
- Guest sshd 生效配置：`AllowTcpForwarding yes`（`sshd -T` 确认）；`GatewayPorts` 保持 `no`。

若 `run_qemu.sh` **仍保留**
`guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000`：
**必须先开代理，再开 QEMU**，否则 QEMU 报 `Connection refused` / `Could not open guest forwarding device`。
guestfwd **不是**数据通路（握手成功也会在 recv 超时）；南向走 SSH `-R`。

---

## 1. 启动顺序（严格按这个）

### 1.1 宿主机：开代理（保持窗口）

```bash
python3 /root/ub-qemu/min-ubm/host/ub_decoder_proxy.py \
  --listen-host 127.0.0.1 \
  --listen-port 25000 \
  --monitor /root/ub-qemu/monitor.sock
```

应看到监听 `127.0.0.1:25000`。**为什么：** 最小 UBM 的南向最终要落到这台代理，再写 HMP Decoder 表。代理只放宿主机。

若还没开 QEMU 且脚本里仍有 guestfwd：现在再开 QEMU。

```bash
cd /root/ub-qemu
./run_qemu.sh
```

### 1.2 宿主机：确认 Guest sshd 允许反向转发

```bash
ssh -p 2222 root@127.0.0.1 "sshd -T | grep -iE 'allowtcpforwarding|gatewayports'"
```

需要 `allowtcpforwarding yes`。若是 `no`，在 Guest 里改生效配置后 `systemctl reload sshd`，再查一次（实验室改法见笔记 08，此处不重复展开）。

### 1.3 宿主机：SSH 反向转发（保持窗口）

**在宿主机执行，不要在 Guest 里执行：**

```bash
ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1
```

窗口应停住，且没有 `remote port forwarding failed`。**为什么：** Guest 的 `127.0.0.1:25001` 经这条 SSH 转到宿主机代理 `127.0.0.1:25000`。端口用 25001，故意和代理的 25000、残留 guestfwd 错开。

### 1.4 Guest：确认南向真通（可选但推荐）

登录 Guest 后用 heredoc（**不要** `ssh ... python3 -c '...'`，引号会被剥掉）：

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

应收到 JSON；宿主机代理应出现 `HMP <= ub-decoder-query`。

### 1.5 Guest：启动最小 UBM（保持窗口）

```bash
sudo python3 /root/ub-min-ubm/min_ubm.py \
  --proxy-host 127.0.0.1 \
  --proxy-port 25001
```

合入后的仓库默认已是 `127.0.0.1:25001`；旧脚本请显式带参数。**为什么：** 北向听官方 RESTCONF 套接字，南向走已验证的 25001 隧道。

---

## 2. 把第三步程序拷进 Guest

在**宿主机**上（把本地路径换成你放材料的目录；下面假设材料在宿主机 `/root/ub-stage3/`）：

```bash
ssh -p 2222 root@127.0.0.1 "mkdir -p /root/ub-stage3"
scp -P 2222 \
  /root/ub-stage3/guest/obmm_stage3_helper.c \
  /root/ub-stage3/guest/stage3_loopback.py \
  root@127.0.0.1:/root/ub-stage3/
```

若材料还在你本机/其它目录，先弄到宿主机再 scp。`ubm_client.py` 继续用 Guest 里已有的 `/root/ub-min-ubm/ubm_client.py`，测试程序会自动找到它。

### 2.1 Guest：编译 helper

```bash
cd /root/ub-stage3
gcc -O2 -Wall -o obmm_stage3_helper obmm_stage3_helper.c
chmod +x stage3_loopback.py obmm_stage3_helper
```

**为什么：** export/import/mmap 走已验证的 `/dev/obmm` ioctl；结构与 `ub-qemu-test-lab/guest/obmm_import_only.c` 及官方 `ub/obmm.h` 一致。helper **没有**写死 Exp13 的 UBA/tokenid/CNA/HPA。

---

## 3. Guest：跑环回测试

另开一个 Guest shell（最小 UBM 窗口保持开着）：

```bash
cd /root/ub-stage3
python3 stage3_loopback.py \
  --helper /root/ub-stage3/obmm_stage3_helper \
  --ubm-client /root/ub-min-ubm/ubm_client.py \
  --socket /run/ubm/socket/ubm_nuds/restconf.sock
```

程序会：

1. 从 sysfs 读本次拓扑的 `scna`（控制器 `00001/primary_cna`）和 dest CNA（端点 `00002/primary_cna`）——**不是**写死的 `0x1` / `0xc`。
2. `export` 2MiB，打印活的 `uba` / `tokenid` / `size` / `mem_id`。
3. 在 export 侧写入标记 `STAGE3-LB` 和确定性填充。
4. 调用现有 `ubm_client.py add`，打印完整请求 JSON；解析返回的 **十进制** `hpa` / `handle`。
5. 用该 `hpa` 做 import（再加活的 tokenid/scna/dcna/size），mmap 第一次读，再整段 2MiB 比对。

可选：成功后暂不清理，便于手工看设备节点：

```bash
python3 stage3_loopback.py --keep
```

手工指定 CNA（仅当 sysfs 路径与默认不一致时）：

```bash
python3 stage3_loopback.py --scna 0x1 --dcna 0xc
```

（仍是你读出来的活值；不要因为「以前是这两个数」就默认填上。）

---

## 4. 成功后可选核对（宿主机）

代理按次连接 monitor。查询前不要长时间占着 monitor。

```bash
socat - UNIX-CONNECT:/root/ub-qemu/monitor.sock
```

```
ub-decoder-query
```

应能看到与本次 add 一致的表项。断开用 **Ctrl-C**。

---

## 5. 请贴回来的输出

1. `stage3_loopback.py` 的完整终端输出（含 live export params、add 请求、parsed hpa/handle、compare 行）。
2. 宿主机代理里本次 `HMP <= ub-decoder-add` 附近几行。
3. 若失败：Guest `dmesg | tail -n 80`，以及是否出现 `ub-decoder: miss` / `hit`。

---

## 路径速查

| 角色 | 路径 / 地址 |
| --- | --- |
| 宿主机代理 | `/root/ub-qemu/min-ubm/host/ub_decoder_proxy.py`，听 `127.0.0.1:25000` |
| SSH 反向转发 | 宿主机：`ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1` |
| Guest 最小 UBM | `/root/ub-min-ubm/min_ubm.py --proxy-host 127.0.0.1 --proxy-port 25001` |
| Guest 客户端 | `/root/ub-min-ubm/ubm_client.py` |
| 第三步程序 | `/root/ub-stage3/stage3_loopback.py` + `obmm_stage3_helper` |
| monitor | `unix:/root/ub-qemu/monitor.sock` |
| SSH 进 Guest | 宿主机 `127.0.0.1:2222` |

本步不加新南向，不接真 UBFM，不改 QEMU Decoder 数据面。
