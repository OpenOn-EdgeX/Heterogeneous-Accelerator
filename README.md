# Heterogeneous-Accelerator

Device discovery and Kubernetes device plugins for heterogeneous accelerators.

## Overview

Discovers the accelerators attached to edge nodes and registers GPUs and NPUs as Kubernetes resources. GPUs are registered as virtual units, NPUs as whole devices.

## Directory Structure
```
Heterogeneous-Accelerator/
├── keti-gpu-plugin/     # GPU discovery and virtual unit registration (nvidia.com/gpu)
├── keti-npu-plugin/     # NPU discovery and device registration (keti.io/npu)
└── device-discovery/    # Automatic device discovery over MQTT (GPU, NPU, CSD, camera)
```

## Quick Start
```bash
# GPU plugin
cd keti-gpu-plugin
./scripts/1_build.sh
./scripts/2_deploy.sh
kubectl apply -f scripts/test/gpu-unit-test.yaml

# NPU plugin
cd ../keti-npu-plugin
./scripts/1_build.sh
./scripts/2_deploy.sh
kubectl apply -f scripts/test/workloads/npu-test.yaml
```

See [device-discovery/README.md](device-discovery/README.md) for the discovery service.

## Components

| Component | Resource | README |
|---|---|---|
| keti-gpu-plugin | `nvidia.com/gpu` | [keti-gpu-plugin](keti-gpu-plugin/README.md) |
| keti-npu-plugin | `keti.io/npu` | [keti-npu-plugin](keti-npu-plugin/README.md) |
| device-discovery | - | [device-discovery](device-discovery/README.md) |

## License

See [LICENSE](LICENSE) for details.

## Contributors

| Name | Role |
|------|------|
| corehun | Project Lead |
| DrakwonJ | Developer |
| joingi99 | Developer |
| KilJuHyun | Developer |
| Kim-HanGyeol | Developer |
| Nick-Stokes | Developer |
| Sim-suyeon | Developer |
| o-yejin | Developer |
