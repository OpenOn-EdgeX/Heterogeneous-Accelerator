# device-discovery

Automatic discovery and registration of edge devices (GPU, NPU, CSD, camera) over MQTT.

## Overview

An agent running on each device reads its own hardware and registers it with a registry over MQTT. Topics and messages follow the oneM2M MQTT binding (TS-0010) and request/response format (TS-0004). The registry keeps a device table, tracks online, offline, expired and deregistered states, and serves it over a read-only HTTP API. The agent uses only the Python standard library.

## Directory Structure
```
device-discovery/
├── m2m_discovery/
│   ├── agent.py         # Device agent (reads hardware, registers, refreshes)
│   ├── inventory.py     # Hardware inventory (CPU, memory, GPU, NPU, storage, camera)
│   ├── registry.py      # Device table and state machine
│   ├── service.py       # Registry service (MQTT + HTTP API)
│   ├── protocol.py      # Topics, request/response messages
│   ├── mqtt_min.py      # Minimal MQTT 3.1.1 client
│   └── broker.py        # mosquitto config, ACL, passwords
├── scripts/             # setup_broker.sh, run.sh, install_agent.sh, stop_agent.sh, verify_testbed.py
└── tests/
```

## Quick Start
```bash
export CSD1_SSH=<ssh target of csd-01> CSD1_BROKER=<broker address seen from csd-01>
export CSD2_SSH=<ssh target of csd-02> CSD2_BROKER=<broker address seen from csd-02>

ADDRESSES="127.0.0.1 $CSD1_BROKER $CSD2_BROKER" DEVICES="$(hostname -s) csd-01 csd-02" \
  scripts/setup_broker.sh                                   # broker logins, ACL, config (once)
scripts/run.sh                                              # broker + registry + local agent
scripts/install_agent.sh csd-01 "$CSD1_SSH" "$CSD1_BROKER"  # install and start agent on a device
scripts/install_agent.sh csd-02 "$CSD2_SSH" "$CSD2_BROKER"
scripts/run.sh status
curl -s 127.0.0.1:18092/api/v1/devices
```

Show what a device would report without registering:
```bash
python3 -m m2m_discovery.agent --host x --device x --print-inventory
```

Tests:
```bash
python3 -m unittest discover -s tests -t .
```

## API Endpoints

Registry HTTP API (default `127.0.0.1:18092`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/v1/devices` | GET | Device table |
| `/api/v1/devices/<id>` | GET | One device |
| `/api/v1/events` | GET | State change events |

MQTT topics

| Direction | Topic | Content |
|---|---|---|
| device → registry | `/oneM2M/reg_req/<id>/keti-edge-cse/json` | Register (CREATE, AE) |
| registry → device | `/oneM2M/reg_resp/<id>/keti-edge-cse/json` | Registration result, data topic |
| device → registry | `/oneM2M/req/<id>/keti-edge-cse/json` | Refresh, deregister, retrieve |
| registry → device | `/oneM2M/resp/<id>/keti-edge-cse/json` | Response |
| device / broker | `keti/presence/<id>` (retained) | `online`, or `offline` via Last Will |
| registry → devices | `keti/discovery/probe` | Ask all devices to register again |

Device states: `online`, `offline`, `expired` (lifetime passed), `deregistered`, `unknown` (right after registry restart).

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `HOST_DEVICE` | `$(hostname -s)` | Device ID of the local host |
| `ADDRESSES` | `127.0.0.1` | Broker listen addresses (`setup_broker.sh`) |
| `DEVICES` | `$(hostname -s)` | Device logins to create (`setup_broker.sh`) |
| `PORT` | 18886 | MQTT port |
| `HTTP` | `127.0.0.1:18092` | Registry HTTP address (`run.sh`) |
| `CSD1_SSH`, `CSD1_BROKER`, `CSD2_SSH`, `CSD2_BROKER` | - | Testbed targets (`verify_testbed.py`) |
