# `run_qemu.sh` 里的 guestfwd：不是这条实验室的数据通道

2026-12-05（Asia/Shanghai）在这台 QEMU 8.2 上核对最小 UBM 时，南向走通的是 SSH 反向转发，不是 guestfwd。操作顺序在 [`control-plane/README.md`](../control-plane/README.md)：宿主机代理听 `127.0.0.1:25000`，宿主机执行

```bash
ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1
```

Guest 里的最小 UBM 连 `127.0.0.1:25001`。本文只记录 guestfwd 这条线实际是什么行为，避免把 TCP 握手当成请求已经到达代理。

Decoder 数据面不用改。monitor 仍是：

```
-monitor unix:/root/ub-qemu/monitor.sock,server,nowait
```

---

## 若命令行里还留着 guestfwd

这台实验室的 `run_qemu.sh` 用的是：

```
guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000
```

`10.0.2.100` 是 guestfwd 在 Guest 侧的地址。`10.0.2.2` 是 slirp 网关，绑上去会失败，QEMU 报 `Conflicting/invalid host:port`。不要再按 2026-12-04 草稿先试 `10.0.2.2`。

这台 QEMU 8.2 在**创建 netdev 的时候**就会去连 `127.0.0.1:25000`。所以只要命令行里还留着上面这条 guestfwd，宿主机代理必须先于 QEMU 启动。代理没起来时，QEMU 失败，报错是 `Connection refused` / `Could not open guest forwarding device`。

代理先起来、QEMU 再起来之后，代理上通常还会出现一次大约 10 秒的读超时，请求缓冲里没有一行 JSON。日志类似 `client error from ('127.0.0.1', <port>): timed out`。那是 QEMU 自己连上来的那条连接（代理读等待是 `HMP_TIMEOUT + 2` 秒），不是最小 UBM 发出的加表或删表。2026-12-05 跑第三步环回时，代理 16:41:56 开始监听，16:42:10 的这次超时就是这条残留连接，忽略即可。当次加表在 16:50:48，见 [`stage3-commands.md`](stage3-commands.md)。

Guest 里对 `10.0.2.100:25000` 做 TCP 握手，可以连上。2026-12-05 的探针也是连上之后超时，没有把请求体交到代理。握手成功不能当作数据通道已经可用。加表、查询、删表走 SSH `-R`。

---

## 行怎么写（只在决定把 guestfwd 留在启动参数里时）

不要整份重写 `run_qemu.sh`。续行反斜杠必须紧挨换行；用 `cat -A /root/ub-qemu/run_qemu.sh` 检查，行尾应是 `\$`，不能是 `\ $`。改完要重启 QEMU 才生效，而且重启前代理已经在听 `127.0.0.1:25000`。

端口 `25000` 与宿主机代理的监听端口一致。Guest 侧最小 UBM 的默认端口是 `25001`，那是 SSH `-R` 的落点，不要为了迁就 guestfwd 把最小 UBM 改回连 `10.0.2.100`。

已有 `-netdev user,id=...` 时，追加到**同一条**参数上，例如：

```
  -netdev user,id=n0,hostfwd=tcp::2222-:22,guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000 \
```

`id=n0` 只是示例，必须与脚本里现有的 netdev id 一致。`hostfwd=tcp::2222-:22` 是进 Guest SSH 用的，SSH `-R` 靠它；不要为了 guestfwd 把这条 hostfwd 删掉。

若脚本用的是 `-nic user,...`：

```
  -nic user,model=virtio-net-pci,guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000 \
```

其它已有字段保留。

若脚本用的是旧式 `-net user`，追加到已有的那条上：

```
  -net user,guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000 \
```

不要再加一条新的 user 网络。guestfwd 跟原来的 `-netdev` / `-nic` / `-net user` 走，不要写成一个没有接到网卡上的独立选项。

---

## 和 SSH `-R` 的关系

留着 guestfwd 只影响 QEMU 启动时要先有代理，以及启动后代理上那次空读超时。最小 UBM 的南向默认值是 `127.0.0.1:25001`，对应的是 SSH 反向转发。Guest sshd 的生效配置要是 `AllowTcpForwarding yes`，`GatewayPorts` 保持 `no`，步骤在 [`control-plane/README.md`](../control-plane/README.md)。
