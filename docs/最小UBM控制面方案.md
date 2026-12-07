# 最小 UBM 控制面（实验室替身）

本文说明实验室里「最小 UBM + 宿主机窄通道代理」的设计，以及它和官方路径的对应关系。代码在 `control-plane/host/`、`control-plane/guest/`，操作步骤见 [`control-plane/README.md`](../control-plane/README.md)。`run_qemu.sh` 里如果还留着 guestfwd，行为见 [`run_qemu-guestfwd.md`](run_qemu-guestfwd.md)。

**这是实验室替身方案，是非正式记录，不是正式 P3，也不替代 T02。** 它不假装自己是产品 UBM，也不假装已经实现了官方 UBFM 管控驱动。维护者确认了「UBM 经 UBFM 管控驱动写硬件」，但公开材料里没有给出模块名、ioctl 或其它内核接口名，本文不会编造这些名字。

Decoder 数据面已经在前一段验证并合入：空表 miss 与 SIGBUS，配表后 hit，经现有 UMMU 读到 export 页。本段只做控制面，不把 import / mmap 列入验收，不改 QEMU C 源码，不重新生成 Decoder 补丁。把这条控制面和数据面串成同 Guest 环回（含比对之后的写回），是另一份非正式记录，见 [`stage3-commands.md`](stage3-commands.md)。那一份不把 import / mmap / 写回算进本段验收，也不是阶段 4 的 Exp13 验收。写回不改 QEMU；`skip_cache_maintain=1` 的可见性说明也在那一份里。

---

## 1. 官方三层和实验室替身

这两条链要分开看。上面是官方路径，下面是本仓库里实际跑的替身。替身复用了北向的套接字和 JSON，南向换成了实验室能写到 QEMU 表的窄通道。

### 1.1 官方路径

维护者（李日欣 / 郭亚伦，2026-12-04）确认的官方路径是：

```
UBS Engine
  AddDecoderEntry()          ← 这个函数在 UBS Engine 里，不属于 UBM
        │  北向 RESTCONF/YANG
        │  节点 huawei-vbussw-service:ub-memory-decoder
        ▼
UBM（用户态管理进程）
  分配本端 HPA，响应里返回 hpa / handle
        │  南向：调用 UBFM 管控驱动，经内核入口写硬件
        │        （不是绕过 OS，也不是 obmm ioctl）
        ▼
UBFM 管控驱动
        │
        ▼
硬件 Decoder 表
```

公开代码里能看到的是第一跳：`UbseLcneDecoderEntry::AddDecoderEntry()` 组 JSON，经 UNIX 套接字上的 HTTP POST 发给本机 UBM。UBM 源码不在公开仓库中。南向「走 UBFM 管控驱动」已由维护者确认，但具体模块和接口尚未公开。

### 1.2 实验室替身

实验室里没有真实 UB Memory 硬件，已验证的 Decoder 表在宿主机上的 QEMU 进程里。本段用下面的替身对齐同一条链，先不装完整 ubse，也不实现 UBFM 驱动：

```
小客户端  control-plane/guest/ubm_client.py
        │  同一套北向 JSON，官方 UNIX 套接字
        ▼
最小 UBM  control-plane/guest/min_ubm.py     （aarch64 Guest）
        │  Guest 127.0.0.1:25001
        ▼
SSH 反向转发（在 x86_64 宿主机上发起）
  ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1
        │  宿主机 127.0.0.1:25000
        ▼
窄通道代理  control-plane/host/ub_decoder_proxy.py
        │  只允许 ub-decoder-add / ub-decoder-del / ub-decoder-query
        ▼
QEMU HMP  /root/ub-qemu/monitor.sock
        │
        ▼
已验证的 QEMU Decoder 表
```

