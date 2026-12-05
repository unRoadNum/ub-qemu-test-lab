#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""不依赖真实 QEMU 的控制面自检：分配器、HMP 白名单、官方 JSON 往返。"""

from __future__ import print_function

import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest

# 让 "from host / guest" 可导入
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "host"))
sys.path.insert(0, os.path.join(ROOT, "guest"))

import ub_decoder_proxy as proxy  # noqa: E402
import min_ubm  # noqa: E402
import ubm_client  # noqa: E402


PROMPT = "(qemu) "


class MockHmp(object):
    """最小 HMP 模拟：欢迎语 + 提示符，实现 add/del/query。"""

    def __init__(self, path):
        self.path = path
        self.next_handle = 1
        self.table = {}
        self.commands = []
        # 可选：把 HMP 回复改成带 CSI/回显粘连的文本，用来测代理剥离。
        self.mangle = None
        self._stop = threading.Event()
        self._thread = None
        self._server = None

    def start(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.path)
        srv.listen(4)
        srv.settimeout(0.3)
        self._server = srv
        self._thread = threading.Thread(target=self._loop)
        self._thread.daemon = True
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(2)
        if self._server:
            try:
                self._server.close()
            except Exception:
                pass
        if os.path.exists(self.path):
            try:
                os.unlink(self.path)
            except OSError:
                pass

    def _loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except Exception:
                break
            try:
                self._session(conn)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def _session(self, conn):
        conn.settimeout(2)
        greeting = "QEMU 8.2.0 monitor - type 'help' for more information\r\n" + PROMPT
        conn.sendall(greeting.encode("utf-8"))
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                break
            buf += chunk
            if b"\n" not in buf:
                continue
            line, buf = buf.split(b"\n", 1)
            cmd = line.decode("utf-8", "replace").strip()
            if not cmd:
                conn.sendall(PROMPT.encode("utf-8"))
                continue
            self.commands.append(cmd)
            reply = self._handle(cmd)
            if self.mangle is not None:
                reply = self.mangle(cmd, reply)
            conn.sendall((reply + PROMPT).encode("utf-8"))
            if cmd in ("quit", "exit"):
                # 模拟危险命令；测试里不应走到这里
                break

    def _handle(self, cmd):
        if cmd in ("quit", "exit", "q"):
            return "Error: quit is not allowed in this mock\r\n"
        if cmd == "ub-decoder-query":
            if not self.table:
                return (
                    "handle  hpa_base            size                "
                    "uba                 dcna     tokenid  mar  dec\n"
                    "(empty)\n"
                )
            lines = [
                "handle  hpa_base            size                "
                "uba                 dcna     tokenid  mar  dec\n"
            ]
            for h, e in sorted(self.table.items()):
                lines.append(
                    "%-6u  0x%-16x  0x%-16x  0x%-16x  0x%-6x  %-7u  %-3d  %-3d\n"
                    % (h, e["hpa"], e["size"], e["uba"], e["dcna"],
                       e["tokenid"], e["mar_id"], e["decoder_id"])
                )
            return "".join(lines)
        if cmd.startswith("ub-decoder-del "):
            parts = cmd.split()
            handle = int(parts[1], 0)
            if handle not in self.table:
                return "Error: handle %u not found\n" % handle
            del self.table[handle]
            return "ub-decoder: deleted handle=%u\n" % handle
        if cmd.startswith("ub-decoder-add "):
            parts = cmd.split()
            # ub-decoder-add hpa size uba dcna tokenid [mar_id] [decoder_id]
            if len(parts) < 6:
                return "Error: bad args\n"
            hpa = int(parts[1], 0)
            size = int(parts[2], 0)
            uba = int(parts[3], 0)
            dcna = int(parts[4], 0)
            tokenid = int(parts[5], 0)
            mar_id = int(parts[6], 0) if len(parts) > 6 else -1
            decoder_id = int(parts[7], 0) if len(parts) > 7 else 0
            if tokenid > 0xFFFFF:
                return "Error: tokenid out of range\n"
            if size == 0:
                return "Error: size is 0\n"
            handle = self.next_handle
            self.next_handle += 1
            self.table[handle] = {
                "hpa": hpa, "size": size, "uba": uba, "dcna": dcna,
                "tokenid": tokenid, "mar_id": mar_id, "decoder_id": decoder_id,
            }
            return (
                "ub-decoder: added handle=%d hpa=0x%x size=0x%x uba=0x%x "
                "dcna=0x%x tokenid=%u mar_id=%d decoder_id=%d\n"
                % (handle, hpa, size, uba, dcna, tokenid, mar_id, decoder_id)
            )
        return "unknown command: '%s'\n" % cmd


