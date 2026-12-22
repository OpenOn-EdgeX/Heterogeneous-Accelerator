# keti-npu-plugin

노드의 NPU를 찾아 Kubernetes 자원 `keti.io/npu`로 등록하는 device plugin입니다. 장치 단위로 등록하며, PE 단위 분할은 [KETRIS](https://github.com/OpenOn-EdgeX/KETRIS)가 맡습니다.

## 동작

| 단계 | 내용 |
|---|---|
| 탐지 | FuriosaAI Warboy는 `/dev/npu<N>*`, RNGD는 `/dev/rngd/npu<N>mgmt`가 있으면 장치 1기로 잡습니다. 실제 장치를 못 찾으면 `NPU_DEVICE_COUNT`개의 가상 장치를 만듭니다. |
| 등록 | 장치마다 하나씩 `keti.io/npu`로 등록합니다. 이름은 Warboy `npu-<N>`, RNGD `rngd-<N>`, 가상 장치 `npu-<N>`입니다. |
| 할당 | 할당된 NPU에 속한 장치 노드를 모두 넘깁니다. Warboy는 `/dev/npu<N>`, `npu<N>_mgmt`, `npu<N>pe*`, `npu<N>ch*` 등이고, RNGD는 `/dev/rngd/npu<N>` 아래 `mgmt`, `bar*`, `dmar`, `p2pmem`, `ch*`, `pe*` 등입니다. |

할당 때 컨테이너에 넣는 환경 변수:

| 변수 | 내용 |
|---|---|
| `KETI_NPU_DEVICE_IDS` | 할당된 장치 이름 |
| `NPU_VISIBLE_DEVICES` | 할당된 NPU 번호 |
| `KETI_NPU_MODELS` | 할당된 장치 모델 (Warboy, RNGD) |

## 디렉터리 구조

```
keti-npu-plugin/
├── cmd/main.py                 # 진입점
├── pkg/
│   ├── config/                 # 환경 변수 설정
│   ├── device_plugin/          # kubelet gRPC 서버 (proto/api.proto)
│   └── npu/                    # 장치 탐지·상태 관리
├── config/config.yaml
├── deploy/daemonset.yaml       # namespace edge-system
├── scripts/
│   ├── 1_build.sh              # 이미지 빌드 후 레지스트리로 push
│   ├── 2_deploy.sh             # DaemonSet 배포
│   ├── 3_debug.sh
│   └── test/workloads/npu-test.yaml
├── Dockerfile
└── requirements.txt
```

gRPC 코드(`api_pb2*.py`)는 이미지 빌드 때 `proto/api.proto`에서 만듭니다.

## 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `KETI_RESOURCE_NAME` | `keti.io/npu` | 등록할 자원 이름 |
| `NPU_DEVICE_COUNT` | `1` | 실제 장치를 못 찾았을 때 만드는 가상 장치 수 |
| `KETI_DEV_ROOT` | `/dev` | Warboy 장치 노드 경로 |
| `KETI_RNGD_ROOT` | `/dev/rngd` | RNGD 장치 노드 경로 |
| `KETI_DEFAULT_MEMORY_MB` | `16384` | 장치당 기본 메모리(MB) |
| `EDGECORE_METASERVER` | `http://127.0.0.1:10550` | KubeEdge MetaServer 주소 |
| `KETI_LOG_LEVEL` | `INFO` | 로그 수준 |

`keti.io/npu`는 KETRIS의 Warboy PE 플러그인과 같은 이름입니다. 한 노드에서는 둘 중 하나만 켭니다.

## 사용 예

```yaml
resources:
  limits:
    keti.io/npu: 1
```