| 官方一层 | 实验室替身 | 跑在哪 |
| --- | --- | --- |
| UBS Engine `AddDecoderEntry()` | 小客户端 `control-plane/guest/ubm_client.py`，发同样形态的 JSON | aarch64 Guest |
| UBM 北向 RESTCONF/YANG `huawei-vbussw-service:ub-memory-decoder` | 最小 UBM `control-plane/guest/min_ubm.py`，听官方套接字 | aarch64 Guest |
| UBFM 管控驱动经内核写硬件 Decoder 表 | 宿主机 `ssh -R` 把 Guest `127.0.0.1:25001` 转到 `127.0.0.1:25000` 上的代理，代理只转发 add/del/query，再转成已有的 `ub-decoder-*` HMP | 代理和 ssh 客户端在 x86_64 宿主机 |

guestfwd 不在这张表里。2026-12-04 的草稿曾把它当作南向；2026-12-05 核对时它不能当数据通道，见第 6 节。

本段明确不做：完整 ubse、真实 UBFM 驱动、预上线 2GB、只返回假 HPA 却不写 QEMU 表、invalidate、拓扑查询、import / mmap 验收、假的 Decoder 别名、QUERY opcode 1、TCG USI。也不编造尚未公开的 UBFM 模块名或 ioctl。

之后若要切真正的 UBS Engine，北向套接字和 JSON 不用改；要换的是「谁来发请求」。南向这条宿主机代理在真正的 UBFM 接口公开并实现之前会一直在，切 ubse 时不必拆掉。

---

## 2. 为什么需要宿主机代理

小客户端到最小 UBM 这条路，只完成「按官方 JSON 配表并拿回 hpa/handle」。代理不是给小客户端用的，是给 UBM 写 QEMU 表用的。

原因有三：

1. **monitor 套接字在宿主机上。** QEMU 跑在宿主机，HMP 监听 `/root/ub-qemu/monitor.sock`。Guest 里的进程看不见这个 UNIX 套接字，不能直接 `ub-decoder-add`。
2. **不能把完整 HMP 放进 Guest。** 完整 monitor 里有 `quit` / `exit` 等会关掉虚拟机的命令。代理只接受 add / del / query，在本进程内格式化成三条已有命令，拒绝 `quit`、`exit` 以及任何原始 HMP 字段。
3. **还没有可调用的公开 UBFM 配表接口。** 官方南向是 UBM 调 UBFM 管控驱动，但模块名和 ioctl（或其它入口）尚未公布。本段用 SSH `-R` 加上窄通道代理作为「UBFM + 硬件」的替身，把表写进已经验证过的 QEMU Decoder 表。将来如果内核补了配表接口，只需替换最小 UBM 的南向后端，北向可以保持不变。

---

## 3. 北向路径和 JSON

套接字、路径和字段名对齐公开 UBS Engine，不以实验室习惯自行命名。源文件均相对于公开仓 `ubs-engine`。2026-12-05 核对时用的就是这一节的形态：字段在根键下，没有 `input` 包装；成功时输出键是 `huawei-vbussw-service:output`；`hpa` 和 `handle` 是十进制字符串。

### 3.1 套接字与 HTTP

- 套接字：`/run/ubm/socket/ubm_nuds/restconf.sock`（`src/include/ubse_common_def.h` 中的 `UBM_UDS_ADDRESS`）。官方还提到用户组 `ubm_nuds`；实验室若没有该组，最小 UBM 把套接字权限放宽为 `0666`，便于对照客户端连接。创建 `/run/ubm/...` 通常需要 root。
- 传输：UNIX 套接字上的 HTTP/1.1，方法为 `POST`，`Content-Type: application/json`，`Accept: application/json`。官方客户端见 `src/framework/http/ubse_http_module.cpp` 的 `UbseHttpPostJsonRequest()` / `UdsSend()`。
- 官方客户端会关闭路径转义（`set_path_encode(false)`），因为路径里含有冒号。最小 UBM 按原始路径匹配，不把冒号当成分隔符。

### 3.2 加表

- 路径：`/restconf/operations/huawei-vbussw-service:ub-memory-decoder`
- 根键：`huawei-vbussw-service:ub-memory-decoder`
- 源：`src/adapter_plugins/mti/lcne/ubse_lcne_decoder_entry.cpp` 中 `BuildAddReqStr()` / `ParseAddRespBody()`