class TestDefaults(unittest.TestCase):
    def test_verified_southbound_defaults(self):
        # 宿主机代理仍只听 127.0.0.1:25000。Guest 侧默认改到 SSH -R 的落点
        # 127.0.0.1:25001，不再是草稿里的 guestfwd 地址 10.0.2.2:25000。
        self.assertEqual(proxy.DEFAULT_LISTEN_HOST, "127.0.0.1")
        self.assertEqual(proxy.DEFAULT_LISTEN_PORT, 25000)
        self.assertEqual(min_ubm.DEFAULT_PROXY_HOST, "127.0.0.1")
        self.assertEqual(min_ubm.DEFAULT_PROXY_PORT, 25001)
        self.assertNotEqual(min_ubm.DEFAULT_PROXY_HOST, "10.0.2.2")
        self.assertNotEqual(min_ubm.DEFAULT_PROXY_PORT, proxy.DEFAULT_LISTEN_PORT)


class TestAnsiStrip(unittest.TestCase):
    def test_strip_csi_inside_handle_and_echo_glue(self):
        # 2026-12-05 删表回复里见过 CSI，以及成功句后面粘着的命令回显。
        # CSI 若夹在 handle= 和数字之间，不剥离就抽不出 handle。
        raw = (
            "\x1b[0mub-decoder: deleted \x1b[Khandle=\x1b[0m1"
            "-decoder-del 1\r\n"
        )
        cleaned = proxy.strip_hmp_controls(raw)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\r", cleaned)
        self.assertIn("deleted handle=1", cleaned)
        self.assertIn("-decoder-del 1", cleaned)
        self.assertEqual(proxy.HANDLE_RE.search(cleaned).group(1), "1")
        self.assertFalse(any(ord(ch) < 32 and ch not in "\n\t" for ch in cleaned))
        # 不剥离时，handle= 后面紧跟的不是数字
        self.assertIsNone(proxy.HANDLE_RE.search(raw))

    def test_strip_other_controls_keep_newlines(self):
        raw = "\x1b[1;32mline1\x1b[0m\r\n\x1b]0;title\x07line2\x00\x7f\n"
        cleaned = proxy.strip_hmp_controls(raw)
        self.assertEqual(cleaned, "line1\nline2\n")
        dumped = json.dumps({"text": cleaned})
        self.assertNotIn("\\u001b", dumped)
        self.assertNotIn("\x1b", dumped)

    def test_dispatch_uses_stripped_text(self):
        tmpdir = tempfile.mkdtemp(prefix="ub-min-ubm-ansi-")
        mon = os.path.join(tmpdir, "monitor.sock")
        hmp = MockHmp(mon)

        def mangle(cmd, reply):
            if cmd.startswith("ub-decoder-add "):
                return (
                    "\x1b[32mub-decoder: added handle=\x1b[0m1 "
                    "hpa=0x40000000000 size=0x200000\x1b[K\r\n"
                )
            if cmd.startswith("ub-decoder-del "):
                return (
                    "\x1b[0mub-decoder: deleted handle=\x1b[K1"
                    "\x1b[0m-decoder-del 1\r\n"
                )
            if cmd == "ub-decoder-query":
                return "\x1b[1m(empty)\x1b[0m\r\n"
            return reply

        hmp.mangle = mangle
        hmp.start()
        try:
            add = proxy.dispatch({
                "op": "add",
                "hpa": "0x40000000000",
                "size": "0x200000",
                "uba": "0xffffffe00000",
                "dcna": "0xc",
                "tokenid": 66,
                "mar_id": 0,
                "decoder_id": 0,
            }, mon)
            self.assertTrue(add.get("ok"), add)
            self.assertEqual(add.get("handle"), 1)
            self.assertNotIn("\x1b", add.get("text", ""))
            self.assertNotIn("\\u001b", json.dumps(add))
            self.assertIn("handle=1", add["text"])

            delete = proxy.dispatch({"op": "del", "handle": 1}, mon)
            self.assertTrue(delete.get("ok"), delete)
            self.assertEqual(delete.get("handle"), 1)
            self.assertIn("deleted handle=1", delete.get("text", ""))
            self.assertIn("-decoder-del 1", delete.get("text", ""))
            self.assertNotIn("\x1b", delete.get("text", ""))
            self.assertNotIn("\\u001b", json.dumps(delete))
            self.assertFalse(any(
                ord(ch) < 32 and ch not in "\n\t"
                for ch in delete.get("text", "")
            ))

            query = proxy.dispatch({"op": "query"}, mon)
            self.assertTrue(query.get("ok"), query)
            self.assertEqual(query.get("text"), "(empty)")
            self.assertNotIn("\x1b", json.dumps(query))
        finally:
            hmp.stop()


