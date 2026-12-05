# 最小 UBM 控制面（实验室替身）

在 Guest 里跑一个最小 UBM，听官方 RESTCONF 套接字，按公开 UBS Engine 的 JSON 做加表、删表和 handle 查询。本端 HPA 由最小 UBM 分配，再经宿主机上的窄通道代理写入已经验证过的 QEMU Decoder 表，响应里返回十进制字符串形式的 `hpa` 和 `handle`。

这是实验室替身，不是正式 P3，也不替代 T02。官方三层和这里的替身怎么对应，见 [`docs/最小UBM控制面方案.md`](../docs/最小UBM控制面方案.md)。`run_qemu.sh` 里如果还留着 `guestfwd`，那条线不能当数据通道，说明见 [`docs/run_qemu-guestfwd.md`](../docs/run_qemu-guestfwd.md)。

依赖：Python 3（仅标准库）。代理和 `socat` / `nc` 跑在 **x86_64 openEuler 宿主机**；最小 UBM 和小客户端跑在 **aarch64 Guest**。

---

## 相对 2026-12-04 草稿，默认值和命令改了什么

草稿把南向写成 guestfwd：Guest 连 `10.0.2.2:25000`，QEMU 转到宿主机代理。2026-12-05（Asia/Shanghai）在这台 QEMU 8.2 上核对之后，数据通道改成 SSH 反向转发。按下面这张表读命令，不要再按草稿里的 `10.0.2.2:25000` 去配。

| 什么 | 草稿 | 现在 | 为什么 |
| --- | --- | --- | --- |
| 宿主机代理 | `127.0.0.1:25000`，只接受 add/del/query | 没改 | 代理仍只绑回环，仍拒绝 quit/exit 和原始 HMP |
| 最小 UBM `--proxy-host` | `10.0.2.2` | `127.0.0.1` | 反向转发落在 Guest 自己的回环上。`10.0.2.2` 是 slirp 网关，不是这条隧道的地址 |
| 最小 UBM `--proxy-port` | `25000` | `25001` | 宿主机命令是 `-R 25001:127.0.0.1:25000`：Guest 上听 25001，转到宿主机代理的 25000。两个端口故意错开，和已经跑通的命令一致 |
| 南向怎么通 | 在 `run_qemu.sh` 里加 `guestfwd=tcp:10.0.2.2:25000-...` | 宿主机执行 `ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1` | guestfwd 在这台 QEMU 上握手成功也不表示请求体能到代理。SSH `-R` 是核对过的数据通道 |
| Guest sshd | 草稿没写 | 生效配置必须是 `AllowTcpForwarding yes`，然后 `systemctl reload sshd`；`GatewayPorts` 保持 `no` | 这台 Guest 的 `sshd -T` 原来是 `allowtcpforwarding no`，`-R` 会被拒绝。这是这条实验隧道的前提，不是加固建议 |
| `guestfwd` 地址（仅当命令行里还留着） | 先试 `10.0.2.2`，不行再改 `10.0.2.100` | 若留着，用 `10.0.2.100` | `10.0.2.2` 会报 `Conflicting/invalid host:port`。留着也不是数据通道，见 guestfwd 文档 |

北向 JSON 没改：路径、根键、十进制字符串形式的 `hpa` / `handle` 都按公开 UBS Engine，2026-12-05 也是按这个形态核对的。

---

## 文件

```
control-plane/host/ub_decoder_proxy.py    宿主机代理（127.0.0.1:25000 → HMP）
control-plane/guest/min_ubm.py            最小 UBM（官方 UNIX 套接字；南向默认 127.0.0.1:25001）
control-plane/guest/ubm_client.py         对照用小客户端（官方 JSON；Exp13 值只作默认参数）
control-plane/tests/test_control_plane.py 不依赖 QEMU 的自检
docs/最小UBM控制面方案.md                  官方三层 vs 实验室替身
docs/run_qemu-guestfwd.md                  guestfwd 为什么不能当数据通道
```

把 `ub_decoder_proxy.py` 拷到宿主机（例如 `/root/ub-qemu/min-ubm/`），把 `min_ubm.py` 和 `ubm_client.py` 拷到 Guest（例如 `/root/ub-min-ubm/`）。

