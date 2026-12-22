# 디바이스 디스커버링 — M2M 장치 자동 탐지·식별·등록

2차년도 모듈 7의 두 항목을 구현했습니다.

- **M2M 환경 온디바이스 자동 탐지 및 식별:** 장치가 자기 하드웨어를 직접 읽어 등록합니다. 레지스트리는 연결·끊김·만료를 스스로 판정합니다.
- **표준화된 메시지 프로토콜 기반 온디바이스 연결 구조:** 전송은 MQTT 3.1.1입니다. 토픽과 메시지는 oneM2M MQTT 바인딩(TS-0010)과 요청·응답 형식(TS-0004)을 따릅니다.

2026-11-11에 GPU·NPU 호스트와 CSD 2대(Newport node1·node2)로 실제 확인했습니다.

## 구성

```
 CSD node1           CSD node2           GPU·NPU 호스트
 agent csd-01        agent csd-02        agent (이 호스트)
      │                   │                    │
      │ MQTT              │ MQTT               │ MQTT
      │ $CSD1_BROKER      │ $CSD2_BROKER       │ 127.0.0.1
      └───────────────────┴──────────┬─────────┘
                                     ▼
                          mosquitto :18886 (인증·ACL)
                                     │
                          registry (m2m_discovery.service)
                                     │ HTTP :18092
                                     ▼
                  콘솔 '디바이스' 탭 · 스트림 브리지 --registry-url
```

- **에이전트** (`m2m_discovery/agent.py`): 표준 라이브러리만 씁니다. CSD처럼 Python 3.8만 있는 장치에서도 그대로 돕니다(paho·mosquitto 도구 불필요).
- **레지스트리** (`registry.py`, `service.py`): 등록 요청을 검사해 장치표를 유지하고, 읽기 전용 HTTP API를 엽니다.
- **브로커**: 익명 접속을 막고 장치마다 로그인을 둡니다. ACL로 각 장치가 자기 ID의 토픽에만 쓰게 합니다(`broker.py`). 그래서 토픽 경로에 든 ID가 곧 보낸 장치의 신원입니다.

## 메시지

| 방향 | 토픽 | 내용 |
|---|---|---|
| 장치 → 레지스트리 | `/oneM2M/reg_req/<장치ID>/keti-edge-cse/json` | 등록: `op=1`(CREATE) `ty=2`(AE) |
| 레지스트리 → 장치 | `/oneM2M/reg_resp/<장치ID>/keti-edge-cse/json` | `rsc=2001` + 데이터 토픽 안내 |
| 장치 → 레지스트리 | `/oneM2M/req/<장치ID>/keti-edge-cse/json` | 수명 갱신 `op=3`, 해제 `op=4`, 조회 `op=2` |
| 레지스트리 → 장치 | `/oneM2M/resp/<장치ID>/keti-edge-cse/json` | `rsc=2004 / 2002 / 2000`, 오류 `4000 / 4004 / 4103 / 4105` |
| 장치·브로커 → 모두 | `keti/presence/<장치ID>` (retained) | 연결 시 `online`. 끊기면 브로커가 Last Will로 `offline` |
| 레지스트리 → 모든 장치 | `keti/discovery/probe` | "다시 등록하라" (레지스트리 시작 시) |
| 장치 → 수집 | `m2m/images/<장치ID>` | 데이터 토픽 (기존 스트림 브리지) |

등록 요청 본문 예시입니다(CSD node1이 실제로 보낸 것에서 일부 생략).

