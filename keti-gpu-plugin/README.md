# keti-gpu-plugin

Kubernetes device plugin that discovers NVIDIA GPUs and registers them as virtual units.

## Overview

The plugin reads the GPUs on the node from `/proc/driver/nvidia/gpus` (nvidia-smi is used for memory size and as a fallback), registers `KETI_VGPU_UNITS` virtual units per GPU as `nvidia.com/gpu`, and re-checks the GPUs every `KETI_HEALTH_INTERVAL` seconds. On allocation it passes the GPU device node (`/dev/nvidia<N>`), the control nodes and the GPU UUID to the container.

## Directory Structure
```
keti-gpu-plugin/
├── cmd/main.py              # Entry point
├── pkg/
│   ├── gpu/                 # GPU discovery
│   ├── device_plugin/       # kubelet gRPC server (proto/api.proto)
│   └── config/              # Configuration
├── deploy/daemonset.yaml    # DaemonSet (namespace edge-system)
├── scripts/                 # Build, deploy, debug, test pod
├── Dockerfile
└── requirements.txt
```

## Quick Start
```bash
./scripts/1_build.sh          # build and push the image
./scripts/2_deploy.sh         # deploy the DaemonSet
kubectl apply -f scripts/test/gpu-unit-test.yaml
kubectl logs gpu-unit-test
```

Request in a Pod:
```yaml
resources:
  limits:
    nvidia.com/gpu: 1
```

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `KETI_RESOURCE_NAME` | `nvidia.com/gpu` | Resource name to register |
| `KETI_VGPU_UNITS` | 10 | Virtual units per GPU |
| `KETI_HEALTH_INTERVAL` | 10 | Health check interval (seconds) |
| `KETI_PROC_GPUS` | `/proc/driver/nvidia/gpus` | GPU information path |
| `KETI_DEV_ROOT` | `/dev` | Device node path |

Variables set in the container on allocation: `NVIDIA_VISIBLE_DEVICES`, `KETI_GPU_UUIDS`, `KETI_GPU_DEVICE_IDS`, `KETI_GPU_UNITS`.