官方请求把字段**直接放在根键下**，没有 `input` 包装。最小 UBM 按这个形态解析；若请求多包了一层 `input`，也兼容。

请求字段（`BuildAddReqStr()`）：

| 字段 | 官方 JSON 类型 | 说明 |
| --- | --- | --- |
| `slot-id` | 数字 | 来自 UBS Engine 当前节点 `nodeId`。实验室客户端默认 `1`，最小 UBM 收下，不参与 HPA 分配。 |
| `ubpu-id` | 数字 | 可缺省为 0 |
| `iou-id` | 数字 | 可缺省为 0 |
| `mar-id` | 数字 | 端口组逻辑 ID；实验室默认 0 |
| `decoder-id` | 数字 | Cacheable 访问用 0，NC 用 1（`ubse_mti_mami_def.h` 注释） |
| `destination-cna` | **字符串**，`"0x" + hex` | `UIntToHex(dstCNA)`，例如 `"0xc"` |
| `import-type` | 数字 | 0 普通借入/共享，1/2 为预引入。本段不做预引入。 |
| `lb` | 数字 | 可缺省为 0 |
| `token-id` | 数字 | 权限 id，来自请求，不写死 |
| `flag` | 数字 | 官方有若干比特含义（含共享 2MiB 对齐 `0x40`）。本段分配策略固定按 2MiB 对齐，不根据 flag 改粒度。 |
| `uba` | **字符串**，十进制 | `std::to_string(uba)`，例如 `0xffffffe00000` 写成 `"281474974613504"` |
| `size` | 数字 | 字节数 |
| `handle` | 数字 | 普通借入/共享填 0；从预引入段再借入时带原 handle。本段不做预引入，请求里的 handle 只记录，**响应里的 handle 以 QEMU 返回值为准**。 |

请求里**没有本端 HPA**。成功响应（单元测试 `test_ubse_lcne_decoder_entry.cpp` 亦按此构造）：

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

注意：

- 输出对象的键是 `huawei-vbussw-service:output`，不是普通的 `output`。
- `result` 必须为 `"success"`，否则官方客户端视为失败。
- `hpa` 和 `handle` 必须是**十进制字符串**。官方用 `GetStrFromJsonPtr` 取字符串，再用 `ConvertStrToUint64()`（`std::stoull` 默认十进制）转换。若写成 `"0x40000000000"`，官方解析会出错或得到错误值。
- 上面示例里的 `"4398046511104"` 就是窗口起点 `0x40000000000` 的十进制形式。2026-12-05 这次加表实际返回的就是这一对值（见第 7 节）。

失败时本段仍返回 HTTP 200，但 `result` 为 `"failed"`，并带实验室补充字段 `reason`（官方客户端只看 `result`，多出来的字段会被忽略）。

高安信任环字段 `mb-type` / `signed-data` / `trust-ring-id` 仅在 `trustRingData.isHighSafety` 时由官方客户端附带。最小 UBM 若见到这些字段会忽略，不作为本段功能。

### 3.3 删表

- 路径：`/restconf/operations/huawei-vbussw-service:ub-memory-decoder-delete`
- 根键：`huawei-vbussw-service:ub-memory-decoder-delete`
- 源：同一文件中的 `BuildBaseReqStr()` / `ParseDeleteRespBody()`

请求字段：`slot-id`、`ubpu-id`、`iou-id`、`mar-id`、`decoder-id`、`handle`（均为数字；`handle` 即加表响应里返回的那个）。

成功响应：

```json
{
  "huawei-vbussw-service:ub-memory-decoder-delete": {
    "huawei-vbussw-service:output": {
      "result": "success"
    }
  }
}
```

### 3.4 查询已分配 handle（最小实现）

官方路径是清楚的，因此本段做了最小实现：