```json
{"op": 1, "to": "keti-edge-cse", "fr": "csd-01", "rqi": "…", "ty": 2, "rvi": "3",
 "pc": {
   "m2m:ae":  {"rn": "csd-01", "api": "Ncsd.keti.re.kr", "rr": false, "srv": ["3"],
               "poa": ["mqtt://<csd-01 주소>"], "lbl": ["dty:csd", "arch:aarch64"], "et": "20261111T070453"},
   "m2m:dvi": {"dlb": "hw-1503a5a170f9fb650cb0", "man": "NGDSystems", "mod": "Newport (rev Prototype)",
               "dty": "csd", "dvnm": "node1", "osv": "Ubuntu 20.04.2 LTS", "swv": "4.14.1_newport_0.1+"},
   "keti:cap": {"arch": "aarch64", "cpu": {"model": "ARM implementer 0x41 part 0xd03", "cores": 4},
                "memory_mb": 5968, "gpus": [], "npus": [],
                "storage": [{"name": "ngd-blk", "size_gb": 6401.3}], "cameras": []}}}
```

### 장치가 스스로 읽는 값 (`inventory.py`)

| 값 | 읽는 곳 |
|---|---|
| 하드웨어 식별자 `dlb` | `/etc/machine-id`(없으면 DMI UUID, 그것도 없으면 MAC)를 SHA-256으로 줄인 값. 원래 값은 보내지 않습니다 |
| 제조사·모델 | DMI(`/sys/class/dmi/id`), ARM 보드는 device tree |
| CPU·메모리 | `/proc/cpuinfo`, `/proc/meminfo` |
| GPU | `nvidia-smi` |
| NPU | PCI 클래스 0x12(처리 가속기) |
| 저장장치 | `/sys/block` (loop·nbd 등 제외) |
| 카메라 | `/sys/class/video4linux` |
| 종류 `dty` | NGD 플래시(`ngd-*`)가 있으면 `csd`, GPU·NPU가 있으면 `accelerator-server`, 카메라만 있으면 `camera`, 나머지는 `edge-node` |

### 상태 규칙 (`registry.py`)

| 상태 | 언제 |
|---|---|
| `online` | 등록·재등록·갱신 직후, 또는 `online` 상태 토픽 |
| `offline` | 상태 토픽 `offline` — 정상 종료 시 장치가, 전원 차단·응답 없음은 브로커가 Last Will로 보냄 |
| `expired` | 수명(`et`)이 지남. 장치는 수명의 1/3마다 갱신하므로 갱신을 두 번 연속 놓쳐야 만료됩니다 |
| `deregistered` | 장치가 DELETE를 보냄. 늦게 도착한 `online` 상태로는 되살아나지 않습니다 |
| `unknown` | 레지스트리 재시작 직후 상태 토픽을 받기 전 |

- **수명 상한:** 장치가 요청한 수명은 레지스트리 상한(기본 3600초)으로 잘립니다.
- **ID 충돌:** 같은 장치 ID인데 하드웨어 식별자가 다르고 기존 등록이 살아 있으면 `4105`(충돌)로 거부합니다. 기존 등록이 만료되거나 해제된 뒤에는 새 하드웨어로 옮길 수 있습니다.
- **시계가 틀린 장치:** 수명을 과거로 보내면 거부 응답에 레지스트리 시각(`keti:now`)이 담깁니다. 장치는 그 차이를 반영해 최대 두 번 다시 시도합니다.

## 실행

```bash
cd device-discovery
export CSD1_SSH=<csd-01 ssh 대상> CSD1_BROKER=<csd-01이 보는 브로커 주소>
export CSD2_SSH=<csd-02 ssh 대상> CSD2_BROKER=<csd-02가 보는 브로커 주소>
ADDRESSES="127.0.0.1 $CSD1_BROKER $CSD2_BROKER" DEVICES="$(hostname -s) csd-01 csd-02" \
  scripts/setup_broker.sh          # 처음 한 번: /etc/keti-discovery 설정, run/secrets/ 장치별 비밀번호
scripts/run.sh                     # 브로커 + 레지스트리 + 이 호스트 에이전트 (떠 있으면 그대로)
scripts/install_agent.sh csd-01 "$CSD1_SSH" "$CSD1_BROKER"   # CSD에 복사·기동 (/opt/keti-discovery)
scripts/install_agent.sh csd-02 "$CSD2_SSH" "$CSD2_BROKER"
scripts/run.sh status              # 프로세스와 등록 장치
curl -s 127.0.0.1:18092/api/v1/devices      # 장치표, /api/v1/devices/<id>, /api/v1/events
```