class TestAllocator(unittest.TestCase):
    def test_first_fit_and_alignment(self):
        alloc = min_ubm.HpaAllocator()
        self.assertEqual(alloc.allocate(0x200000), 0x40000000000)
        rec = {"hpa": 0x40000000000, "size": 0x200000, "mar_id": 0, "decoder_id": 0, "type": 0}
        alloc.reserve(1, rec)
        self.assertEqual(alloc.allocate(0x200000), 0x40000000000 + 0x200000)
        with self.assertRaises(ValueError):
            alloc.allocate(0x100000)  # 非 2MiB 对齐
        alloc.reserve(2, {"hpa": 0x40000000000 + 0x200000, "size": 0x200000,
                          "mar_id": 0, "decoder_id": 0, "type": 0})
        # 删除第一段后应复用窗口起点
        alloc.pop(1)
        self.assertEqual(alloc.allocate(0x200000), 0x40000000000)

    def test_exhausted(self):
        alloc = min_ubm.HpaAllocator(start=0x200000, end=0x400000, align=0x200000)
        self.assertEqual(alloc.allocate(0x200000), 0x200000)
        alloc.reserve(1, {"hpa": 0x200000, "size": 0x200000, "mar_id": 0, "decoder_id": 0, "type": 0})
        with self.assertRaises(ValueError):
            alloc.allocate(0x200000)


