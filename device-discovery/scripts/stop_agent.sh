#!/bin/bash
# Stop an agent started by install_agent.sh. Default SIGTERM = graceful: the agent deletes its
# registration and publishes "offline" itself. KILL=1 drops it like a power cut instead, so the
# broker's Last Will is what tells the registry. PAUSE=1 freezes it (SIGSTOP): the TCP connection
# stays open but silent, so only the keepalive timeout can notice; RESUME=1 sends SIGCONT.
#   scripts/stop_agent.sh csd-01 "$CSD1_SSH"
#   KILL=1 scripts/stop_agent.sh csd-02 "$CSD2_SSH"
set -euo pipefail
cd "$(dirname "$0")/.."

DEVICE="${1:?device ID}"
TARGET="${2:?user@host for ssh, or 'local'}"
REMOTE_DIR="${REMOTE_DIR:-/opt/keti-discovery}"
SIGNAL=TERM
[ "${KILL:-}" = 1 ] && SIGNAL=KILL
[ "${PAUSE:-}" = 1 ] && SIGNAL=STOP
[ "${RESUME:-}" = 1 ] && SIGNAL=CONT
CMD="test -f agent.pid && kill -$SIGNAL \$(cat agent.pid) && echo sent $SIGNAL to \$(cat agent.pid)"
# SIGKILL leaves the pid file behind; drop it so the next install does not signal a reused pid.
[ "$SIGNAL" = KILL ] && CMD+=" && rm -f agent.pid"

if [ "$TARGET" = local ]; then
    (cd "run/local-$DEVICE" && bash -c "$CMD")
else
    ssh -n "$TARGET" "cd $REMOTE_DIR && $CMD"
fi