- 路径：`/restconf/operations/huawei-vbussw-service:ub-memory-handle`
- 根键：`huawei-vbussw-service:ub-memory-handle`
- 源：`src/adapter_plugins/mti/lcne/ubse_lcne_decoder_handle.cpp` 的 `BuildReqStr()` / `ParseRespBody()`

请求字段：`slot-id`、`ubpu-id`、`iou-id`、`mar-id`、`decoder-id`、`type`。`type` 为 4 表示查询全部类型（`UB_MEMORY_HANDLE_ALL_TYPE`）。

成功响应里，`output.ub-memory-handles` 在没有表项时是空对象 `{}`；有表项时为：

```json
{
  "ub-memory-handle": [
    {
      "handle": "1",
      "hpa": "4398046511104",
      "size": "2097152",
      "entry-start-index": 0,
      "entry-end-index": 0,
      "block-start-index": 0,
      "block-end-index": 0,
      "type": 0
    }
  ]
}
```

`handle` / `hpa` / `size` 是字符串，四个 index 和 `type` 是数字。这与 `test_ubse_lcne_decoder_handle.cpp` 中的样例一致。

**偏差：** 实验室 QEMU 表是扁平列表，没有公开的硬件 entry/block 几何。最小实现把四个 index 填 0，作为占位，不能当成真实硬件索引。查询只反映最小 UBM 内存里的分配记录；宿主机侧请用 `ub-decoder-query` 核对 QEMU 表。

### 3.5 本段不做的官方节点

`/restconf/operations/huawei-vbussw-service:ub-memory-decoder-invalid` 在公开代码里存在，本段若收到会返回 `result=failed` 并说明未实现。拓扑查询、完整 UBFM、HTTPS 高安端口（官方默认 8799）都不做。

---

## 4. 南向窄通道协议

代理只监听 `127.0.0.1:25000`（可用参数改端口，但不要绑到非回环地址）。Guest 里的最小 UBM 默认连接 `127.0.0.1:25001`。这个 25001 是 SSH 反向转发在 Guest 上的监听口，由宿主机上的 ssh 客户端转到代理的 25000。2026-12-04 草稿写的 `10.0.2.2:25000` 是 guestfwd 设想，不是现在的默认值，原因见第 6 节。

线协议是一行一个 JSON 对象（UTF-8，以换行结束）。由最小 UBM 与代理约定，**不是**官方 RESTCONF，也不是原始 HMP。

加表请求：

```json
{"op":"add","hpa":"0x40000000000","size":"0x200000","uba":"0xffffffe00000","dcna":"0xc","tokenid":66,"mar_id":0,"decoder_id":0}
```

删表：`{"op":"del","handle":1}`

查询：`{"op":"query"}`

成功时 `{"ok":true,"handle":1,"text":"ub-decoder: added handle=1 ..."}`。失败时 `{"ok":false,"error":"...","text":"..."}`。地址类字段允许十进制、`0x` 十六进制或数字类型；代理在本进程内格式化成：

```
ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0
ub-decoder-del 1
ub-decoder-query
```

这三条与已合入的 HMP 一致：`ub-decoder-add hpa_base size uba dcna tokenid [mar_id] [decoder_id]`。成功加表时 QEMU 打印 `ub-decoder: added handle=%d ...`，代理用其中的 `handle=` 作为权威 handle 返回给最小 UBM。

QEMU 8.2 的 monitor 文本里会夹 CSI 等控制序列，删表成功句后面还会粘着命令回显（核对时见过 `deleted handle=1-decoder-del 1` 这种粘连）。那一次没有剥离也解析出了成功，但 CSI 若插在 `handle=` 和数字之间，提取就会失败。代理现在先去掉 ANSI/控制序列，再用同一份文本做 `handle=` 解析，并把它放进 JSON 的 `text`。回显粘连本身可能还留在 `text` 里，数字提取不再被 ESC 打断。

安全约束：

