#!/bin/bash
# Copy the agent to a device over ssh and start it. The device needs python3 (3.8+) only.
#   scripts/install_agent.sh csd-01 "$CSD1_SSH" "$CSD1_BROKER"      # CSD: ssh 대상, CSD가 보는 브로커 주소
#   scripts/install_agent.sh "$(hostname -s)" local 127.0.0.1    # this host, from the checkout
# Running it again replaces the agent it started before. Stop one: scripts/stop_agent.sh
set -euo pipefail
cd "$(dirname "$0")/.."

DEVICE="${1:?device ID (= broker login)}"
TARGET="${2:?user@host for ssh, or 'local'}"
BROKER="${3:?broker address reachable from the device}"
PORT="${PORT:-18886}"
TTL="${TTL:-60}"
REMOTE_DIR="${REMOTE_DIR:-/opt/keti-discovery}"
PASSWORD_FILE="run/secrets/${DEVICE}.password"

test -r "$PASSWORD_FILE" || { echo "no password for $DEVICE; run scripts/setup_broker.sh first" >&2; exit 1; }

# Stop the previous agent by its pid file (pkill -f would also match the ssh command line, which
# contains the agent command, and kill our own shell). SIGTERM makes the agent deregister and
# say offline before it exits. stdin from /dev/null + setsid: otherwise ssh waits on the
# backgrounded process's channel forever.
START='if [ -f agent.pid ] && kill $(cat agent.pid) 2>/dev/null; then sleep 2; fi; '
START+="setsid nohup python3 -u -m m2m_discovery.agent --host $BROKER --port $PORT --device $DEVICE "
START+="--password-file device.password --ttl $TTL --pid-file agent.pid >> agent.log 2>&1 < /dev/null & echo started"

if [ "$TARGET" = local ]; then
    DIR="run/local-$DEVICE"
    mkdir -p "$DIR"
    install -m 600 "$PASSWORD_FILE" "$DIR/device.password"
    # From the checkout, so the agent runs the code under test, not a stale copy.
    (cd "$DIR" && PYTHONPATH="$OLDPWD" bash -c "$START")
    sleep 2
    tail -3 "$DIR/agent.log"
    exit 0
fi

ssh "$TARGET" "mkdir -p $REMOTE_DIR && rm -rf $REMOTE_DIR/m2m_discovery"
scp -q -r m2m_discovery "$TARGET:$REMOTE_DIR/"
scp -q "$PASSWORD_FILE" "$TARGET:$REMOTE_DIR/device.password"
ssh "$TARGET" "chmod 600 $REMOTE_DIR/device.password"
ssh -n "$TARGET" "cd $REMOTE_DIR && $START"
sleep 2
ssh "$TARGET" "tail -3 $REMOTE_DIR/agent.log"
