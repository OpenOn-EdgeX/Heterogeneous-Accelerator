# keti-npu-plugin

Kubernetes device plugin that discovers NPUs and registers them as `keti.io/npu`.

## Overview

The plugin detects FuriosaAI Warboy (`/dev/npu<N>*`) and RNGD (`/dev/rngd/npu<N>mgmt`) devices and registers each device as one `keti.io/npu` resource (`npu-<N>`, `rngd-<N>`). On allocation it passes all device nodes of the allocated NPU to the container.

## Directory Structure
```
keti-npu-plugin/
├── cmd/main.py                 # Entry point
├── pkg/
│   ├── npu/                    # NPU discovery and state
│   ├── device_plugin/          # kubelet gRPC server (proto/api.proto)
│   └── config/                 # Configuration
├── config/config.yaml
├── deploy/daemonset.yaml       # DaemonSet (namespace edge-system)
├── scripts/                    # Build, deploy, debug, test workload
├── Dockerfile
└── requirements.txt
```

## Quick Start
```bash
./scripts/1_build.sh          # build and push the image
./scripts/2_deploy.sh         # deploy the DaemonSet
kubectl apply -f scripts/test/workloads/npu-test.yaml
kubectl logs npu-test
```

Request in a Pod:
```yaml
resources:
  limits:
    keti.io/npu: 1
```

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `KETI_RESOURCE_NAME` | `keti.io/npu` | Resource name to register |
| `NPU_DEVICE_COUNT` | 1 | Number of test devices on a node without NPUs |
| `KETI_DEV_ROOT` | `/dev` | Warboy device node path |
| `KETI_RNGD_ROOT` | `/dev/rngd` | RNGD device node path |
| `KETI_DEFAULT_MEMORY_MB` | 16384 | Default memory per device (MB) |
| `KETI_LOG_LEVEL` | `INFO` | Log level |

Variables set in the container on allocation: `KETI_NPU_DEVICE_IDS`, `NPU_VISIBLE_DEVICES`, `KETI_NPU_MODELS`.
