#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宿主机窄通道代理：只把 add/del/query 转成已有的 HMP Decoder 命令。

监听 127.0.0.1（默认端口 25000），不把完整 QEMU monitor 暴露给 Guest。
已验证的接法是宿主机发起 SSH 反向转发，把 Guest 的 127.0.0.1:25001
转到这里的 127.0.0.1:25000。guestfwd 不是这条实验室里可靠的数据通道。
Guest 里的最小 UBM 不能直接打开 /root/ub-qemu/monitor.sock，也不能下发
quit/exit 或其它 monitor 命令。

从 HMP 读回的文本会先去掉 ANSI/控制序列，再解析 handle=，再放进 JSON。
QEMU 8.2 的 monitor 文本里夹过 CSI，删表成功句后面还会粘着命令回显
（例如 deleted handle=1-decoder-del 1）。剥离是为了让 handle= 提取稳定。

线协议（一行一个 JSON 对象，UTF-8）：

  请求:
    {"op":"add","hpa":"0x40000000000","size":"0x200000","uba":"0xffffffe00000",
     "dcna":"0xc","tokenid":66,"mar_id":0,"decoder_id":0}
    {"op":"del","handle":1}
    {"op":"query"}

  成功响应:
    {"ok":true,"handle":1,"text":"ub-decoder: added handle=1 ..."}
    {"ok":true,"text":"..."}

  失败响应:
    {"ok":false,"error":"...","text":"..."}

