#!/bin/bash
# 宿主机脚本：在 QEMU / Guest sshd 已经起来之后，按顺序拉起
#   1) 宿主机 decoder 代理（127.0.0.1:25000 → monitor.sock）
#   2) SSH 反向转发（Guest 127.0.0.1:25001 → 宿主机代理 127.0.0.1:25000）
#   3) Guest 里的最小 UBM（南向默认 127.0.0.1:25001）
#
# SSH 使用 ControlMaster：start 时只认证一次（密码或密钥），
# 反向转发和后面进 Guest 的检查都复用这条连接，不会反复要密码。
# 不启动 QEMU，不走 guestfwd，也不直接往 monitor 里写 quit/exit。
# 实验室替身，不是正式 P3，也不替代 T02。
#
# 用法（在宿主机上）：
#   ./start_southbound.sh start
#   ./start_southbound.sh status
#   ./start_southbound.sh stop

set -euo pipefail

PROXY_PY=${PROXY_PY:-/root/ub-qemu/min-ubm/ub_decoder_proxy.py}
MONITOR=${MONITOR:-/root/ub-qemu/monitor.sock}
LISTEN_HOST=127.0.0.1
LISTEN_PORT=${LISTEN_PORT:-25000}
SSH_PORT=${SSH_PORT:-2222}
SSH_USER=${SSH_USER:-root}
SSH_HOST=${SSH_HOST:-127.0.0.1}
TUNNEL_PORT=${TUNNEL_PORT:-25001}
GUEST_MIN_UBM=${GUEST_MIN_UBM:-/root/ub-min-ubm/min_ubm.py}
GUEST_SOCKET=${GUEST_SOCKET:-/run/ubm/socket/ubm_nuds/restconf.sock}
STATE_DIR=${STATE_DIR:-/root/ub-qemu/min-ubm/run}
LOG_DIR=${LOG_DIR:-$STATE_DIR}

PROXY_PIDFILE="$STATE_DIR/proxy.pid"
TUNNEL_PIDFILE="$STATE_DIR/ssh-forward.pid"
CONTROL_PATH="$STATE_DIR/ssh.sock"

usage() {
    echo "Usage: $0 start|stop|status" >&2
    exit 2
}

