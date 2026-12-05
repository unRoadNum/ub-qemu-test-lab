#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对照用的小客户端：按官方 AddDecoderEntry / DeleteDecoderEntry 的 JSON 发 POST。

这不是完整 UBS Engine。默认参数用的是实验室 Exp13 已验证过的测试值
（UBA 0xffffffe00000、destination-cna 0xc、token-id 66、size 2MiB），
仅作默认测试参数，不是模型写死的值，可用命令行覆盖。

用法（在 Guest 里，最小 UBM 已监听官方套接字）：

  python3 ubm_client.py add
  python3 ubm_client.py add --uba 0xffffffe00000 --size 0x200000
  python3 ubm_client.py delete --handle 1
  python3 ubm_client.py query
"""

from __future__ import print_function

import argparse
import http.client
import json
import socket
import sys

DEFAULT_SOCK = "/run/ubm/socket/ubm_nuds/restconf.sock"

PATH_ADD = "/restconf/operations/huawei-vbussw-service:ub-memory-decoder"
PATH_DEL = "/restconf/operations/huawei-vbussw-service:ub-memory-decoder-delete"
PATH_HANDLE = "/restconf/operations/huawei-vbussw-service:ub-memory-handle"

KEY_ADD = "huawei-vbussw-service:ub-memory-decoder"
KEY_DEL = "huawei-vbussw-service:ub-memory-decoder-delete"
KEY_HANDLE = "huawei-vbussw-service:ub-memory-handle"

# ---- Exp13 测试默认值（可被命令行覆盖，不要把它们写进 UBM 分配逻辑）----
# 与已验证的 ub-decoder-add 示例一致：
#   ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0
def parse_int(text, name):
    if isinstance(text, int):
        return text
    s = str(text).strip()
    try:
        if s.lower().startswith("0x"):
            return int(s, 16)
        return int(s, 10)
    except ValueError:
        raise SystemExit("invalid %s: %r" % (name, text))


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path, timeout=10):
        http.client.HTTPConnection.__init__(self, "localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self.sock = sock


def post_json(sock_path, path, body):
    raw = json.dumps(body, ensure_ascii=True, indent=2)
    conn = UnixHTTPConnection(sock_path)
    try:
        conn.putrequest("POST", path, skip_host=False, skip_accept_encoding=True)
        conn.putheader("Host", "localhost")
        conn.putheader("Accept", "application/json")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(raw.encode("utf-8"))))
        conn.putheader("Connection", "close")
        conn.endheaders()
        conn.send(raw.encode("utf-8"))
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, resp.reason, data
    finally:
        conn.close()


def print_result(status, reason, data):
    sys.stdout.write("HTTP %s %s\n" % (status, reason))
    text = data.decode("utf-8", "replace") if data else ""
    try:
        obj = json.loads(text)
        sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    except ValueError:
        sys.stdout.write(text + "\n")
        return 1
    return 0 if status == 200 else 1


def build_add(args):
    # 与 ubse_lcne_decoder_entry.cpp BuildAddReqStr 对齐：
    # destination-cna 是 "0x" + hex；uba 是十进制字符串；size/handle 等是数字。
    uba = parse_int(args.uba, "uba")
    dcna = parse_int(args.destination_cna, "destination-cna")
    size = parse_int(args.size, "size")
    body = {
        KEY_ADD: {
            "slot-id": parse_int(args.slot_id, "slot-id"),
            "ubpu-id": parse_int(args.ubpu_id, "ubpu-id"),
            "iou-id": parse_int(args.iou_id, "iou-id"),
            "mar-id": parse_int(args.mar_id, "mar-id"),
            "decoder-id": parse_int(args.decoder_id, "decoder-id"),
            "destination-cna": "0x%x" % dcna,
            "import-type": parse_int(args.import_type, "import-type"),
            "lb": parse_int(args.lb, "lb"),
            "token-id": parse_int(args.token_id, "token-id"),
            "flag": parse_int(args.flag, "flag"),
            "uba": str(uba),
            "size": size,
            "handle": parse_int(args.handle, "handle"),
        }
    }
    return PATH_ADD, body


def build_delete(args):
    if args.handle is None:
        raise SystemExit("delete requires --handle")
    body = {
        KEY_DEL: {
            "slot-id": parse_int(args.slot_id, "slot-id"),
            "ubpu-id": parse_int(args.ubpu_id, "ubpu-id"),
            "iou-id": parse_int(args.iou_id, "iou-id"),
            "mar-id": parse_int(args.mar_id, "mar-id"),
            "decoder-id": parse_int(args.decoder_id, "decoder-id"),
            "handle": parse_int(args.handle, "handle"),
        }
    }
    return PATH_DEL, body


def build_query(args):
    typ = parse_int(args.type, "type")
    body = {
        KEY_HANDLE: {
            "slot-id": parse_int(args.slot_id, "slot-id"),
            "ubpu-id": parse_int(args.ubpu_id, "ubpu-id"),
            "iou-id": parse_int(args.iou_id, "iou-id"),
            "mar-id": parse_int(args.mar_id, "mar-id"),
            "decoder-id": parse_int(args.decoder_id, "decoder-id"),
            "type": typ,
        }
    }
    return PATH_HANDLE, body


def main(argv=None):
    # Exp13 已验证测试值，仅作客户端默认参数：
    # UBA=0xffffffe00000, CNA=0xc, tokenid=66, size=2MiB, handle=0
    parser = argparse.ArgumentParser(
        description="Small RESTCONF client matching official AddDecoderEntry JSON"
    )
    parser.add_argument("action", choices=("add", "delete", "query"))
    parser.add_argument("--socket", default=DEFAULT_SOCK)
    parser.add_argument("--slot-id", default="1",
                        help="official field; lab UBM accepts and ignores for allocation")
    parser.add_argument("--ubpu-id", default="0")
    parser.add_argument("--iou-id", default="0")
    parser.add_argument("--mar-id", default="0")
    parser.add_argument("--decoder-id", default="0",
                        help="cacheable Decoder 0 (official rule for CC)")
    parser.add_argument("--destination-cna", default="0xc",
                        help="TEST-ONLY Exp13 default; override as needed")
    parser.add_argument("--import-type", default="0")
    parser.add_argument("--lb", default="0")
    parser.add_argument("--token-id", default="66",
                        help="TEST-ONLY Exp13 default; override as needed")
    parser.add_argument("--flag", default="0")
    parser.add_argument("--uba", default="0xffffffe00000",
                        help="TEST-ONLY Exp13 default; sent as decimal string")
    parser.add_argument("--size", default="0x200000",
                        help="TEST-ONLY default 2MiB; sent as a JSON number")
    parser.add_argument("--handle", default=None,
                        help="add: default 0; delete: required")
    parser.add_argument("--type", default="4",
                        help="handle query type; 4 = all types (official)")
    parser.add_argument("--print-request", action="store_true",
                        help="print the JSON body before POST")
    args = parser.parse_args(argv)

    if args.action == "add":
        if args.handle is None:
            args.handle = "0"
        path, body = build_add(args)
    elif args.action == "delete":
        path, body = build_delete(args)
    else:
        path, body = build_query(args)

    if args.print_request:
        sys.stdout.write("POST %s\n%s\n" % (path, json.dumps(body, indent=2)))
    status, reason, data = post_json(args.socket, path, body)
    rc = print_result(status, reason, data)
    if args.action == "add" and rc == 0:
        try:
            obj = json.loads(data.decode("utf-8"))
            output = obj[KEY_ADD]["huawei-vbussw-service:output"]
            if output.get("result") == "success":
                sys.stdout.write(
                    "parsed: hpa=%s (0x%x) handle=%s\n"
                    % (output["hpa"], int(output["hpa"]), output["handle"])
                )
        except Exception:
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