---

## 不依赖 QEMU 的自检

在仓库根目录：

```bash
python3 control-plane/tests/test_control_plane.py
```

---

## 实验室运行顺序

QEMU 按现有脚本已经在跑，宿主机能经 `hostfwd` 的 2222 端口 SSH 进 Guest。本段南向不靠 `guestfwd`。若 `run_qemu.sh` 里还留着那条 `guestfwd`，QEMU 起不来的条件和那次空读超时写在 [`docs/run_qemu-guestfwd.md`](../docs/run_qemu-guestfwd.md)，代理必须先于 QEMU 启动。

### 1. 宿主机：启动代理

不要把代理放到 Guest 里。监听地址保持回环，不要改到外部网卡。

```bash
python3 /root/ub-qemu/min-ubm/ub_decoder_proxy.py \
  --listen-host 127.0.0.1 \
  --listen-port 25000 \
  --monitor /root/ub-qemu/monitor.sock
```

应看到它在 `127.0.0.1:25000` 监听。保持这个终端开着。代理只接受 add / del / query，拒绝 quit、exit 和原始 HMP 字段。

### 2. Guest：允许反向转发

这条隧道要 Guest 的 sshd 接受 `-R`。在 Guest 里看的是生效值，用 `sshd -T`，不要只在配置文件里搜一行就算数：

```bash
sshd -T | grep -E 'allowtcpforwarding|gatewayports'
```

2026-12-05 这台实验室 Guest 上，生效值是 `allowtcpforwarding no`。保持这个值的话，下一步的 `ssh -R` 会被拒绝。在 sshd 实际采用的配置里写成 `AllowTcpForwarding yes`（常见位置是 `/etc/ssh/sshd_config`；若 `sshd_config.d` 里另有覆盖，改生效的那一份），然后重新加载，再看一次：

```bash
systemctl reload sshd
sshd -T | grep -E 'allowtcpforwarding|gatewayports'
```

期望是：

```
allowtcpforwarding yes
gatewayports no
```

`GatewayPorts` 保持 `no`。这样 `-R` 不加绑定地址时，监听落在 Guest 回环上，不把 25001 开到其它网卡。把 `AllowTcpForwarding` 改成 `yes` 只是为了让这条实验隧道能建起来，不是加固建议，也不表示别的机器应该打开 TCP 转发。

### 3. 宿主机：建 SSH 反向转发

另开一个宿主机终端。`-p 2222` 走现有 user-net 的 `hostfwd`（Guest 的 22）。`-N` 不执行远程 shell，只维持转发。`-R 25001:127.0.0.1:25000` 的含义是：Guest 上听 25001，有连接时由宿主机这侧去连 `127.0.0.1:25000`（上一步的代理）。`root@127.0.0.1` 是从宿主机连到本机 2222，再进 Guest。

```bash
ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1
```

保持这个终端。断开转发就结束这条 ssh。

### 4. Guest：启动最小 UBM

创建 `/run/ubm/...` 通常需要 root。下面两个参数就是现在的默认值，写出来是为了和上一步的 `-R` 对上：

```bash
sudo python3 /root/ub-min-ubm/min_ubm.py \
  --socket /run/ubm/socket/ubm_nuds/restconf.sock \
  --proxy-host 127.0.0.1 \
  --proxy-port 25001
```

### 5. Guest：用小客户端加表

另开一个 Guest 终端。下面的 UBA、CNA、token-id、size 是 **Exp13 已验证过的测试默认值**，不是写死在 UBM 里的模型参数，可以改。

```bash
python3 /root/ub-min-ubm/ubm_client.py add --print-request
```

等价于显式写出测试值：

```bash
python3 /root/ub-min-ubm/ubm_client.py add \
  --uba 0xffffffe00000 \
  --destination-cna 0xc \
  --token-id 66 \
  --size 0x200000 \
  --mar-id 0 \
  --decoder-id 0 \
  --handle 0
```

成功时应看到 HTTP 200，以及类似：