地址类字段可以是十进制、0x 十六进制，或数字类型。代理在本进程内把它们
格式化成 HMP 命令，Guest 不能注入额外 token 或换行。
"""

from __future__ import print_function

import argparse
import json
import re
import socket
import sys
import threading
import time

DEFAULT_LISTEN_HOST = "127.0.0.1"
DEFAULT_LISTEN_PORT = 25000
DEFAULT_MONITOR = "/root/ub-qemu/monitor.sock"
MAX_LINE = 65536
HMP_TIMEOUT = 8.0
PROMPT = "(qemu) "
ALLOWED_OPS = ("add", "del", "query")
# tokenid 超过 20 bit 时，已验证的 QEMU 表会拒绝写入。
TOKENID_MAX = 0xFFFFF

HANDLE_RE = re.compile(r"handle=(\d+)")

# QEMU HMP 即使走 UNIX 套接字也会夹终端控制序列。CSI 若插在 handle= 和数字
# 之间，下面的正则就抽不出 handle。先剥掉再解析，也避免把 ESC 写进 JSON。
_ANSI_RE = re.compile(
    r"\x1b\[[0-9;:<=>?]*[ -/]*[@-~]"          # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"    # OSC
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)?"         # DCS / PM / APC
    r"|\x1b[@-Z\\-_]"                         # 双字节 ESC Fe
)


def strip_hmp_controls(text):
    """去掉 ANSI/控制序列，保留换行和制表符。供解析和 JSON 共用同一份文本。"""
    if not text:
        return "" if text is None else text
    cleaned = _ANSI_RE.sub("", text)
    cleaned = re.sub(r"\x1b\[[0-9;:<=>?]*", "", cleaned)
    cleaned = cleaned.replace("\x1b", "")
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for ch in cleaned:
        o = ord(ch)
        if ch in ("\n", "\t"):
            out.append(ch)
            continue
        if o < 32 or o == 0x7F or 0x80 <= o <= 0x9F:
            continue
        out.append(ch)
    return "".join(out)


def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    sys.stderr.write("[%s] %s\n" % (ts, msg))
    sys.stderr.flush()


def parse_uint(value, name, allow_none=False):
    """把 JSON 里的数字或字符串解析成非负整数。拒绝空白、符号、多余字符。"""
    if value is None:
        if allow_none:
            return None
        raise ValueError("%s is required" % name)
    if isinstance(value, bool):
        raise ValueError("%s must not be a boolean" % name)
    if isinstance(value, float):
        if value != int(value) or value < 0:
            raise ValueError("%s must be a non-negative integer" % name)
        return int(value)
    if isinstance(value, int):
        if value < 0:
            raise ValueError("%s must be non-negative" % name)
        return value
    if not isinstance(value, str):
        raise ValueError("%s has unsupported type" % name)
    text = value.strip()
    if not text or any(ch in text for ch in " \t\r\n,;|"):
        raise ValueError("%s is not a clean integer" % name)
    try:
        if text.lower().startswith("0x"):
            out = int(text, 16)
        else:
            out = int(text, 10)
    except ValueError:
        raise ValueError("%s is not an integer: %r" % (name, value))
    if out < 0:
        raise ValueError("%s must be non-negative" % name)
    return out


def fmt_hex(value):
    return "0x%x" % value


def build_hmp(req):
    """只构造三条允许的 HMP 命令。任何其它 op 都拒绝。"""
    op = req.get("op")
    if not isinstance(op, str):
        raise ValueError("op is required")
    op = op.strip().lower()
    if op not in ALLOWED_OPS:
        raise ValueError("op %r is not allowed" % op)

    if op == "query":
        return "query", "ub-decoder-query", None

    if op == "del":
        handle = parse_uint(req.get("handle"), "handle")
        return "del", "ub-decoder-del %u" % handle, handle

    hpa = parse_uint(req.get("hpa"), "hpa")
    size = parse_uint(req.get("size"), "size")
    uba = parse_uint(req.get("uba"), "uba")
    dcna = parse_uint(req.get("dcna"), "dcna")
    tokenid = parse_uint(req.get("tokenid"), "tokenid")
    mar_id = parse_uint(req.get("mar_id"), "mar_id", allow_none=True)
    decoder_id = parse_uint(req.get("decoder_id"), "decoder_id", allow_none=True)
    if size == 0:
        raise ValueError("size must be greater than 0")
    if tokenid > TOKENID_MAX:
        raise ValueError("tokenid %u exceeds 20-bit maximum" % tokenid)
    if mar_id is None:
        mar_id = 0
    if decoder_id is None:
        decoder_id = 0
    cmd = "ub-decoder-add %s %s %s %s %u %d %d" % (
        fmt_hex(hpa), fmt_hex(size), fmt_hex(uba), fmt_hex(dcna),
        tokenid, mar_id, decoder_id,
    )
    return "add", cmd, None


def _looks_like_hmp_error(text):
    lowered = text.lower()
    if "unknown command" in lowered:
        return True
    # QEMU hmp_handle_error 通常以 "Error:" 开头
    for line in text.splitlines():
        s = line.strip()
        if s.lower().startswith("error"):
            return True
    return False


def hmp_exchange(monitor_path, command, timeout=HMP_TIMEOUT):
    """连接 HMP 套接字，丢弃欢迎信息，发送一条命令，读到下一个提示符。"""
    if any(ch in command for ch in "\r\n"):
        raise ValueError("refusing command that contains a newline")
    # 二次保险：命令必须是三条白名单之一
    if not (
        command == "ub-decoder-query"
        or command.startswith("ub-decoder-add ")
        or command.startswith("ub-decoder-del ")
    ):
        raise ValueError("refusing non-allowlisted HMP command")
    forbidden = ("quit", "exit", "q\n", "stop", "system_reset", "system_powerdown")
    cl = command.strip().lower()
    if cl in ("quit", "exit", "q") or cl.split()[0] in forbidden:
        raise ValueError("refusing monitor control command")

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(monitor_path)
        text = _read_until_prompt(sock)
        sock.sendall((command + "\n").encode("utf-8"))
        text = _read_until_prompt(sock)
    finally:
        try:
            sock.close()
        except Exception:
            pass
    # 去掉结尾的 (qemu) 提示符，再剥 ANSI。解析和 JSON 都用剥过的文本。
    if text.endswith(PROMPT):
        text = text[: -len(PROMPT)]
    return strip_hmp_controls(text).strip()


def _read_until_prompt(sock):
    buf = b""
    prompt = PROMPT.encode("ascii")
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if buf.endswith(prompt) or prompt in buf:
            # 提示符一般在末尾；若后面还有数据，继续读到以提示符结尾
            if buf.endswith(prompt):
                break
        if len(buf) > 1024 * 1024:
            raise IOError("HMP response too large")
    if not buf:
        raise IOError("HMP socket closed before prompt")
    return buf.decode("utf-8", "replace")


def dispatch(req, monitor_path):
    op, cmd, del_handle = build_hmp(req)
    log("HMP <= %s" % cmd)
    text = hmp_exchange(monitor_path, cmd)
    log("HMP => %s" % text.replace("\n", " | "))
    if _looks_like_hmp_error(text) or not text:
        return {"ok": False, "error": "HMP command failed", "text": text}
    if op == "add":
        match = HANDLE_RE.search(text)
        if not match:
            return {"ok": False, "error": "no handle= in HMP add response", "text": text}
        return {"ok": True, "handle": int(match.group(1)), "text": text}
    if op == "del":
        if "deleted handle=" not in text:
            # 有的失败路径只打 Error:，上面已拦截；这里再确认成功句
            return {"ok": False, "error": "unexpected HMP del response", "text": text}
        return {"ok": True, "handle": del_handle, "text": text}
    return {"ok": True, "text": text}


def handle_client(conn, addr, monitor_path):
    # guestfwd 还留在 QEMU 命令行里时，QEMU 创建 netdev 会自己连上 25000
    # 并且不发 JSON。读超时大约 10 秒（HMP_TIMEOUT+2），日志是 client error /
    # timed out，那不是最小 UBM 的请求。南向数据走 SSH -R，不走这条连接。
    conn.settimeout(HMP_TIMEOUT + 2)
    try:
        buf = b""
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
            if b"\n" in buf or len(buf) > MAX_LINE:
                break
        if not buf:
            return
        if len(buf) > MAX_LINE or b"\n" not in buf and len(buf) >= MAX_LINE:
            resp = {"ok": False, "error": "request too large"}
        else:
            line = buf.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
            if not line:
                return
            try:
                req = json.loads(line)
                if not isinstance(req, dict):
                    raise ValueError("request must be a JSON object")
                # 拒绝任何试图直接下发 HMP 的字段
                for banned in ("cmd", "command", "hmp", "raw", "monitor"):
                    if banned in req:
                        raise ValueError("field %r is not accepted" % banned)
                resp = dispatch(req, monitor_path)
            except (ValueError, OSError, socket.error) as exc:
                resp = {"ok": False, "error": str(exc)}
        data = (json.dumps(resp, ensure_ascii=True) + "\n").encode("utf-8")
        conn.sendall(data)
    except Exception as exc:
        log("client error from %s: %s" % (addr, exc))
    finally:
        try:
            conn.close()
        except Exception:
            pass


def serve(listen_host, listen_port, monitor_path):
    if listen_host not in ("127.0.0.1", "localhost"):
        # 实验室约定：只绑本机回环，避免把窄通道挂到外部网卡
        raise SystemExit("refusing to listen on %s (must be 127.0.0.1)" % listen_host)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((listen_host, listen_port))
    sock.listen(8)
    log("proxy listening on %s:%d , monitor=%s" % (listen_host, listen_port, monitor_path))
    log("allowed ops: add / del / query  (raw HMP, quit, exit are rejected)")
    try:
        while True:
            conn, addr = sock.accept()
            t = threading.Thread(
                target=handle_client, args=(conn, addr, monitor_path)
            )
            t.daemon = True
            t.start()
    except KeyboardInterrupt:
        log("stopped")
    finally:
        sock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Narrow host proxy for QEMU ub-decoder-* HMP commands"
    )
    parser.add_argument("--listen-host", default=DEFAULT_LISTEN_HOST)
    parser.add_argument("--listen-port", type=int, default=DEFAULT_LISTEN_PORT)
    parser.add_argument("--monitor", default=DEFAULT_MONITOR,
                        help="QEMU HMP UNIX socket (host path)")
    args = parser.parse_args(argv)
    serve(args.listen_host, args.listen_port, args.monitor)
    return 0


if __name__ == "__main__":
    sys.exit(main())