is_pid_running() {
    local pid=$1
    [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null
}

read_pidfile() {
    local f=$1
    if [ -f "$f" ]; then
        tr -d ' \n' < "$f" || true
    fi
}

port_open() {
    local port=$2
    if command -v ss >/dev/null 2>&1; then
        ss -lnt | awk -v p=":$port" '$4 ~ p"$" { found=1 } END { exit !found }'
        return
    fi
    bash -c "echo >/dev/tcp/$1/$port" 2>/dev/null
}

wait_for_local_port() {
    local port=$1 tries=${2:-30}
    local i
    for i in $(seq 1 "$tries"); do
        if port_open 127.0.0.1 "$port"; then
            return 0
        fi
        sleep 1
    done
    echo "ERROR: 127.0.0.1:$port did not start listening in time" >&2
    return 1
}

mux_is_up() {
    ssh -p "$SSH_PORT" \
        -o ControlPath="$CONTROL_PATH" \
        -o ControlMaster=no \
        -O check \
        "${SSH_USER}@${SSH_HOST}" >/dev/null 2>&1
}

ssh_cmd() {
    ssh -p "$SSH_PORT" \
        -o ControlMaster=no \
        -o ControlPath="$CONTROL_PATH" \
        -o StrictHostKeyChecking=accept-new \
        "${SSH_USER}@${SSH_HOST}" "$@"
}

open_mux() {
    if mux_is_up; then
        echo "SSH master already up, reuse it (Guest :$TUNNEL_PORT -> $LISTEN_HOST:$LISTEN_PORT)"
        return 0
    fi
    rm -f "$CONTROL_PATH"
    # -f 后台，-N 不执行远程命令。ControlPersist=yes 保持这条连接，直到 stop。
    # -R 和之后的 ssh_cmd 都走这个 master，所以密码只在这里问一次。
    ssh -p "$SSH_PORT" -fN \
        -o ControlMaster=yes \
        -o ControlPath="$CONTROL_PATH" \
        -o ControlPersist=yes \
        -o ExitOnForwardFailure=yes \
        -o StrictHostKeyChecking=accept-new \
        -R "${TUNNEL_PORT}:127.0.0.1:${LISTEN_PORT}" \
        "${SSH_USER}@${SSH_HOST}"
    if ! mux_is_up; then
        echo "ERROR: SSH master did not stay running. Check Guest sshd AllowTcpForwarding yes, and whether the password was entered." >&2
        exit 1
    fi
    echo "started SSH master with -R (Guest :$TUNNEL_PORT -> $LISTEN_HOST:$LISTEN_PORT)"
}

close_mux() {
    if mux_is_up; then
        ssh -p "$SSH_PORT" \
            -o ControlPath="$CONTROL_PATH" \
            -o ControlMaster=no \
            -O exit \
            "${SSH_USER}@${SSH_HOST}" >/dev/null 2>&1 || true
        echo "stopped SSH master (and -R forward)"
    fi
    rm -f "$CONTROL_PATH"
}

kill_pidfile() {
    local file=$1 name=$2
    local pid
    pid=$(read_pidfile "$file")
    if is_pid_running "${pid:-}"; then
        kill "$pid" 2>/dev/null || true
        sleep 0.2
        is_pid_running "$pid" && kill -9 "$pid" 2>/dev/null || true
        echo "stopped $name pid=$pid"
    fi
    rm -f "$file"
}

resolve_proxy_py() {
    if [ -f "$PROXY_PY" ]; then
        return 0
    fi
    if [ -f /root/ub-qemu/min-ubm/host/ub_decoder_proxy.py ]; then
        PROXY_PY=/root/ub-qemu/min-ubm/host/ub_decoder_proxy.py
        return 0
    fi
    echo "ERROR: proxy script not found at $PROXY_PY" >&2
    echo "Set PROXY_PY to the path of ub_decoder_proxy.py" >&2
    return 1
}

do_status() {
    local proxy_pid
    proxy_pid=$(read_pidfile "$PROXY_PIDFILE")
    if is_pid_running "${proxy_pid:-}"; then
        echo "proxy: running pid=$proxy_pid ($LISTEN_HOST:$LISTEN_PORT)"
    elif port_open 127.0.0.1 "$LISTEN_PORT"; then
        echo "proxy: listening on $LISTEN_HOST:$LISTEN_PORT (pidfile missing)"
    else
        echo "proxy: not running"
    fi
    if mux_is_up; then
        echo "ssh -R: SSH master is up (Guest :$TUNNEL_PORT -> $LISTEN_HOST:$LISTEN_PORT)"
        if ssh_cmd "test -S $GUEST_SOCKET"; then
            echo "min_ubm: Guest socket $GUEST_SOCKET is present"
        else
            echo "min_ubm: Guest socket $GUEST_SOCKET is not present"
        fi
    else
        echo "ssh -R: SSH master is not running"
        echo "min_ubm: skipped (no SSH master; will not ask for a password)"
    fi
}

do_stop() {
    # 先停 Guest 里的最小 UBM，再拆隧道，再停代理。
    if mux_is_up; then
        ssh_cmd "pkill -f $GUEST_MIN_UBM || true" 2>/dev/null || true
    fi
    close_mux
    # 兼容上一版没有 ControlMaster、只记下 ssh -R 进程的情况。
    kill_pidfile "$TUNNEL_PIDFILE" "ssh -R"
    kill_pidfile "$PROXY_PIDFILE" "proxy"
}

do_start() {
    resolve_proxy_py
    mkdir -p "$STATE_DIR" "$LOG_DIR"

    if [ ! -S "$MONITOR" ]; then
        echo "ERROR: QEMU monitor socket not found: $MONITOR" >&2
        echo "Start QEMU first with the current run_qemu.sh (no guestfwd), then retry." >&2
        exit 1
    fi

    if ! port_open 127.0.0.1 "$SSH_PORT"; then
        echo "ERROR: Guest sshd is not reachable at 127.0.0.1:$SSH_PORT" >&2
        echo "Wait until: ssh -p $SSH_PORT ${SSH_USER}@${SSH_HOST}" >&2
        exit 1
    fi

    if port_open 127.0.0.1 "$LISTEN_PORT"; then
        echo "proxy already listening on $LISTEN_HOST:$LISTEN_PORT, reuse it"
    else
        if [ ! -f "$PROXY_PY" ]; then
            echo "ERROR: $PROXY_PY not found" >&2
            exit 1
        fi
        nohup python3 "$PROXY_PY" \
            --listen-host "$LISTEN_HOST" \
            --listen-port "$LISTEN_PORT" \
            --monitor "$MONITOR" \
            >"$LOG_DIR/proxy.log" 2>&1 &
        echo $! > "$PROXY_PIDFILE"
        wait_for_local_port "$LISTEN_PORT" 15
        echo "started proxy pid=$(cat "$PROXY_PIDFILE") log=$LOG_DIR/proxy.log"
    fi

    open_mux

    if ! ssh_cmd "bash -c 'echo >/dev/tcp/127.0.0.1/${TUNNEL_PORT}'"; then
        echo "ERROR: Guest cannot connect to 127.0.0.1:${TUNNEL_PORT}. ssh -R may have failed (AllowTcpForwarding?)." >&2
        exit 1
    fi

    ssh_cmd "test -f $GUEST_MIN_UBM" || {
        echo "ERROR: $GUEST_MIN_UBM not found in the Guest. Copy min_ubm.py there first." >&2
        exit 1
    }

    ssh_cmd "bash -s" <<REMOTE
set -euo pipefail
if [ -S '$GUEST_SOCKET' ]; then
    echo "min_ubm already has socket $GUEST_SOCKET, reuse it"
    exit 0
fi
mkdir -p "$(dirname "$GUEST_SOCKET")"
nohup python3 '$GUEST_MIN_UBM' \
    --socket '$GUEST_SOCKET' \
    --proxy-host 127.0.0.1 \
    --proxy-port $TUNNEL_PORT \
    >/tmp/min_ubm.log 2>&1 &
echo \$!
REMOTE

    i=0
    while [ "$i" -lt 15 ]; do
        if ssh_cmd "test -S $GUEST_SOCKET"; then
            echo "min_ubm is up, socket=$GUEST_SOCKET (Guest log: /tmp/min_ubm.log)"
            return 0
        fi
        i=$((i + 1))
        sleep 1
    done
    echo "ERROR: min_ubm started but $GUEST_SOCKET did not appear. Check /tmp/min_ubm.log in the Guest." >&2
    exit 1
}

cmd=${1:-}
case "$cmd" in
    start)  do_start; do_status ;;
    stop)   do_stop; do_status ;;
    status) do_status ;;
    *)      usage ;;
esac