class TestProxyAllowlist(unittest.TestCase):
    def test_rejects_raw_and_quit(self):
        with self.assertRaises(ValueError):
            proxy.build_hmp({"op": "quit"})
        with self.assertRaises(ValueError):
            proxy.build_hmp({"op": "add", "cmd": "quit"})
        # build_hmp 本身不读 cmd 字段；dispatch 前的检查在 handle_client
        with self.assertRaises(ValueError):
            proxy.build_hmp({"op": "help"})

    def test_formats_add(self):
        op, cmd, _ = proxy.build_hmp({
            "op": "add",
            "hpa": "0x40000000000",
            "size": "0x200000",
            "uba": "0xffffffe00000",
            "dcna": "0xc",
            "tokenid": 66,
            "mar_id": 0,
            "decoder_id": 0,
        })
        self.assertEqual(op, "add")
        self.assertEqual(
            cmd,
            "ub-decoder-add 0x40000000000 0x200000 0xffffffe00000 0xc 66 0 0",
        )

    def test_rejects_newline_injection(self):
        with self.assertRaises(ValueError):
            proxy.build_hmp({
                "op": "add",
                "hpa": "1\nquit",
                "size": 1,
                "uba": 1,
                "dcna": 1,
                "tokenid": 1,
            })

    def test_tokenid_limit(self):
        with self.assertRaises(ValueError):
            proxy.build_hmp({
                "op": "add",
                "hpa": 1, "size": 2, "uba": 3, "dcna": 4,
                "tokenid": 0x100000,
            })


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="ub-min-ubm-")
        self.mon = os.path.join(self.tmpdir, "monitor.sock")
        self.ubm_sock = os.path.join(self.tmpdir, "restconf.sock")
        self.hmp = MockHmp(self.mon)
        self.hmp.start()
        # 代理绑到临时端口
        self.proxy_port = _free_port()
        self.proxy_thread = threading.Thread(
            target=proxy.serve,
            args=("127.0.0.1", self.proxy_port, self.mon),
        )
        self.proxy_thread.daemon = True
        self.proxy_thread.start()
        _wait_port(self.proxy_port)
        self.ubm_thread = threading.Thread(
            target=min_ubm.serve,
            args=(self.ubm_sock, "127.0.0.1", self.proxy_port),
        )
        self.ubm_thread.daemon = True
        self.ubm_thread.start()
        _wait_unix(self.ubm_sock)

    def tearDown(self):
        self.hmp.stop()
        # Unix 服务器与代理随进程结束；尽量摘掉套接字
        for path in (self.ubm_sock, self.mon):
            if os.path.exists(path):
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def test_add_query_delete_official_json(self):
        # 官方形态的加表请求：uba 十进制字符串，destination-cna 为 0x 字符串
        status, reason, data = ubm_client.post_json(
            self.ubm_sock, ubm_client.PATH_ADD,
            ubm_client.build_add(_Args())[1],
        )
        self.assertEqual(status, 200, data)
        obj = json.loads(data.decode("utf-8"))
        output = obj[ubm_client.KEY_ADD]["huawei-vbussw-service:output"]
        self.assertEqual(output["result"], "success")
        self.assertIsInstance(output["hpa"], str)
        self.assertIsInstance(output["handle"], str)
        self.assertEqual(int(output["hpa"]), 0x40000000000)
        self.assertEqual(int(output["handle"]), 1)
        # 模拟官方 ConvertStrToUint64：默认十进制，不能是 0x...
        self.assertFalse(output["hpa"].lower().startswith("0x"))
        self.assertFalse(output["handle"].lower().startswith("0x"))

        # 宿主机侧（这里是 mock HMP）应已有表项
        self.assertIn(1, self.hmp.table)
        self.assertEqual(self.hmp.table[1]["uba"], 0xffffffe00000)
        self.assertEqual(self.hmp.table[1]["dcna"], 0xc)
        self.assertEqual(self.hmp.table[1]["tokenid"], 66)
        self.assertEqual(self.hmp.table[1]["size"], 0x200000)

        # handle 查询
        status, reason, data = ubm_client.post_json(
            self.ubm_sock, ubm_client.PATH_HANDLE,
            ubm_client.build_query(_Args())[1],
        )
        self.assertEqual(status, 200, data)
        q = json.loads(data.decode("utf-8"))
        arr = q[ubm_client.KEY_HANDLE]["huawei-vbussw-service:output"]["ub-memory-handles"]["ub-memory-handle"]
        self.assertEqual(len(arr), 1)
        self.assertEqual(arr[0]["handle"], "1")
        self.assertEqual(arr[0]["hpa"], str(0x40000000000))
        self.assertEqual(arr[0]["size"], str(0x200000))

        # 第二次加表应落到窗口里下一段
        status, reason, data = ubm_client.post_json(
            self.ubm_sock, ubm_client.PATH_ADD,
            ubm_client.build_add(_Args())[1],
        )
        obj2 = json.loads(data.decode("utf-8"))
        out2 = obj2[ubm_client.KEY_ADD]["huawei-vbussw-service:output"]
        self.assertEqual(out2["result"], "success")
        self.assertEqual(int(out2["hpa"]), 0x40000000000 + 0x200000)
        self.assertEqual(int(out2["handle"]), 2)

        # 删第一项
        args = _Args()
        args.handle = "1"
        status, reason, data = ubm_client.post_json(
            self.ubm_sock, ubm_client.PATH_DEL,
            ubm_client.build_delete(args)[1],
        )
        objd = json.loads(data.decode("utf-8"))
        self.assertEqual(
            objd[ubm_client.KEY_DEL]["huawei-vbussw-service:output"]["result"],
            "success",
        )
        self.assertNotIn(1, self.hmp.table)
        self.assertIn(2, self.hmp.table)

        # 未对齐 size 应失败，且不得写表
        bad = _Args()
        bad.size = "4096"
        n_before = len(self.hmp.table)
        status, reason, data = ubm_client.post_json(
            self.ubm_sock, ubm_client.PATH_ADD,
            ubm_client.build_add(bad)[1],
        )
        objb = json.loads(data.decode("utf-8"))
        self.assertEqual(
            objb[ubm_client.KEY_ADD]["huawei-vbussw-service:output"]["result"],
            "failed",
        )
        self.assertEqual(len(self.hmp.table), n_before)

    def test_proxy_rejects_raw_hmp(self):
        sock = socket.create_connection(("127.0.0.1", self.proxy_port), 2)
        sock.sendall(b'{"op":"add","cmd":"quit"}\n')
        data = sock.recv(4096)
        sock.close()
        resp = json.loads(data.decode("utf-8"))
        self.assertFalse(resp.get("ok"))
        self.assertIn("not accepted", resp.get("error", ""))

        sock = socket.create_connection(("127.0.0.1", self.proxy_port), 2)
        sock.sendall(b'{"op":"quit"}\n')
        data = sock.recv(4096)
        sock.close()
        resp = json.loads(data.decode("utf-8"))
        self.assertFalse(resp.get("ok"))
        # mock 不应收到 quit
        self.assertNotIn("quit", self.hmp.commands)


class _Args(object):
    """给 ubm_client.build_* 用的简易命名空间，默认就是 Exp13 测试值。"""

    def __init__(self):
        self.slot_id = "1"
        self.ubpu_id = "0"
        self.iou_id = "0"
        self.mar_id = "0"
        self.decoder_id = "0"
        self.destination_cna = "0xc"
        self.import_type = "0"
        self.lb = "0"
        self.token_id = "66"
        self.flag = "0"
        self.uba = "0xffffffe00000"
        self.size = "0x200000"
        self.handle = "0"
        self.type = "4"


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_port(port, tries=50):
    for _ in range(tries):
        try:
            s = socket.create_connection(("127.0.0.1", port), 0.2)
            s.close()
            return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("proxy did not start on port %d" % port)


def _wait_unix(path, tries=50):
    for _ in range(tries):
        if os.path.exists(path):
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(0.2)
                s.connect(path)
                s.close()
                return
            except Exception:
                pass
        time.sleep(0.05)
    raise RuntimeError("UBM socket not ready: %s" % path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
