#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guest 侧最小 UBM：听官方 RESTCONF UNIX 套接字，按公开 JSON 加表/删表。

北向（与公开 UBS Engine AddDecoderEntry / DeleteDecoderEntry / GetAllMemHandles
对齐，源文件见仓库 docs）：

  POST /restconf/operations/huawei-vbussw-service:ub-memory-decoder
  POST /restconf/operations/huawei-vbussw-service:ub-memory-decoder-delete
  POST /restconf/operations/huawei-vbussw-service:ub-memory-handle

成功加表时 output.result 为 "success"，hpa 和 handle 以十进制字符串返回。
请求里没有本端 HPA；本进程从 MAR0 CC 窗口 first-fit 分配，再经窄通道
让宿主机代理执行 ub-decoder-add。QEMU 返回的 handle 为准。

南向：连接 Guest 本机 127.0.0.1:25001（可改）。这是宿主机 SSH 反向转发
的落点，转到宿主机代理 127.0.0.1:25000。不要连 10.0.2.2：那是 slirp 网关，
guestfwd 绑上去会失败，而且 guestfwd 在这台 QEMU 8.2 上不是可靠的数据通道。
绝不打开宿主机 /root/ub-qemu/monitor.sock。

QEMU 重启后内存里的 Decoder 表会丢，本进程也必须一起重启，两边都当空表。
"""

from __future__ import print_function

import argparse
import json
import os
import socket
import sys
import threading
import time
import traceback

try:
    import socketserver
    from http.server import BaseHTTPRequestHandler
except ImportError:  # pragma: no cover - Py2 fallback, not expected
    raise SystemExit("Python 3 is required")

# 官方套接字，见 ubs-engine/src/include/ubse_common_def.h 中 UBM_UDS_ADDRESS
DEFAULT_SOCK = "/run/ubm/socket/ubm_nuds/restconf.sock"
# 2026-12-04 草稿默认连 10.0.2.2:25000，打算走 guestfwd。2026-12-05 核对后
# 改成 Guest 本机 25001：宿主机执行
#   ssh -p 2222 -N -R 25001:127.0.0.1:25000 root@127.0.0.1
# 时，Guest 上的 25001 会转到宿主机代理 127.0.0.1:25000。
# 两个端口故意不同，和已经跑通的那条命令一致。代理监听端口仍是 25000。
DEFAULT_PROXY_HOST = "127.0.0.1"
DEFAULT_PROXY_PORT = 25001

# 已验证的 cacheable MAR0 CC 窗口
HPA_WINDOW_START = 0x40000000000
HPA_WINDOW_END = 0x48000000000  # 不含
HPA_ALIGN = 2 * 1024 * 1024  # 与现有 import 粒度一致：2MiB

# 官方 RESTCONF 路径与根键，见 ubse_lcne_decoder_entry.cpp / _handle.cpp
PATH_ADD = "/restconf/operations/huawei-vbussw-service:ub-memory-decoder"
PATH_DEL = "/restconf/operations/huawei-vbussw-service:ub-memory-decoder-delete"
PATH_HANDLE = "/restconf/operations/huawei-vbussw-service:ub-memory-handle"
# 本段不做 invalidate，收到后明确返回失败
PATH_INVALID = "/restconf/operations/huawei-vbussw-service:ub-memory-decoder-invalid"

KEY_ADD = "huawei-vbussw-service:ub-memory-decoder"
KEY_DEL = "huawei-vbussw-service:ub-memory-decoder-delete"
KEY_HANDLE = "huawei-vbussw-service:ub-memory-handle"
KEY_INVALID = "huawei-vbussw-service:ub-memory-decoder-invalid"
KEY_OUTPUT = "huawei-vbussw-service:output"

# 公开头文件里「查询全部类型」的取值
HANDLE_TYPE_ALL = 4

MAX_BODY = 1024 * 1024
PROXY_TIMEOUT = 10.0


def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    sys.stderr.write("[%s] min-ubm: %s\n" % (ts, msg))
    sys.stderr.flush()


def parse_uint(value, name, required=True, default=None):
    if value is None:
        if required:
            raise ValueError("missing field %s" % name)
        return default
    if isinstance(value, bool):
        raise ValueError("%s must not be a boolean" % name)
    if isinstance(value, int):
        if value < 0:
            raise ValueError("%s must be non-negative" % name)
        return value
    if isinstance(value, float):
        if value != int(value) or value < 0:
            raise ValueError("%s must be a non-negative integer" % name)
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("%s is empty" % name)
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
    raise ValueError("%s has unsupported type" % name)


def dec_str(value):
    """官方客户端用 GetStrFromJsonPtr + ConvertStrToUint64（十进制）解析。"""
    return str(int(value))


def extract_input(body, key):
    """取出操作根对象。官方请求把字段直接放在根键下，没有 input 包装。

    若有人按常见 YANG input 包装来发，也兼容一层 input。
    """
    if not isinstance(body, dict) or key not in body:
        raise ValueError("request root key %s is missing" % key)
    inner = body[key]
    if not isinstance(inner, dict):
        raise ValueError("request root %s must be an object" % key)
    if "input" in inner and isinstance(inner["input"], dict):
        return inner["input"]
    return inner


class HpaAllocator(object):
    """[HPA_WINDOW_START, HPA_WINDOW_END) 上按 2MiB 对齐的 first-fit 分配器。"""

    def __init__(self, start=HPA_WINDOW_START, end=HPA_WINDOW_END, align=HPA_ALIGN):
        self.start = start
        self.end = end
        self.align = align
        self._lock = threading.Lock()
        # handle -> {hpa, size, uba, dcna, tokenid, mar_id, decoder_id, import_type, ...}
        self.entries = {}

    def _overlaps(self, a, a_size, b, b_size):
        return a < (b + b_size) and b < (a + a_size)

    def allocate(self, size):
        if size <= 0:
            raise ValueError("size must be greater than 0")
        if size % self.align != 0:
            raise ValueError(
                "size 0x%x is not aligned to 2MiB (0x%x)" % (size, self.align)
            )
        with self._lock:
            busy = sorted((e["hpa"], e["size"]) for e in self.entries.values())
            cursor = self.start
            if cursor % self.align:
                cursor += self.align - (cursor % self.align)
            for hpa, used in busy:
                if cursor + size <= hpa:
                    break
                nxt = hpa + used
                if nxt % self.align:
                    nxt += self.align - (nxt % self.align)
                if nxt > cursor:
                    cursor = nxt
            if cursor + size > self.end:
                raise ValueError(
                    "MAR0 CC window exhausted: need 0x%x bytes, next=0x%x, end=0x%x"
                    % (size, cursor, self.end)
                )
            return cursor

    def reserve(self, handle, rec):
        with self._lock:
            self.entries[handle] = rec

    def pop(self, handle):
        with self._lock:
            return self.entries.pop(handle, None)

    def get(self, handle):
        with self._lock:
            return self.entries.get(handle)

    def list_entries(self, mar_id=None, decoder_id=None, typ=None):
        with self._lock:
            items = list(self.entries.items())
        out = []
        for handle, rec in sorted(items, key=lambda kv: kv[0]):
            if mar_id is not None and rec.get("mar_id") != mar_id:
                continue
            if decoder_id is not None and rec.get("decoder_id") != decoder_id:
                continue
            if typ is not None and typ != HANDLE_TYPE_ALL and rec.get("type", 0) != typ:
                continue
            out.append((handle, rec))
        return out


class ProxyClient(object):
    def __init__(self, host, port, timeout=PROXY_TIMEOUT):
        self.host = host
        self.port = int(port)
        self.timeout = timeout

    def call(self, req):
        line = (json.dumps(req, ensure_ascii=True) + "\n").encode("utf-8")
        sock = socket.create_connection((self.host, self.port), self.timeout)
        try:
            sock.settimeout(self.timeout)
            sock.sendall(line)
            # 对端处理完会关掉写方向或发来一行 JSON
            buf = b""
            while b"\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > 1024 * 1024:
                    raise IOError("proxy response too large")
        finally:
            try:
                sock.close()
            except Exception:
                pass
        if not buf:
            raise IOError("empty response from host proxy at %s:%d" % (self.host, self.port))
        text = buf.split(b"\n", 1)[0].decode("utf-8", "replace")
        try:
            resp = json.loads(text)
        except ValueError:
            raise IOError("proxy returned non-JSON: %r" % text[:200])
        if not isinstance(resp, dict):
            raise IOError("proxy returned a non-object")
        return resp


def operation_response(key, result, extra=None):
    output = {"result": result}
    if extra:
        output.update(extra)
    return {key: {KEY_OUTPUT: output}}


class MinUbm(object):
    def __init__(self, proxy):
        self.proxy = proxy
        self.alloc = HpaAllocator()

    def handle_add(self, body):
        inp = extract_input(body, KEY_ADD)
        # 官方 BuildAddReqStr 字段；本端 HPA 不在请求里。
        slot_id = parse_uint(inp.get("slot-id"), "slot-id", required=False, default=0)
        ubpu_id = parse_uint(inp.get("ubpu-id"), "ubpu-id", required=False, default=0)
        iou_id = parse_uint(inp.get("iou-id"), "iou-id", required=False, default=0)
        mar_id = parse_uint(inp.get("mar-id"), "mar-id", required=False, default=0)
        decoder_id = parse_uint(inp.get("decoder-id"), "decoder-id", required=False, default=0)
        dcna = parse_uint(inp.get("destination-cna"), "destination-cna")
        import_type = parse_uint(inp.get("import-type"), "import-type", required=False, default=0)
        lb = parse_uint(inp.get("lb"), "lb", required=False, default=0)
        token_id = parse_uint(inp.get("token-id"), "token-id")
        flag = parse_uint(inp.get("flag"), "flag", required=False, default=0)
        uba = parse_uint(inp.get("uba"), "uba")
        size = parse_uint(inp.get("size"), "size")
        # 普通借入/共享官方填 0。本段不做预引入，请求里的 handle 只记录，
        # 真正写入响应的是 QEMU 返回值。
        req_handle = parse_uint(inp.get("handle"), "handle", required=False, default=0)
        _ = (slot_id, lb, flag, req_handle)  # 收下但不用来写死 HPA

        hpa = self.alloc.allocate(size)
        proxy_req = {
            "op": "add",
            "hpa": "0x%x" % hpa,
            "size": "0x%x" % size,
            "uba": "0x%x" % uba,
            "dcna": "0x%x" % dcna,
            "tokenid": token_id,
            "mar_id": mar_id,
            "decoder_id": decoder_id,
        }
        log("add: alloc hpa=0x%x size=0x%x uba=0x%x dcna=0x%x tokenid=%u -> proxy" % (
            hpa, size, uba, dcna, token_id))
        try:
            resp = self.proxy.call(proxy_req)
        except Exception as exc:
            return 200, operation_response(KEY_ADD, "failed", {"reason": "proxy error: %s" % exc})
        if not resp.get("ok"):
            err = resp.get("error") or "proxy add failed"
            return 200, operation_response(KEY_ADD, "failed", {"reason": err, "hmp": resp.get("text", "")})
        handle = resp.get("handle")
        try:
            handle = int(handle)
        except (TypeError, ValueError):
            return 200, operation_response(KEY_ADD, "failed", {"reason": "proxy returned no handle"})
        rec = {
            "hpa": hpa,
            "size": size,
            "uba": uba,
            "dcna": dcna,
            "tokenid": token_id,
            "mar_id": mar_id,
            "decoder_id": decoder_id,
            "ubpu_id": ubpu_id,
            "iou_id": iou_id,
            "import_type": import_type,
            "type": import_type,
            # 实验室简化：QEMU 表是扁平列表，没有公开的 entry/block 几何
            "entry_start": 0,
            "entry_end": 0,
            "block_start": 0,
            "block_end": 0,
        }
        self.alloc.reserve(handle, rec)
        log("add: qemu handle=%u hpa=0x%x reserved" % (handle, hpa))
        return 200, operation_response(KEY_ADD, "success", {
            "hpa": dec_str(hpa),
            "handle": dec_str(handle),
        })

    def handle_del(self, body):
        inp = extract_input(body, KEY_DEL)
        handle = parse_uint(inp.get("handle"), "handle")
        try:
            resp = self.proxy.call({"op": "del", "handle": handle})
        except Exception as exc:
            return 200, operation_response(KEY_DEL, "failed", {"reason": "proxy error: %s" % exc})
        if not resp.get("ok"):
            err = resp.get("error") or "proxy del failed"
            return 200, operation_response(KEY_DEL, "failed", {"reason": err, "hmp": resp.get("text", "")})
        rec = self.alloc.pop(handle)
        log("del: handle=%u local_entry=%s" % (handle, "yes" if rec else "no"))
        return 200, operation_response(KEY_DEL, "success")

    def handle_query(self, body):
        inp = extract_input(body, KEY_HANDLE)
        mar_id = parse_uint(inp.get("mar-id"), "mar-id", required=False, default=None)
        decoder_id = parse_uint(inp.get("decoder-id"), "decoder-id", required=False, default=None)
        typ = parse_uint(inp.get("type"), "type", required=False, default=HANDLE_TYPE_ALL)
        items = self.alloc.list_entries(mar_id=mar_id, decoder_id=decoder_id, typ=typ)
        if not items:
            handles_obj = {}
        else:
            arr = []
            for handle, rec in items:
                arr.append({
                    "handle": dec_str(handle),
                    "hpa": dec_str(rec["hpa"]),
                    "size": dec_str(rec["size"]),
                    # 下列索引是实验室占位，不是硬件 entry/block 几何
                    "entry-start-index": rec.get("entry_start", 0),
                    "entry-end-index": rec.get("entry_end", 0),
                    "block-start-index": rec.get("block_start", 0),
                    "block-end-index": rec.get("block_end", 0),
                    "type": rec.get("type", 0),
                })
            handles_obj = {"ub-memory-handle": arr}
        # 官方解析不检查 result，但带上 success 更清楚
        return 200, {
            KEY_HANDLE: {
                KEY_OUTPUT: {
                    "ub-memory-handles": handles_obj,
                }
            }
        }

    def handle_invalid(self, body):
        _ = body
        return 200, operation_response(KEY_INVALID, "failed", {
            "reason": "invalidate is out of scope for this lab stage",
        })

    def dispatch(self, path, body):
        # 去掉查询串，保留官方路径里的冒号
        path = path.split("?", 1)[0]
        if path == PATH_ADD:
            return self.handle_add(body)
        if path == PATH_DEL:
            return self.handle_del(body)
        if path == PATH_HANDLE:
            return self.handle_query(body)
        if path == PATH_INVALID:
            return self.handle_invalid(body)
        return 404, {"error": "unsupported path", "path": path}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        close_connection = True

        def log_message(self, fmt, *args):
            log("http " + (fmt % args))

        def _send_json(self, status, obj):
            data = json.dumps(obj, ensure_ascii=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            length = self.headers.get("Content-Length")
            try:
                n = int(length) if length is not None else 0
            except ValueError:
                self._send_json(400, {"error": "bad Content-Length"})
                return
            if n < 0 or n > MAX_BODY:
                self._send_json(400, {"error": "body too large"})
                return
            raw = self.rfile.read(n) if n else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"error": "body is not JSON"})
                return
            try:
                status, obj = app.dispatch(self.path, body)
            except ValueError as exc:
                # 字段错误：仍用 200 + result=failed，方便对照官方客户端
                key = KEY_ADD
                if self.path.split("?", 1)[0] == PATH_DEL:
                    key = KEY_DEL
                elif self.path.split("?", 1)[0] == PATH_HANDLE:
                    key = KEY_HANDLE
                status, obj = 200, operation_response(key, "failed", {"reason": str(exc)})
            except Exception as exc:
                log("internal error: %s\n%s" % (exc, traceback.format_exc()))
                status, obj = 500, {"error": "internal error"}
            self._send_json(status, obj)

        def do_GET(self):
            self._send_json(405, {"error": "POST only"})

        def do_PUT(self):
            self._send_json(405, {"error": "POST only"})

    return Handler


class ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def prepare_socket_path(path):
    directory = os.path.dirname(path) or "."
    if not os.path.isdir(directory):
        os.makedirs(directory, mode=0o755)
        log("created directory %s" % directory)
    if os.path.exists(path):
        if not _is_socket(path):
            raise SystemExit("refusing to replace non-socket path %s" % path)
        os.unlink(path)
    return path


def _is_socket(path):
    try:
        import stat
        return stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        return False


def serve(sock_path, proxy_host, proxy_port):
    prepare_socket_path(sock_path)
    app = MinUbm(ProxyClient(proxy_host, proxy_port))
    server = ThreadingUnixHTTPServer(sock_path, make_handler(app))
    try:
        os.chmod(sock_path, 0o666)
    except OSError as exc:
        log("warning: chmod socket failed: %s" % exc)
    log("listening on UNIX socket %s" % sock_path)
    log("southbound proxy %s:%d (SSH -R stand-in for UBFM+hardware)" % (
        proxy_host, proxy_port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("stopped")
    finally:
        server.server_close()
        if os.path.exists(sock_path):
            try:
                os.unlink(sock_path)
            except OSError:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Minimal lab UBM (RESTCONF over UNIX socket)")
    parser.add_argument("--socket", default=DEFAULT_SOCK)
    parser.add_argument("--proxy-host", default=DEFAULT_PROXY_HOST,
                        help="Guest-side southbound host (default 127.0.0.1, the SSH -R listener)")
    parser.add_argument("--proxy-port", type=int, default=DEFAULT_PROXY_PORT,
                        help="Guest-side southbound port (default 25001; host proxy stays on 25000)")
    args = parser.parse_args(argv)
    serve(args.socket, args.proxy_host, args.proxy_port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
