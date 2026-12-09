#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Route C plan stage 3 — same-guest export → min-UBM add → import returned HPA.

Informal lab stitch of already-verified control plane + data plane.
Not formal T02/P3. Not stage-4 Exp13 acceptance. No real UBFM.

Flow:
  1) OBMM export 2MiB (ALLOW_MMAP); read live uba / tokenid / size from ioctl.
  2) Read live scna / dest CNA from Guest sysfs (topology for this export run).
  3) Drive existing ubm_client.py add with those live values (no Exp13 defaults).
  4) Import using ONLY the hpa returned by the control plane (never assume
     0x40000000000), plus live tokenid / scna / dcna / size.
  5) mmap, first read, full 2MiB compare against the export side.

Success this stage = import hits after add, and contents match.
QEMU may still log "dest CNA is not visible in this QEMU yet"; that is known
and non-blocking. Do not invent a QEMU topology model here.
"""

from __future__ import print_function

import argparse
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SIZE = 0x200000
MARKER = "STAGE3-LB"

# Official RESTCONF keys — same as ubm_client.py / min_ubm.py
KEY_ADD = "huawei-vbussw-service:ub-memory-decoder"
KEY_OUTPUT = "huawei-vbussw-service:output"

# Verified lab sysfs paths from ub-import-route-design.md (Route C ubc+ub-endp).
# Prefer these; if missing, fall back to a short glob under ub_bus_controller*.
SYSFS_SCNA_CANDIDATES = [
    "/sys/devices/ub_bus_controller0/00001/primary_cna",
]
SYSFS_DCNA_CANDIDATES = [
    "/sys/devices/ub_bus_controller0/00001/00002/primary_cna",
]


def log(msg):
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def die(msg, rc=1):
    sys.stderr.write("ERROR: %s\n" % msg)
    sys.exit(rc)


def parse_int(text, name):
    s = str(text).strip()
    try:
        if s.lower().startswith("0x"):
            return int(s, 16)
        return int(s, 10)
    except ValueError:
        die("invalid %s: %r" % (name, text))


def run_helper(helper, args, check=True):
    cmd = [helper] + list(args)
    log("+ " + " ".join(cmd))
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    sys.stdout.write(p.stdout or "")
    sys.stdout.flush()
    if check and p.returncode != 0:
        die("helper failed (rc=%d): %s" % (p.returncode, " ".join(cmd)),
            rc=p.returncode)
    return p


def parse_kv_lines(text):
    out = {}
    for line in (text or "").splitlines():
        if "=" in line and not line.startswith("EXPORT") and not line.startswith("IMPORT") \
           and not line.startswith("FILL") and not line.startswith("mmap") \
           and not line.startswith("read ") and not line.startswith("len ") \
           and not line.startswith("UNIMPORT") and not line.startswith("UNEXPORT") \
           and not line.startswith("first"):
            # only take simple key=value helper tags
            key, val = line.split("=", 1)
            if re.fullmatch(r"[a-z_]+", key):
                out[key] = val.strip()
    return out


def read_cna_file(path):
    with open(path, "r") as f:
        raw = f.read().strip()
    return parse_int(raw, path), path, raw


def find_cna(explicit, candidates, label, glob_pat):
    if explicit is not None:
        v = parse_int(explicit, label)
        log("live %s: %s (from --%s)" % (label, hex(v), label))
        return v
    for path in candidates:
        if os.path.isfile(path):
            v, p, raw = read_cna_file(path)
            log("live %s: %s (sysfs %s raw=%r)" % (label, hex(v), p, raw))
            return v
    matches = sorted(glob.glob(glob_pat))
    if len(matches) == 1:
        v, p, raw = read_cna_file(matches[0])
        log("live %s: %s (sysfs %s raw=%r)" % (label, hex(v), p, raw))
        return v
    die(
        "cannot find live %s. Pass --%s explicitly, or ensure sysfs exists "
        "(tried %s; glob %s -> %s). Stage 3 needs live topology, not Exp13 0x1/0xc."
        % (label, label, candidates, glob_pat, matches)
    )


def find_ubm_client(explicit):
    if explicit:
        if not os.path.isfile(explicit):
            die("ubm_client not found: %s" % explicit)
        return explicit
    candidates = [
        os.path.join(HERE, "ubm_client.py"),
        "/root/ub-min-ubm/ubm_client.py",
        os.path.join(os.path.dirname(HERE), "ub-min-ubm", "guest", "ubm_client.py"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    die("ubm_client.py not found; pass --ubm-client PATH")


def find_helper(explicit):
    if explicit:
        path = explicit
    else:
        path = os.path.join(HERE, "obmm_stage3_helper")
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        die(
            "helper binary missing or not executable: %s\n"
            "On Guest: gcc -O2 -Wall -o %s %s/obmm_stage3_helper.c"
            % (path, path, HERE)
        )
    return path


def drive_ubm_add(ubm_client, sock, uba, dcna, tokenid, size, mar_id, decoder_id):
    """Call existing ubm_client.py; do not reimplement official JSON."""
    cmd = [
        sys.executable, ubm_client, "add",
        "--socket", sock,
        "--uba", hex(uba),
        "--destination-cna", hex(dcna),
        "--token-id", str(tokenid),
        "--size", hex(size),
        "--mar-id", str(mar_id),
        "--decoder-id", str(decoder_id),
        "--handle", "0",
        "--print-request",
    ]
    log("==== exact add request (via ubm_client.py) ====")
    log("+ " + " ".join(cmd))
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    sys.stdout.write(p.stdout or "")
    sys.stdout.flush()
    if p.returncode != 0:
        die("ubm_client add failed (rc=%d)" % p.returncode, rc=p.returncode)

    # Parse JSON object from client stdout (skip the POST preview and HTTP line).
    text = p.stdout or ""
    objs = []
    depth = 0
    start = None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                chunk = text[start:i + 1]
                try:
                    objs.append(json.loads(chunk))
                except ValueError:
                    pass
                start = None

    hpa = handle = None
    for obj in objs:
        if not isinstance(obj, dict):
            continue
        if KEY_ADD not in obj:
            continue
        try:
            output = obj[KEY_ADD][KEY_OUTPUT]
        except (KeyError, TypeError):
            continue
        if output.get("result") != "success":
            die("add result not success: %s" % json.dumps(output, ensure_ascii=False))
        hpa = parse_int(output["hpa"], "hpa")
        handle = parse_int(output["handle"], "handle")
        break

    if hpa is None or handle is None:
        # Fallback: parse "parsed: hpa=... handle=..." line from ubm_client
        m = re.search(r"parsed:\s*hpa=(\d+)\s*\(0x[0-9a-fA-F]+\)\s*handle=(\d+)", text)
        if m:
            hpa = parse_int(m.group(1), "hpa")
            handle = parse_int(m.group(2), "handle")
    if hpa is None or handle is None:
        die("could not parse hpa/handle from ubm_client output")

    log("control-plane returned: hpa=%d (0x%x) handle=%d" % (hpa, hpa, handle))
    log("NOTE: import addr MUST use this hpa; do not assume 0x40000000000")
    return hpa, handle


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Stage 3 same-guest loopback (informal; not T02/P3)"
    )
    ap.add_argument("--helper", default=None,
                    help="path to obmm_stage3_helper binary")
    ap.add_argument("--ubm-client", default=None,
                    help="path to ubm_client.py")
    ap.add_argument("--socket", default="/run/ubm/socket/ubm_nuds/restconf.sock",
                    help="min UBM RESTCONF UNIX socket")
    ap.add_argument("--size", default=hex(DEFAULT_SIZE),
                    help="export size (default 2MiB)")
    ap.add_argument("--scna", default=None,
                    help="override live scna (else sysfs controller primary_cna)")
    ap.add_argument("--dcna", default=None,
                    help="override live dest CNA (else sysfs endpoint primary_cna)")
    ap.add_argument("--mar-id", default="0")
    ap.add_argument("--decoder-id", default="0")
    ap.add_argument("--marker", default=MARKER)
    ap.add_argument("--keep", action="store_true",
                    help="do not unimport/unexport on success (for manual inspect)")
    ap.add_argument("--skip-cleanup-on-fail", action="store_true")
    args = ap.parse_args(argv)

    size = parse_int(args.size, "size")
    if size <= 0 or (size % DEFAULT_SIZE) != 0:
        die("size must be a positive multiple of 2MiB")

    helper = find_helper(args.helper)
    ubm_client = find_ubm_client(args.ubm_client)

    if not os.path.exists("/dev/obmm"):
        die("/dev/obmm missing — load obmm first (informal stage 3; lab already uses it)")
    if not os.path.exists(args.socket):
        die("min UBM socket missing: %s (start min_ubm.py with --proxy-host 127.0.0.1 "
            "--proxy-port 25001 first)" % args.socket)

    log("==== stage3 loopback (informal) ====")
    log("helper=%s" % helper)
    log("ubm_client=%s" % ubm_client)
    log("socket=%s" % args.socket)
    log("requested export size=0x%x" % size)

    # --- live topology (Guest sysfs); not Exp13 constants ---
    scna = find_cna(
        args.scna, SYSFS_SCNA_CANDIDATES, "scna",
        "/sys/devices/ub_bus_controller*/00001/primary_cna",
    )
    dcna = find_cna(
        args.dcna, SYSFS_DCNA_CANDIDATES, "dcna",
        "/sys/devices/ub_bus_controller*/00001/00002/primary_cna",
    )

    exp_id = imp_id = handle = None
    hpa = None
    uba = tokenid = None
    failed = False

    try:
        # 1) export
        log("==== 1) export ====")
        p = run_helper(helper, ["export", "--size", hex(size)])
        kv = parse_kv_lines(p.stdout)
        if "mem_id" not in kv or "uba" not in kv or "tokenid" not in kv:
            die("export did not print mem_id/uba/tokenid")
        exp_id = parse_int(kv["mem_id"], "export mem_id")
        uba = parse_int(kv["uba"], "uba")
        tokenid = parse_int(kv["tokenid"], "tokenid")
        size = parse_int(kv.get("size", hex(size)), "size")
        log("live export params: mem_id=%d uba=0x%x tokenid=%u size=0x%x dcna=0x%x scna=0x%x"
            % (exp_id, uba, tokenid, size, dcna, scna))

        # fill pattern on export side
        run_helper(helper, ["fill", str(exp_id), hex(size), args.marker])

        # 2) add via existing ubm_client (HPA allocated by min UBM)
        log("==== 2) ubm_client add (live params only) ====")
        hpa, handle = drive_ubm_add(
            ubm_client, args.socket, uba, dcna, tokenid, size,
            parse_int(args.mar_id, "mar-id"),
            parse_int(args.decoder_id, "decoder-id"),
        )

        # 3) import returned HPA only
        log("==== 3) import returned HPA ====")
        p = run_helper(helper, [
            "import",
            "--addr", hex(hpa),
            "--length", hex(size),
            "--tokenid", str(tokenid),
            "--scna", hex(scna),
            "--dcna", hex(dcna),
        ])
        kv = parse_kv_lines(p.stdout)
        if "mem_id" not in kv:
            die("import did not print mem_id")
        imp_id = parse_int(kv["mem_id"], "import mem_id")

        # 4) full compare
        log("==== 4) full compare ====")
        p = run_helper(helper, ["compare", str(exp_id), str(imp_id), hex(size)])
        if "match" not in (p.stdout or ""):
            failed = True
            die("compare did not report match", rc=1)

        log("==== SUCCESS ====")
        log("import after add + full compare match")
        log("summary: export_mem_id=%d import_mem_id=%d uba=0x%x tokenid=%u "
            "dcna=0x%x scna=0x%x hpa=0x%x handle=%d size=0x%x"
            % (exp_id, imp_id, uba, tokenid, dcna, scna, hpa, handle, size))
        log("This is stage-3 informal success only — not Exp13 acceptance, not T02/P3.")
        return 0

    except SystemExit:
        failed = True
        raise
    except Exception as exc:
        failed = True
        die("unexpected: %s" % exc)
    finally:
        if args.keep:
            log("keep: leaving export/import in place "
                "(export_mem_id=%s import_mem_id=%s handle=%s)"
                % (exp_id, imp_id, handle))
        elif failed and args.skip_cleanup_on_fail:
            log("skip cleanup on fail")
        else:
            # Best-effort cleanup so reruns are easier.
            if imp_id is not None:
                run_helper(helper, ["unimport", str(imp_id)], check=False)
            if handle is not None and not failed:
                # delete decoder entry only on success path cleanup; on failure
                # leave table for host-side ub-decoder-query inspection unless keep.
                cmd = [
                    sys.executable, ubm_client, "delete",
                    "--socket", args.socket,
                    "--handle", str(handle),
                ]
                log("+ " + " ".join(cmd))
                subprocess.run(cmd, universal_newlines=True)
            elif handle is not None and failed:
                log("left decoder handle=%s for inspection; delete with: "
                    "python3 %s delete --handle %s" % (handle, ubm_client, handle))
            if exp_id is not None and not failed:
                run_helper(helper, ["unexport", str(exp_id)], check=False)
            elif exp_id is not None and failed:
                log("left export mem_id=%s for inspection" % exp_id)


if __name__ == "__main__":
    sys.exit(main() or 0)