- 拒绝 `op` 不是 add/del/query 的请求，包括 `quit` / `exit`。
- 拒绝请求里出现 `cmd` / `command` / `hmp` / `raw` / `monitor` 字段，避免 Guest 试图塞原始 HMP。
- 数字字段拒绝空白、换行和逗号，从整数再格式化命令，避免命令注入。
- 代理按请求连接 `/root/ub-qemu/monitor.sock`，用完即断开，便于之后在宿主机上用 `socat` 做 `ub-decoder-query`。QEMU 的 HMP UNIX 套接字同一时刻通常只接受一个客户端：跑代理发命令时不要同时挂着 `socat`；查询时可用代理的 `query`，或等代理空闲后再 `socat`。

---

## 5. HPA 分配

最小 UBM 从已核实的 cacheable MAR0 CC 窗口 `[0x40000000000, 0x48000000000)` 做 first-fit 分配，按 2MiB（`0x200000`）对齐，与现有 import 粒度一致。`size` 未按 2MiB 对齐，或窗口剩余空间不够，就失败并返回 `result=failed`，不会向代理发加表请求。

UBA、目的 CNA、tokenid 全部来自请求，不在最小 UBM 里写死 Exp13 的值。Exp13 那组数（UBA `0xffffffe00000`、tokenid `66`、目的 CNA `0xc`、size 2MiB、窗口起点 `0x40000000000`）只出现在小客户端的**默认参数**里，并在文档和命令行帮助中标明是测试值，可被参数覆盖。

加表顺序：先分配 HPA，再请代理执行 `ub-decoder-add`；代理失败则该 HPA 不入账。删表：先请代理 `ub-decoder-del`，成功后再释放本地记录。若代理删表失败，本地记录保留，以免两边不一致。

**QEMU 一重启，内存里的 Decoder 表会丢。最小 UBM 也必须一起重启，两边都当成空表。** 本段没有持久化。

官方 `flag` 里「借用按 128MiB 对齐、共享按 2MiB 对齐」的区分，本段未实现，一律按 2MiB。这是已知简化，写入此处以免以后误当成硬件行为。

---

## 6. 南向怎么接

已核对的数据通道是 SSH 反向转发。guestfwd 从 `run_qemu.sh` 去掉之后（当前实验室是 `-netdev user,id=n0,hostfwd=tcp::2222-:22`），先启动 QEMU，等 `ssh -p 2222` 能登录，再在宿主机执行 `control-plane/host/start_southbound.sh start`。脚本依次拉起下面的代理、SSH `-R` 和最小 UBM。SSH 用 ControlMaster，密码最多一次。`hostfwd=tcp::2222-:22` 留着，`-R` 靠它。脚本不启动 QEMU，也不改 sshd。细节、sshd 改法和手动逐步命令在 [`control-plane/README.md`](../control-plane/README.md)。

逻辑上仍是这三步：

1. 宿主机启动代理，只听 `127.0.0.1:25000`。
2. Guest 的 sshd 生效配置（`sshd -T`）为 `AllowTcpForwarding yes`，然后 `systemctl reload sshd`。`GatewayPorts` 保持 `no`。2026-12-05 这台 Guest 上生效值原来是 `allowtcpforwarding no`，不改的话 `-R` 会被拒绝。把转发打开只为了这条实验隧道，不是加固建议，也不表示别的机器应该这么配。
3. 在宿主机上执行 `ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1`。`-p 2222` 使用现有 user-net 的 hostfwd；`-N` 只维持隧道；`-R` 让 Guest 听 `25001`，连接由宿主机转到代理的 `127.0.0.1:25000`。脚本用 ControlMaster 做同一条 `-R`。

最小 UBM 因此默认 `--proxy-host 127.0.0.1 --proxy-port 25001`。草稿里的默认值 `10.0.2.2:25000` 已经改掉，避免按 README 操作的人再去连 slirp 网关。

monitor 那一行保持：

```
-monitor unix:/root/ub-qemu/monitor.sock,server,nowait
```

### guestfwd 留在命令行里时

本段数据不走 guestfwd。若 `run_qemu.sh` 里仍然写着它，地址是：

```
guestfwd=tcp:10.0.2.100:25000-tcp:127.0.0.1:25000
```