- **장치 추가:** `DEVICES="... 새ID" scripts/setup_broker.sh`로 로그인을 만들고 브로커를 다시 띄운 뒤 `install_agent.sh`를 실행합니다.
- **장치에 올리지 않고 보기:** `python3 -m m2m_discovery.agent --host x --device x --print-inventory`로 그 장치가 무엇을 보고할지 확인합니다.
- **재부팅 시:** 콘솔과 마찬가지로 상주 서비스로 등록하지 않았습니다. GPU·NPU 호스트 재부팅 뒤 `scripts/run.sh`, CSD 재부팅 뒤 `install_agent.sh`를 다시 실행합니다.
- **장애 재현:** `scripts/stop_agent.sh <ID> <대상>`. 기본은 정상 종료이고, `KILL=1`은 전원 차단, `PAUSE=1`/`RESUME=1`은 응답 없음과 재개입니다.

연결된 곳:

- **콘솔:** 실행 콘솔의 '디바이스' 탭(3초마다 조회). '데이터 연결' 표에도 레지스트리 수신 상태가 나옵니다.
- **스트림 브리지:** `python -m m2m_stream.bridge --registry-url http://127.0.0.1:18092`로 띄우면 레지스트리에 `online`인 장치의 프레임만 받습니다. 레지스트리를 못 부르면 받지 않습니다. 옵션을 주지 않으면 예전과 같습니다.

## 확인 결과 (2026-11-11)

`python3 scripts/verify_testbed.py --evidence <새 폴더>`가 아래를 차례로 실행하고 기록합니다. 시간은 신호를 보내기 직전부터 레지스트리 API에 반영될 때까지(0.2초 간격 조회)입니다.

| 시나리오 | 결과 |
|---|---|
| 처음 상태 | 3대 모두 `online`. 각 장치가 직접 읽은 값으로 종류가 구분됨(CSD 2, 가속기 서버 1: RTX PRO 6000, FuriosaAI NPU) |
| csd-02 전원 차단 (SIGKILL) | 0.3초 만에 `offline` (Last Will). ssh로 신호를 보내는 시간 포함 |
| csd-01 응답 없음 (SIGSTOP) | 17.1초 만에 `offline` (keepalive 10초 × 1.5 + 조회 간격) |
| csd-01 재개 (SIGCONT) | 1.3초 만에 재접속·재등록, `online` |
| 호스트 에이전트 정상 종료 (SIGTERM) | 0.4초 만에 `deregistered` |
| 레지스트리 재시작 | 저장된 장치표를 불러오고, 재탐색 요청에 3대 모두 재등록 |
| 잘못된 비밀번호 / 익명 접속 (csd-02에서) | 둘 다 브로커가 거부 (`not authorized`) |
| csd-02가 csd-01로 등록 시도 | csd-01 토픽 쓰기는 ACL이 버려 응답 없음. 자기 토픽에 csd-01이라고 쓴 요청은 `4000`으로 거부. csd-01 등록은 그대로 |
| csd-02가 csd-01의 응답·상태 토픽 구독 | mosquitto 2.0.11은 구독 응답을 성공으로 돌려주지만, csd-01 재시작 동안 오간 메시지는 하나도 전달되지 않음 |
| 상태 위조 (`keti/presence/csd-01`에 `offline`) | ACL이 버림. csd-01은 계속 `online` |

- 그 전에 csd-01은 04:36부터 07:01까지 약 2시간 25분 동안 20초마다 끊김 없이 수명을 갱신했습니다(`/opt/keti-discovery/agent.log`).
- `device-discovery-run01-quoting-error`는 첫 실행본입니다. 보안 확인 단계가 원격 코드의 따옴표 처리 오류로 실행되지 않았고, 감지 시간도 ssh 왕복 뒤부터 쟀습니다. 그래서 run02를 근거로 씁니다.

