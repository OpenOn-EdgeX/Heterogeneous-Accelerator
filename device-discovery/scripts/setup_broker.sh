#!/bin/bash
# Prepare the discovery broker on this host: logins, per-device ACL, config.
# Files go to /etc/keti-discovery (readable by the mosquitto account only);
# copies of the device passwords stay in ./run/secrets for distribution.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${PORT:-18886}"
# Loopback for the registry. Add the CSD-facing addresses for the drives, e.g.
#   ADDRESSES="127.0.0.1 $CSD1_BROKER $CSD2_BROKER" DEVICES="$(hostname -s) csd-01 csd-02" scripts/setup_broker.sh
ADDRESSES="${ADDRESSES:-127.0.0.1}"
DEVICES="${DEVICES:-$(hostname -s)}"
CONFIG_DIR="${CONFIG_DIR:-/etc/keti-discovery}"
MOSQUITTO_USER="${MOSQUITTO_USER:-mosquitto}"

mkdir -p run/secrets
chmod 700 run/secrets
python3 - "$CONFIG_DIR" "$PORT" "$ADDRESSES" "$DEVICES" <<'PY'
import sys
from pathlib import Path
from m2m_discovery import broker

config_dir, port, addresses, devices = sys.argv[1], int(sys.argv[2]), sys.argv[3].split(), sys.argv[4].split()
passwords = broker.write_config(config_dir, [(a, port) for a in addresses], ["registry"] + devices)
out = Path("run/secrets")
for name, password in passwords.items():
    path = out / (name + ".password")
    path.touch(mode=0o600)
    path.write_text(password)
print("listeners: " + ", ".join("%s:%d" % (a, port) for a in addresses))
print("logins: " + ", ".join(sorted(passwords)))
PY

chown "$MOSQUITTO_USER":"$MOSQUITTO_USER" "$CONFIG_DIR"/passwords "$CONFIG_DIR"/acl
chmod 640 "$CONFIG_DIR"/passwords "$CONFIG_DIR"/acl
rm -f "$CONFIG_DIR"/*.password          # the broker does not need the cleartext copies
chmod 755 "$CONFIG_DIR"
echo "config: $CONFIG_DIR/mosquitto.conf"
echo "device passwords: run/secrets/ (0600)"
echo
echo "start the broker:   mosquitto -c $CONFIG_DIR/mosquitto.conf -d"
echo "start the registry: python3 -m m2m_discovery.service --port $PORT --password-file run/secrets/registry.password"
