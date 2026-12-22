#!/usr/bin/env bash
# 디바이스 탐지 서비스 (GPU·NPU 호스트): 브로커 + 레지스트리 + 이 호스트의 에이전트.
#   scripts/run.sh          시작 (떠 있는 것은 그대로 둔다)
#   scripts/run.sh stop     중지 (에이전트는 등록 해제 후 종료)
#   scripts/run.sh status   상태와 등록 장치
# CSD 쪽 에이전트는 scripts/install_agent.sh 로 따로 올린다 (CSD 재부팅 뒤에도 다시 실행).
set -u
cd "$(dirname "$0")/.."
CONF="${CONF:-/etc/keti-discovery/mosquitto.conf}"
PORT="${PORT:-18886}"
HTTP="${HTTP:-127.0.0.1:18092}"
HOST_DEVICE="${HOST_DEVICE:-$(hostname -s)}"
mkdir -p run data

broker_pid()   { pgrep -f "^mosquitto -c $CONF" | head -1; }
registry_pid() { pgrep -f '^\S*python3?\S* -u -m m2m_discovery[.]service ' | head -1; }
agent_alive()  { [ -f "run/local-$HOST_DEVICE/agent.pid" ] && kill -0 "$(cat "run/local-$HOST_DEVICE/agent.pid")" 2>/dev/null; }

case "${1:-start}" in
  stop)
    agent_alive && scripts/stop_agent.sh "$HOST_DEVICE" local
    p=$(registry_pid); [ -n "$p" ] && kill "$p"
    sleep 1
    p=$(broker_pid); [ -n "$p" ] && kill "$p"
    echo stopped
    exit 0 ;;
  status)
    p=$(broker_pid);   echo "broker   $([ -n "$p" ] && echo "pid $p" || echo down)"
    p=$(registry_pid); echo "registry $([ -n "$p" ] && echo "pid $p" || echo down)"
    agent_alive && echo "agent    pid $(cat "run/local-$HOST_DEVICE/agent.pid") ($HOST_DEVICE)" || echo "agent    down ($HOST_DEVICE)"
    curl -s -m 3 "http://$HTTP/api/v1/devices" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("devices ", d["counts"])
for x in d["devices"]:
    print("  %-20s %-12s %s" % (x["aei"], x["state"], x["dvi"]["dty"]))' 2>/dev/null || echo "registry API not answering"
    exit 0 ;;
esac

[ -f "$CONF" ] || { echo "no $CONF: run scripts/setup_broker.sh first" >&2; exit 1; }
if [ -z "$(broker_pid)" ]; then
  mosquitto -c "$CONF" -d
  sleep 1
fi
if [ -z "$(registry_pid)" ]; then
  setsid nohup python3 -u -m m2m_discovery.service --port "$PORT" --password-file run/secrets/registry.password \
    --state data/registry.json --http "$HTTP" >> run/registry.log 2>&1 < /dev/null &
  sleep 2
fi
agent_alive || scripts/install_agent.sh "$HOST_DEVICE" local 127.0.0.1 > /dev/null
"$0" status