시험: `python3 -m unittest discover -s tests -t .` — 24건입니다. 그중 10건은 실제 mosquitto를 띄워 인증, ACL, Last Will, 갱신·만료, 시계 보정, 재탐색, HTTP API를 TCP로 확인합니다.

## 표준과 다른 점

oneM2M 인증 구현이 아닙니다. 토픽 구조, 요청·응답 형식, 자원·속성 이름을 oneM2M에 맞춰, 나중에 표준 CSE(예: ACME, Mobius)로 옮길 때 메시지를 그대로 쓸 수 있게 하는 것이 목적입니다.

- 자원 트리가 없습니다. 레지스트리가 다루는 자원은 AE 하나뿐입니다. `m2m:dvi`(deviceInfo)는 표준에서 `<node>` 아래의 관리 객체인데, 여기서는 등록 요청에 함께 싣습니다.
- `keti:cap`(하드웨어 구성), `keti:link`(데이터 토픽 안내), `keti:now`(레지스트리 시각)는 우리가 정한 필드입니다.
- 상태 토픽 `keti/presence/*`와 재탐색 토픽 `keti/discovery/probe`는 MQTT 관례(retained + Last Will)로, oneM2M에는 없습니다.
- 장치 인증은 MQTT 로그인과 브로커 ACL입니다. oneM2M 보안(TS-0003, ACP)과 TLS는 적용하지 않았습니다.

## 한계

- **전송 보안:** TLS가 없어 비밀번호가 평문으로 갑니다. CSD 구간은 호스트–CSD 전용 tap 링크이고 호스트 구간은 loopback이지만, 외부 장치를 붙이려면 TLS가 먼저입니다.
- **수동 프로비저닝:** 장치를 등록하려면 브로커 로그인을 미리 만들어야 합니다. 처음 보는 장치가 스스로 자격을 얻는 절차(부트스트랩)는 없습니다.
- **접속 주소 의존:** 탐지는 장치가 브로커 주소를 알고 접속해야 시작됩니다. 네트워크를 훑어 장치를 찾는 방식(mDNS 등)이 아닙니다.
- **실제 카메라 미확인:** 카메라 종류 판정은 시험(가짜 `/sys`)으로만 확인했습니다. 실제 카메라 장치에 올려 본 적은 없습니다.
- **브리지 연동 범위:** 실제 레지스트리로 받기·거부 판정만 확인했습니다. 등록된 장치가 실제로 프레임을 보내 전처리까지 가는 전체 흐름은 돌려 보지 않았습니다.
- **상주 서비스 아님:** 레지스트리와 브로커가 상주 서비스가 아니어서 재부팅하면 다시 띄워야 합니다.

## 파일

| 파일 | 내용 |
|---|---|
| `m2m_discovery/protocol.py` | 토픽, 요청·응답 생성, 등록 검사 |
| `m2m_discovery/registry.py` | 장치표 상태 기계 (네트워크 없이 시험 가능) |
| `m2m_discovery/service.py` | 레지스트리 서비스: MQTT 수신 + HTTP API |
| `m2m_discovery/agent.py` | 장치 에이전트 |
| `m2m_discovery/inventory.py` | 장치 하드웨어 읽기 |
| `m2m_discovery/mqtt_min.py` | 표준 라이브러리 MQTT 3.1.1 클라이언트 (QoS 0/1, retain, Last Will, 로그인) |
| `m2m_discovery/broker.py` | mosquitto 설정·ACL·비밀번호 생성 |
| `scripts/` | `setup_broker.sh`, `run.sh`, `install_agent.sh`, `stop_agent.sh`, `verify_testbed.py` |
| `tests/` | 레지스트리 11, 인벤토리 3, 실제 브로커 10 |