`10.0.2.100` 才是这条 guestfwd 的 Guest 侧地址。`10.0.2.2` 是 slirp 网关，QEMU 报 `Conflicting/invalid host:port`。

这台 QEMU 8.2 创建 netdev 时就会连接 `127.0.0.1:25000`。命令行里留着 guestfwd 时，代理必须先于 QEMU 启动，否则 QEMU 报 `Connection refused` / `Could not open guest forwarding device`。QEMU 起来之后，代理通常还会记一次大约 10 秒的客户端超时，缓冲里没有 JSON；那是 QEMU 自己的连接，不是最小 UBM 的请求。

对 `10.0.2.100:25000` 的 TCP 握手可以成功。核对时的探针是连上之后超时，请求体没有到达代理。握手不能当作南向已经可用。完整说明见 [`run_qemu-guestfwd.md`](run_qemu-guestfwd.md)。

---

## 7. 启动顺序、验收，以及 2026-12-05 的结果

推荐顺序（`run_qemu.sh` 已去掉 guestfwd，只留 `hostfwd=tcp::2222-:22`）：

1. 在宿主机启动 QEMU。不必预先启动代理。
2. 等 `ssh -p 2222 root@127.0.0.1` 能登录。Guest sshd 生效值须为 `AllowTcpForwarding yes`，`GatewayPorts` 仍为 `no`。脚本不会自动改 sshd。
3. 在宿主机执行 `start_southbound.sh start`（仓库路径 `control-plane/host/start_southbound.sh`，实验室拷贝在 `/root/ub-qemu/min-ubm/`）。它拉起代理、SSH `-R` 和 Guest 最小 UBM。`status` / `stop` 同一条脚本。
4. 在 Guest 里跑小客户端做 add，再 query，再 delete，再 query。
5. 在宿主机上用 `socat`（或 `nc -U`）连接 `/root/ub-qemu/monitor.sock`，执行 `ub-decoder-query` 核对表项。也可以看代理日志 `/root/ub-qemu/min-ubm/run/proxy.log` 里的 `HMP <=` 行。

命令行里若还留着 guestfwd，代理必须先于 QEMU，见第 6 节和 [`run_qemu-guestfwd.md`](run_qemu-guestfwd.md)。

与脚本等价的分终端做法：

1. 在 **x86_64 openEuler 宿主机**上启动代理（不要放到 aarch64 Guest 里）。推荐配置下这一步在 QEMU 和 `ssh -p 2222` 之后。
2. 在 **Guest** 里把 sshd 的生效值改成 `AllowTcpForwarding yes`（`GatewayPorts` 仍为 `no`），`systemctl reload sshd`。
3. 在宿主机上建 SSH `-R`，并保持该终端。
4. 在 Guest 里以 root（或能创建 `/run/ubm/...` 的权限）启动最小 UBM，南向 `127.0.0.1:25001`。
5. 在 Guest 里跑小客户端做 add，再 query，再 delete，再 query。
6. 在宿主机上用 `socat`（或 `nc -U`）连接 `/root/ub-qemu/monitor.sock`，执行 `ub-decoder-query` 核对表项。也可以看代理日志里的 `HMP <=` 行。

`socat` / `nc` 和代理都只在宿主机上运行。**不要在 monitor 里输入 `quit` 或 `exit`，那会关掉虚拟机。** 断开 `socat` 用 `Ctrl-C`。

本段验收：

- 小客户端 POST 加表后，响应里 `result` 为 `success`，并能看到十进制字符串形式的 `hpa` 和 `handle`。
- 宿主机 `ub-decoder-query` 能看到对应表项（HPA、UBA、目的 CNA、tokenid、size 与请求一致）。
- 再 POST 删表，`ub-decoder-query` 中该表项消失；最小 UBM 再查询为空。

import / mmap、写回、完整 ubse、预上线 2GB，都不列入本段验收。同 Guest 环回里的 import / mmap 和写回记在 [`stage3-commands.md`](stage3-commands.md)，不计入上面三条。