```json
{
  "huawei-vbussw-service:ub-memory-decoder": {
    "huawei-vbussw-service:output": {
      "result": "success",
      "hpa": "4398046511104",
      "handle": "1"
    }
  }
}
```

`hpa` / `handle` 是十进制字符串。`4398046511104` 即 `0x40000000000`。记下 `handle`，删表时要用。

查询已分配项：

```bash
python3 /root/ub-min-ubm/ubm_client.py query
```

### 6. 宿主机：用 monitor 核对表项

代理按次连接、用完即断开。查询前不要长时间占着 monitor。**不要输入 `quit` 或 `exit`，那会关掉虚拟机。** 断开用 `Ctrl-C`。

```bash
socat - UNIX-CONNECT:/root/ub-qemu/monitor.sock
```

在 `(qemu)` 提示符下：

```
ub-decoder-query
```

应能看到刚加上的表项（HPA、UBA、dcna、tokenid、size 与请求一致）。没有 `socat` 时可用：

```bash
nc -U /root/ub-qemu/monitor.sock
```

代理自己的日志里也会留下 `HMP <= ub-decoder-add ...`。加表时 QEMU 进程可能打出 `ub-decoder: add warning: dest CNA 0xc is not visible in this QEMU yet`。对这次测试用的 CNA `0xc` 这是预期告警，没有挡住写入，不要当成失败。

### 7. Guest：删表，再在宿主机核对

```bash
python3 /root/ub-min-ubm/ubm_client.py delete --handle 1
```

把 `1` 换成加表响应里的 handle。然后再到宿主机 `ub-decoder-query`，该表项应消失。代理日志里应有 `HMP <= ub-decoder-del 1`。删完再 query，最小 UBM 这边应是空的。

QEMU 的 HMP 文本里会夹 CSI，成功句后面也可能粘着命令回显。代理在解析 `handle=` 和把文本放进 JSON 之前会去掉这些控制序列。

---

## 2026-12-05 核对过的一次

Asia/Shanghai，测试值 UBA `0xffffffe00000`、tokenid `66`、目的 CNA `0xc`、size 2MiB，南向就是上面的 SSH `-R`：

- 加表 HTTP 200，`result` 为 `success`，`hpa` 为 `4398046511104`（`0x40000000000`），`handle` 为 `1`
- 查询返回了这个 handle、这份 hpa 和这次的 size
- 删表返回 success
- 删完再查询是空的
- 宿主机代理日志里有 HMP `ub-decoder-add` 和 `ub-decoder-del 1`
- QEMU 打出 `ub-decoder: add warning: dest CNA 0xc is not visible in this QEMU yet`。对这个测试 CNA 这是预期告警，写入仍然完成

---

## 验收

- POST 加表返回 `result=success` 以及字符串形式的 `hpa` / `handle`。
- 宿主机 `ub-decoder-query` 看得到对应表项。
- 删表后该表项消失；再查询为空。

本段不验收 import / mmap，不装完整 ubse，不预上线 2GB，也不接受「只返回假 HPA、却不写 QEMU 表」。

同 Guest 环回（export、活参数加表、只 import 返回的 hpa、全量比对）写在 [`docs/stage3-commands.md`](../docs/stage3-commands.md)。那是非正式的第三步实验，不改变上面三条验收，也不是阶段 4 的 Exp13 验收。

QEMU 重启后，内存里的 Decoder 表会丢，最小 UBM 也要一起重启，两边都当成空表。SSH 转发那条终端如果断了，要重新执行第 3 步。

---

## 端口和地址

| 名称 | 值 |
| --- | --- |
| 代理监听 | 宿主机 `127.0.0.1:25000` |
| SSH `-R` 在 Guest 上的落点 | `127.0.0.1:25001` |
| 最小 UBM 南向 | `127.0.0.1:25001`（默认） |
| guestfwd（仅当 `run_qemu.sh` 里还留着） | `10.0.2.100:25000` → 宿主机 `127.0.0.1:25000` |
| 官方 UBM 套接字 | `/run/ubm/socket/ubm_nuds/restconf.sock` |
| QEMU monitor | `/root/ub-qemu/monitor.sock` |
| 进 Guest 的 SSH | 宿主机 `127.0.0.1:2222` |
