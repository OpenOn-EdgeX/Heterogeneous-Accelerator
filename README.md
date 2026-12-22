# Heterogeneous-Accelerator

엣지 노드의 이종 가속기(GPU·NPU·CSD 등)를 찾아내고, GPU·NPU를 Kubernetes 자원으로 등록하는 저장소입니다.

이 저장소는 **장치 탐지와 가상 단위 등록**까지만 맡습니다. GPU·NPU를 실제로 나눠 쓰는 분할(SM·시간 분할, PE 분할, MIG 공유)은 [KETRIS](https://github.com/OpenOn-EdgeX/KETRIS)가 맡고, 자원을 얼마나 줄지는 [AI-Resource-Scheduler](https://github.com/OpenOn-EdgeX/AI-Resource-Scheduler)가 정합니다.

## 구성

```
Heterogeneous-Accelerator/
├── keti-gpu-plugin/     # GPU 탐지·가상 단위 등록 (nvidia.com/gpu)
├── keti-npu-plugin/     # NPU 탐지·장치 등록 (keti.io/npu)
└── device-discovery/    # 이종 장치 자동 탐지·정보 수집 (MQTT, oneM2M 형식)
```

| 모듈 | 하는 일 |
|---|---|
| [keti-gpu-plugin](keti-gpu-plugin/README.md) | 노드의 NVIDIA GPU를 찾아 GPU마다 가상 단위(기본 10개)로 kubelet에 등록합니다. 할당되면 해당 GPU의 장치 노드와 UUID를 컨테이너에 넘깁니다. |
| [keti-npu-plugin](keti-npu-plugin/README.md) | FuriosaAI Warboy·RNGD를 찾아 장치 단위로 등록합니다. 할당되면 그 NPU의 장치 노드를 모두 넘깁니다. |
| [device-discovery](device-discovery/README.md) | 장치에서 도는 에이전트가 자기 하드웨어(GPU·NPU·CSD·카메라)를 읽어 레지스트리에 등록하고, 레지스트리는 연결·끊김·만료를 판정합니다. |

공통 장치 인터페이스(device abstraction)는 계획 중입니다.

## 다른 저장소와의 역할 구분

| 기능 | Heterogeneous-Accelerator | KETRIS | AI-Resource-Scheduler |
|---|:---:|:---:|:---:|
| 물리 장치 탐지·하드웨어 정보 수집 | ✓ | | |
| GPU·NPU 가상 단위 등록 | ✓ | | |
| 분할 자원 등록 (GPU LSU·NPU PE) | | ✓ | |
| GPU 시공간 분할, NPU 분할·제어, MIG 내부 공유 | | ✓ | |
| 강화학습 기반 할당량 결정, 자원 풀 관리, 작업 승인·보류 | | | ✓ |

## 함께 켤 때 주의

- `keti-gpu-plugin`은 `nvidia.com/gpu`로 등록합니다. NVIDIA 공식 device plugin과 이름이 같으므로 한 노드에서는 둘 중 하나만 켭니다.
- `keti-npu-plugin`은 `keti.io/npu`로 등록합니다. KETRIS의 Warboy PE 플러그인과 이름이 같으므로 한 노드에서는 둘 중 하나만 켭니다. (KETRIS의 RNGD 플러그인은 `keti.re.kr/npu-pe`를 씁니다.)

## 빠른 시작

```bash
# GPU
cd keti-gpu-plugin
./scripts/1_build.sh        # 이미지 빌드 후 레지스트리로 push
./scripts/2_deploy.sh       # edge-system 에 DaemonSet 배포
kubectl apply -f scripts/test/gpu-unit-test.yaml

# NPU
cd ../keti-npu-plugin
./scripts/1_build.sh
./scripts/2_deploy.sh
kubectl apply -f scripts/test/workloads/npu-test.yaml

# 장치 탐지
cd ../device-discovery
cat README.md               # 브로커 설정, 에이전트 설치·실행 순서
```

## 라이선스

[Apache License 2.0](LICENSE)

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