### 2026-12-05（Asia/Shanghai）已经看到的一次

测试值：UBA `0xffffffe00000`，tokenid `66`，目的 CNA `0xc`，size 2MiB。南向是上一节的 SSH `-R`。这次不是正式 P3，也不替代 T02。

- 加表返回 HTTP 200，`result` 为 `success`，`hpa` 为 `"4398046511104"`（`0x40000000000`），`handle` 为 `"1"`。
- 查询返回了该 handle、该 hpa 和这次的 size。
- 删表返回 success。
- 删完再查询是空的。
- 宿主机代理日志里有 HMP `ub-decoder-add` 和 `ub-decoder-del 1`。
- QEMU 打出 `ub-decoder: add warning: dest CNA 0xc is not visible in this QEMU yet`（`qemu_log`，不是 HMP 应答）。对这个测试 CNA 这是预期告警，没有挡住写入，不要当成失败。补丁说明里本来就写了：添加时若 dest CNA 在本 QEMU 里还看不到，只打警告，表项仍写入。

### 2026-12-05（Asia/Shanghai）去掉 guestfwd 之后，用脚本拉起南向

这次只核对启动顺序，发生在上面加表、查询、删表那次之后。用户实验室的 `run_qemu.sh` 已经没有 guestfwd。不是正式 P3，不替代 T02，也不是阶段 4 的 Exp13 验收。

- 按当前 `run_qemu.sh` 启动 QEMU，没有预先启动代理。Guest sshd 在 `127.0.0.1:2222` 可达。
- `start_southbound.sh start`：代理起来，示例 pid `586003`，监听 `127.0.0.1:25000`，日志 `/root/ub-qemu/min-ubm/run/proxy.log`。SSH 密码只输入一次。输出里有 `started SSH master with -R (Guest :25001 -> 127.0.0.1:25000)`。
- `status`：代理在跑；SSH master 在；Guest 套接字 `/run/ubm/socket/ubm_nuds/restconf.sock` 在。
- Guest `/tmp/min_ubm.log`：正在听这个 UNIX 套接字，南向 `127.0.0.1:25001`。日志时间 `09:35:57` 是 Guest 时钟的 UTC，对应 Asia/Shanghai 17:35。
- Guest 上 `ls` 看到 `srw-rw-rw-` 的 `restconf.sock`。`ps` 为 `root 1384 python3 /root/ub-min-ubm/min_ubm.py --socket ... --proxy-host 127.0.0.1 --proxy-port 25001`。

不依赖 QEMU 的自检（分配器、HMP 白名单、官方 JSON 往返、南向默认值、HMP 文本去 ANSI）可以在任意有 Python 3 的机器上跑：

```
python3 control-plane/tests/test_control_plane.py
```

---

## 8. 已知偏差和未公开信息

- 南向用 SSH `-R` 加窄通道代理代替 UBFM 管控驱动 + 硬件，这是实验室替身，不是官方实现。guestfwd 曾经被写成南向，核对后不能当数据通道。
- 未公布的 UBFM 模块名、ioctl 或 cmdq 命令，本文和代码都不声称已经知道。
- handle 查询里的 entry/block 索引是占位 0。
- 不实现预引入（请求 handle ≠ 0 时仍新分配，并以 QEMU 返回的 handle 为准）。
- 不按 `flag` 在 128MiB / 2MiB 之间切换对齐。
- 信任环字段、invalidate、拓扑查询、HTTPS 高安端口：本段不做。
- 官方 `uba` 是十进制字符串；小客户端默认接受 `0x...` 输入，发出请求前会转成官方的十进制字符串。最小 UBM 解析时两种都接受，以免手工调试困难，但发出去的响应严格用十进制字符串。
- HMP 文本先剥 ANSI/控制序列再解析、再写入 JSON。命令回显粘连可能仍留在 `text` 字段里。
- 测试 CNA `0xc` 的 QEMU 日志 `ub-decoder: add warning: dest CNA 0xc is not visible in this QEMU yet` 不表示写入失败。
