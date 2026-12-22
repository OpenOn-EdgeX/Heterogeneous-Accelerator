# keti-gpu-plugin

노드의 NVIDIA GPU를 찾아 가상 단위로 Kubernetes에 등록하는 device plugin입니다.

GPU를 찾고 등록하는 일만 합니다. SM·메모리를 실제로 나누지는 않습니다. GPU 분할은 [KETRIS](https://github.com/OpenOn-EdgeX/KETRIS)가 맡습니다.

## 동작

| 단계 | 내용 |
|---|---|
| 탐지 | `/proc/driver/nvidia/gpus/*/information`에서 GPU 번호(Device Minor)·UUID·모델을 읽습니다. nvidia-smi가 있으면 메모리 크기를 덧붙이고, `/proc` 정보를 못 읽을 때는 nvidia-smi 결과를 씁니다. |
| 등록 | GPU마다 `KETI_VGPU_UNITS`개(기본 10)의 가상 단위를 `nvidia.com/gpu`로 등록합니다. 단위 이름은 `keti-gpu<GPU 번호>-<순번>`입니다. |
| 상태 점검 | `KETI_HEALTH_INTERVAL`초(기본 10)마다 GPU를 다시 찾아, 사라진 GPU의 단위는 Unhealthy로 알립니다. |
| 할당 | 할당된 단위가 속한 GPU의 `/dev/nvidia<N>`과 제어 노드(`nvidiactl`, `nvidia-uvm`, `nvidia-uvm-tools`)를 넘기고, 환경 변수로 GPU UUID를 알려 줍니다. |

할당 때 컨테이너에 넣는 환경 변수:

| 변수 | 내용 |
|---|---|
| `NVIDIA_VISIBLE_DEVICES` | 할당된 GPU의 UUID |
| `KETI_GPU_UUIDS` | 할당된 GPU의 UUID |
| `KETI_GPU_DEVICE_IDS` | 할당된 가상 단위 이름 |
| `KETI_GPU_UNITS` | 할당된 가상 단위 수 |

## 구성

```
keti-gpu-plugin/
├── cmd/main.py              # 진입점
├── pkg/
│   ├── gpu/                 # GPU 탐지
│   ├── device_plugin/       # kubelet gRPC 서버 (proto/api.proto)
│   └── config/              # 환경 변수
├── deploy/daemonset.yaml    # namespace edge-system
├── scripts/
│   ├── 1_build.sh           # 이미지 빌드 후 레지스트리로 push
│   ├── 2_deploy.sh          # DaemonSet 배포
│   ├── 3_debug.sh
│   └── test/gpu-unit-test.yaml
├── Dockerfile
└── requirements.txt
```

## 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `KETI_RESOURCE_NAME` | `nvidia.com/gpu` | 등록할 자원 이름 |
| `KETI_VGPU_UNITS` | `10` | GPU 하나를 등록할 가상 단위 수 |
| `KETI_HEALTH_INTERVAL` | `10` | 상태 점검 주기(초) |
| `KETI_PROC_GPUS` | `/proc/driver/nvidia/gpus` | GPU 정보를 읽을 경로 |
| `KETI_DEV_ROOT` | `/dev` | 장치 노드 경로 |

`nvidia.com/gpu`는 NVIDIA 공식 device plugin과 같은 이름입니다. 한 노드에서는 둘 중 하나만 켭니다.

## 사용 예

```yaml
resources:
  limits:
    nvidia.com/gpu: 1
```
