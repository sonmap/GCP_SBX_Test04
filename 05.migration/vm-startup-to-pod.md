# 기존 VM Sandbox → GKE Pod 적용 포인트

기준 2026-12-04 · 대상: 기존 Sandbox VM 의 startup-script (약 570줄) · 비교 대상: GCP_SBX_Test04 (커밋 3ef46c9 기준)

- 기존 VM 방식은 과제 VM 1대에서 startup-script 가 Jupyter 컨테이너를 띄우고 접속을 연결함
- 이 문서는 그 스크립트가 하는 일을 항목별로 나누고, GKE Pod 로 옮길 때 적용해야 할 포인트와 Test04 의 현재 상태를 정리함
- 상태 표기: 구현 (가능) · 일부 (현 구성 일부 · 추가 가능) · 미구현 (가능) · 결정 필요 (구현 가능) · 해당 없음 (가능)
- 우선순위: 🔴 필수 (안 하면 동작 안 함 · 데이터나 환경 유실) · 🟠 권장 (운영 · 보안상 필요) · ⚪ 불필요 (GKE 에서는 할 일이 없음)

## 1. 기존 VM 방식 — Jupyter 연결 (startup-script 기준)

```mermaid
flowchart TB
  classDef user fill:#fff4d6,stroke:#c98a00,color:#222
  classDef vm fill:#fdecea,stroke:#c0392b,color:#222
  classDef ext fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef ar fill:#f3ecff,stroke:#6b3fb5,color:#222

  U["과제원 브라우저"]:::user
  OKTA["Okta<br/>lguplus.okta.com:443"]:::ext
  LDAP["LDAP · SSO 서버<br/>172.31.94.24 (호스트 이름 미확인)"]:::ext
  GCS[("GCS bucket-prod-edge-sbx-script<br/>c2d · deeplearning · okta · querypie 스크립트")]:::ar
  AR[("AR dlk/lguplus-deeplearning<br/>2.3 · 2.3-과제코드")]:::ar

  subgraph VM["과제 VM (호스트 이름 → 과제코드)"]
    direction TB
    SS["startup-script (부팅 시)<br/>① 계정 · 패스워드 잠금 · nologin<br/>② ops agent · QueryPie SSH CA"]:::vm
    subgraph DOCKER["docker"]
      J["Jupyter 컨테이너<br/>lguplus-deeplearning:2.3-과제코드<br/>포트 8081 · --gpus all (GPU VM)"]:::vm
    end
    H[("VM 디스크<br/>/home/jupyter")]:::vm
    CRON["cron (매시)<br/>cron_syncUser.sh"]:::vm
    SD["docker 종료 시<br/>docker_shutdown.sh → docker commit"]:::vm
    SS -- "③ docker run<br/>-p 8081 · -e DLK_SBX_IP/PORT<br/>-e DLK_SSO_IP/PORT · --add-host LDAP" --> J
    J --- H
    J --> SD
  end

  U -- "VM IP:8081 접속" --> J
  J -- "로그인" --> OKTA
  J -- "사용자 조회" --> LDAP
  CRON -- "허용 사용자 동기화" --> J
  GCS -- "스크립트 받기" --> SS
  AR -- "④ pull (없으면 2.3)" --> J
  SD -- "⑤ 다음 부팅 때 push<br/>(층 많으면 needs-merge → merged)" --> AR
```

| 순서 | 스크립트 내용 | 역할 |
|---|---|---|
| 1 | 호스트 이름에서 과제코드(SBXCD) 추출 (예외: 특정 IP → `rshi-gpu`, `mvno` 는 다른 위치) | 어느 과제 VM 인지 판단 |
| 2 | 계정 생성 (tomcat · airflow) · docker 그룹 · 패스워드 잠금 · root 만료 해제 · nologin | VM OS 계정 관리 |
| 3 | `lguplus-deeplearning:2.3-과제코드` pull (없으면 `2.3` 을 받아 과제 태그로) | 과제별 Jupyter 이미지 |
| 4 | `docker run --restart always -p 8081:8081 -v /home/jupyter:/home/jupyter --log-driver=gcplogs --add-host LDAP` | Jupyter 실행 · 데이터는 VM 디스크 |
| 5 | `-e DLK_SBX_IP=VM IP -e DLK_SBX_PORT=8081 -e DLK_SSO_IP=lguplus.okta.com -e DLK_SSO_PORT=443` | 접속 주소 · Okta 로그인 설정 |
| 6 | GPU 가 있으면 `--gpus all` | GPU 과제 |
| 7 | docker.service 의 ExecStop 에 `docker_shutdown.sh` (docker commit) 등록 · MTU 1460 | 종료 때 컨테이너 상태를 이미지로 저장 |
| 8 | 부팅 때 `docker push 2.3-과제코드` · 층 100개 이상 또는 디스크 80% 이상이면 `-needs-merge` 태그 · `-merged` 가 있으면 교체 | 과제 환경을 AR 에 누적 보관 |
| 9 | `set_docker_account.sh` · `okta_change_setting.sh` · `cron_syncUser.sh` (매시) | docker 계정 · Okta 설정 · 사용자 동기화 |
| 10 | 컨테이너 안: gcloud 392 미만이면 업그레이드 · NVIDIA apt 키 · gcsfuse 설치 · R sudo 권한 · input 그룹 정리 · `/opt/conda/dlk/site-packages` (777) · Python 3.11 빌드용 apt 패키지 | 컨테이너 환경 보정 (commit 으로 이미지에 남음) |
| 11 | ops agent (syslog 수집) · QueryPie SSH CA 키 설치 | 운영 로그 · 운영자 접속 |

## 2. 같은 연결의 GKE Pod 방식 (Test04)

```mermaid
flowchart TB
  classDef user fill:#fff4d6,stroke:#c98a00,color:#222
  classDef gke fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef ext fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef ar fill:#f3ecff,stroke:#6b3fb5,color:#222
  classDef todo fill:#f2f2f2,stroke:#999,color:#555,stroke-dasharray:4 3

  U["과제원 브라우저"]:::user
  ALB["공유 내부 ALB<br/>sbx.sonmap.net/영역/과제/"]:::gke
  OKTA["Okta (Secret Manager 설정)"]:::ext
  LDAP["LDAP (hostAliases)<br/>workload.host_aliases"]:::ext
  AR[("AR 이미지<br/>이전: 2.3-과제코드 digest<br/>이후: 이미지 만들기")]:::ar
  P[("포탈 → 요청 JSON<br/>identity.members")]:::user

  subgraph NS["GKE Namespace sbx-영역-과제"]
    direction TB
    POD["Pod: JupyterHub + 노트북<br/>hub_port (8081 지정 가능) · workload.gpu"]:::gke
    PV[("PV /home/jupyter<br/>기존 VM 디스크 연결<br/>+ pip site-packages")]:::gke
    POD --- PV
  end

  U --> ALB --> POD
  POD -- "로그인" --> OKTA
  POD -.-> LDAP
  AR -- "image pull" --> POD
  P -- "허용 사용자 (Okta 그룹 자동 동기화는 미구현)" --> POD
```

| 기존 VM | GKE Pod |
|---|---|
| VM 1대 = 과제 1개 | Namespace 1개 = 과제 1개 · Pod 안에 JupyterHub |
| `VM IP:8081` | 공유 내부 ALB 경로 `https://sbx.sonmap.net/영역/과제/` |
| `docker run -p 8081` | Pod 컨테이너 `hub_port` + Service(NEG) + ALB 백엔드 |
| VM 디스크 `/home/jupyter` | PV (이전 때 기존 디스크를 그대로 연결) |
| Okta 환경 변수 + `okta_change_setting.sh` | JupyterHub Okta 설정 (client id · secret 은 Secret Manager) |
| `cron_syncUser.sh` | 요청 JSON `identity.members` + 로그인 때 포탈 구성원 API 확인 |
| LDAP `--add-host` | Pod `hostAliases` (`workload.host_aliases`) |
| `--gpus all` | `workload.gpu` |
| VM 부팅 · 종료 | Pod 시작 · 종료 (replicas, 수 초) |
| `docker commit` 으로 환경 보존 | PV (홈 · pip 칸 · 노트북 `pip install`) 만 보존 · 그 외는 이미지 만들기로 고정 |

## 3. 적용 포인트

### A. 과제 환경 보존 (가장 중요)

VM 은 컨테이너 안에서 바뀐 모든 것을 종료 때 `docker commit` 으로 `2.3-과제코드` 이미지에 저장함. Pod 는 재시작하면 컨테이너가 이미지 상태로 돌아감. 이 차이가 이전의 핵심 위험임.

| # | 포인트 | VM 에서 | Pod 에서 해야 할 일 | 상태 |
|---|---|---|---|---|
| A1 🔴 | 과제별 이미지를 Pod 이미지로 사용 | `lguplus-deeplearning:2.3-과제코드` (없으면 `2.3`) | 요청 JSON `image` 에 그 과제의 `2.3-과제코드` digest 지정. 기본 `2.3` 을 쓰면 과제원이 설치한 apt · conda · R · gcloud 업그레이드가 사라짐 | 구현 (가능) · `migrate-task.sh --task-code` · `00_precheck.py image` 가 `2.3-과제코드` digest 를 찾아 고정 |
| A2 🔴 | 마지막 상태가 AR 에 올라갔는지 확인 | 종료 때 commit 만 하고 push 는 다음 부팅 때 함 | 이전 직전에 VM 을 1번 기동해 push 완료를 확인하거나 VM 에서 직접 `docker push`. 안 하면 마지막 사용 기간의 변경이 빠짐 | 구현 (가능) · `00_precheck.py` A2 (이미지 시각 ↔ VM 기동 · 중지 시각) |
| A3 🔴 | 층 정리 대기 이미지 | 층 100개 이상 또는 디스크 80% 이상이면 `-needs-merge` → 정리 후 `-merged` | `-needs-merge` 과제는 정리 후 이전. `-merged` 가 남아 있으면 그것이 최신 | 구현 (가능) · `00_precheck.py` (`-merged` 우선 · `-needs-merge` 만 있으면 중단) |
| A4 🔴 | 이전 후 사용자가 직접 설치한 패키지 | `/opt/conda/dlk/site-packages` (777) 나 apt 로 설치 → commit 으로 보존 | 재시작 때 사라짐 (결정: 데이터 디스크만 유지 · commit 없음). ① pip 는 포탈 pip 칸 (PV 에 설치) ② 노트북 직접 `pip install` 결과가 남도록 PV 경로로 ③ `/opt/conda/dlk/site-packages` 를 PV 로 연결 ④ apt · conda · 컴파일러는 이미지 만들기로 고정 | 구현 (가능) · ① pip 칸 ② `workload.notebook_pip` ③ `workload.shared_site_packages` (처음 한 번 이미지 내용 복사 · 777) ④ 이미지 만들기 (VM 호환 작업) |
| A5 🟠 | 과제원 안내 | "설치하면 유지됨" 에 익숙함 | "홈 폴더와 pip 칸만 유지, 나머지는 이미지 만들기" 공지 | 결정 필요 (구현 가능) |

### B. 데이터 디스크 (`/home/jupyter`)

| # | 포인트 | VM 에서 | Pod 에서 해야 할 일 | 상태 |
|---|---|---|---|---|
| B1 🔴 | `/home/jupyter` 가 어느 디스크에 있는지 | `-v /home/jupyter:/home/jupyter` (VM 경로) | 이전 도구는 부팅 디스크가 아닌 첫 데이터 디스크를 가져감. `/home/jupyter` 가 부팅 디스크에 있으면 데이터가 빠짐 → VM 마다 `df /home/jupyter` 로 확인 | 구현 (가능) · `00_precheck.py --ssh` 또는 `--guest-output` (부팅 디스크면 FAIL) |
| B2 🔴 | 디스크 안의 폴더 구조 | 데이터 디스크가 `/home/jupyter` 에 바로 붙는지, 다른 경로에 붙고 하위만 쓰는지 | Pod 는 디스크 최상위를 `/home/jupyter` 에 붙임. 하위 폴더만 써야 하면 `subPath` 필요 | 일부 · 감지는 `00_precheck.py` · `subPath` 는 해당 시 미구현 (가능) |
| B3 🟠 | 파일 소유자 (UID) | VM 사용자 계정 UID | Hub 설정이 로그인 때 홈 폴더의 기존 UID 로 계정을 다시 만듦 → 권한 유지 | 구현 (MANAGED 설정) |
| B4 🟠 | 디스크 존과 GPU | VM 존 = 디스크 존 | 스냅샷으로 같은 존에 디스크 생성. GPU 는 그 존에서 제공되는 것만 (a: L4 / b: L4 · T4 · A100 / c: T4 · H100) | 구현 (존 표시 · 검사) |
| B5 ⚪ | 디스크 정리 (overlay2 tmp · prune) | 부팅마다 docker 정리 | 노드는 Google 이 관리 | 해당 없음 (가능) |

### C. Jupyter 접속 · 로그인

| # | 포인트 | VM 에서 | Pod 에서 해야 할 일 | 상태 |
|---|---|---|---|---|
| C1 🔴 | 접속 주소 | `VM IP:8081` · `DLK_SBX_IP/PORT` | ALB 경로 `https://…/영역/과제/`. Hub `base_url` · 콜백 주소가 이 경로여야 함 → MANAGED 설정이 자동 지정 | 구현 |
| C2 🔴 | 이미지 안 Hub 설정과 플랫폼 설정 대조 | 이미지 안 `jupyterhub_config.py` + `okta_change_setting.sh` 가 수정 | 플랫폼 설정 (`jupyterhub_config.py.tftpl`) 은 VM 설정 구조를 재현한 참고 템플릿 → 실제 이미지 안 파일과 한 번 대조 (스포너 · 사용자 생성 · 관리자 · 경로) | 결정 필요 (구현 가능) · `okta_change_setting.sh` 내용 필요 |
| C3 🔴 | 포트 8081 | `-p 8081:8081` | 요청 JSON `hub_port: 8081` | 구현 |
| C4 🔴 | Okta 로그인 | `DLK_SSO_IP=lguplus.okta.com` · 443 | Hub OAuth 설정 (client id · secret 은 Secret Manager) | 구현 (시험 중에는 꺼 둠) |
| C5 🔴 | Okta 로 나가는 경로 (폐쇄망) | VM 경로로 `lguplus.okta.com:443` 에 나감 | Pod (GKE 서브넷) 에서도 Okta 에 나가는 경로 필요 (NAT · 프록시 · 허용 목록). 없으면 로그인 불가 → VPC 팀 요청 | 결정 필요 (구현 가능) |
| C6 🟠 | 허용 사용자 동기화 | `cron_syncUser.sh` 매시 | ① 요청 JSON `identity.members` ② 로그인 때 포탈 구성원 API (`portal_members_api`) 확인 → cron 대체 | 구현 (API 주소 설정 필요) · `cron_syncUser.sh` 와 대조 필요 |
| C7 🟠 | LDAP 호스트 이름 | `--add-host <호스트 이름 미확인>:172.31.94.24` (원본 확인 전까지 기본값으로 넣지 않음) | Pod `hostAliases` 추가 또는 사내 DNS 로 해결되는지 확인 | 구현 (가능) · `workload.host_aliases` · 포탈 VM 이전 호환 칸 · `00_precheck.py` 가 시작 스크립트에서 제안 |
| C8 🟠 | 환경 변수 `DLK_*` | `docker run -e …` | 이미지 시작 스크립트가 이 값을 쓰면 Pod 에도 전달 | 구현 (가능) · `containers[].env` (MANAGED 면 노트북까지 전달 · 플랫폼 이름은 예약) |
| C9 🟠 | 호스트 이름 의존 | 과제코드 = `hostname` 일부 (예외 IP · `mvno`) | Pod 호스트 이름은 `jupyter-…-랜덤`. 이미지 안 스크립트가 호스트 이름으로 과제코드를 구하면 깨짐 → Pod `hostname` 지정 또는 환경 변수. 예외 과제는 이름 매핑표 필요 | 구현 (가능) · `workload.hostname` · `pods[].hostname` (예외 과제 매핑표는 결정 필요) |

### D. GPU

| # | 포인트 | VM 에서 | Pod 에서 해야 할 일 | 상태 |
|---|---|---|---|---|
| D1 🔴 | GPU 사용 | `nvidia-smi` 가 있으면 `--gpus all` | 요청 JSON `workload.gpu` (모델 · 개수) | 구현 (2026-12-03 L4 시험 성공) |
| D2 🟠 | 드라이버 경로 | VM 에 드라이버 설치 | GKE 가 `/usr/local/nvidia` 제공. CUDA 이미지가 아니면 `LD_LIBRARY_PATH` 필요 | 구현 (가능) · GPU Pod 면 Hub 설정이 노트북 `LD_LIBRARY_PATH` · `PATH` 에 자동 추가 (IMAGE 방식은 `env` 로 지정) |
| D3 🟠 | 드라이버 버전 | VM 별 설치 버전 | GKE 드라이버 580 · CUDA 13.0. 과제 이미지의 CUDA 가 이보다 낮으면 대체로 동작하나 확인 필요 | 결정 필요 (구현 가능) |
| D4 🟠 | GPU VM 과제 | GPU VM 에서 같은 스크립트 | Pod GPU 로 옮길지, `60-gpu-vm` (VM 유지) 으로 갈지 과제별 결정 | 결정 필요 (구현 가능) |

### E. 권한 · Google 연동

| # | 포인트 | VM 에서 | Pod 에서 해야 할 일 | 상태 |
|---|---|---|---|---|
| E1 🔴 | 서비스 계정 권한 | VM 서비스 계정 (메타데이터 서버) 으로 BigQuery · GCS · AR 접근 | Workload Identity 로 과제 노트북 계정 사용. VM 계정 역할 목록과 비교해 빠진 권한 추가 | 구현 (가능) · 40-data 기본 역할 + `00_precheck.py` E1 (프로젝트 역할 · `--deep` 자원 권한 비교, 부여 명령 출력) |
| E2 🔴 | 과제 이미지 읽기 권한 | VM 이 `gcp-prod-edp-edge/dlk` 에서 pull | GKE 노드 계정에 그 저장소 읽기 권한 필요 (사전 점검에서 확인) | 구현 (사전 점검) · 권한 부여는 1차 인프라 작업 |
| E3 🟠 | gcloud 버전 | 부팅마다 392 미만이면 업그레이드 | 과제별 이미지에는 이미 반영. 새 과제는 이미지 만들기에서 `google-cloud-cli` | 구현 |
| E4 🟠 | gcsfuse | 컨테이너 안에 gcsfuse 설치 | Pod 안 gcsfuse 는 FUSE 권한 문제로 Autopilot 에서 동작하지 않음 → GKE Cloud Storage FUSE CSI 드라이버로 과제 버킷을 폴더로 연결 | 구현 (가능) · `workload.gcs_mount` (과제 버킷 · 기본 `/home/jupyter/gcs`) · 실환경 확인 T30 |
| E5 🟠 | conda · apt 외부 저장소 | VM 에서 인터넷 (apt · NVIDIA · conda) 사용 | 폐쇄망 Pod 는 PyPI 만 AR 원격 저장소로 제공 중. conda 채널 · apt 가 필요하면 AR 원격 저장소 추가 | 일부 · PyPI 구현, conda · apt 미구현 (가능) |

### F. 운영 · 보안

| # | 포인트 | VM 에서 | Pod 에서 해야 할 일 | 상태 |
|---|---|---|---|---|
| F1 🟠 | R 의 sudo 권한 | 부팅마다 `sudoers` 에 `/opt/conda/lib/R/bin/R` 추가 | 과제별 이미지에는 반영됨. 새 이미지는 이미지 만들기 sudoers 칸 | 구현 (가능) · `image.sudoers` (visudo 검사) · Autopilot 에서 과제원 sudo 동작은 T26 으로 확인 |
| F2 🟠 | QueryPie 접속 | SSH CA 키 설치 → QueryPie 로 VM 접속 | Pod 에는 SSH 가 없음. 운영자 접근은 `kubectl exec` (QueryPie 의 Kubernetes 연동 여부 확인) 또는 Jupyter 터미널 | 결정 필요 (구현 가능) |
| F3 🟠 | docker · airflow · tomcat 계정 | 운영이관 계정 생성 · `docker` 그룹 추가 | 아래 4절 참고 | 결정 필요 (구현 가능) · 사용 과제 조사 필요 |
| F4 🟠 | 로그 · 감사 | ops agent 가 syslog 수집 · gcplogs | 컨테이너 표준 출력은 Cloud Logging 으로 자동 수집. Jupyter 터미널 명령 기록이 필요하면 별도 설정 | 일부 |
| F5 🟠 | 노드 디스크 (큰 이미지) | VM 부팅 디스크 80% 감시 | 과제별 이미지가 크면 Pod 시작이 느리고 노드 디스크가 부족할 수 있음 → 이미지 크기 조사, 필요 시 노드 부트 디스크를 키우는 ComputeClass | 결정 필요 (구현 가능) |
| F6 ⚪ | 계정 · 패스워드 잠금 · nologin · root 만료 해제 | 사용자 · 운영 계정 관리 | 컨테이너는 SSH 없이 단일 사용자로 실행 | 해당 없음 (가능) |
| F7 ⚪ | `notebooks_mixer_client` 끄기 · c2d 대기 · MTU 1460 · metadata `container` 정리 · input 그룹 정리 | VM · docker 환경 보정 | 해당 없음 (input 그룹 정리는 과제별 이미지에 이미 반영) | 해당 없음 (가능) |
| F8 ⚪ | 시작 · 종료 | VM 시작 · 중지 | Pod 시작 · 종료 (replicas, 수 초) · 예약 시간 | 구현 |

## 4. F3 상세 — docker · airflow · tomcat 계정

### VM 에서 하는 일 (스크립트 근거)

```
# 운영이관 관련 계정 생성
sudo useradd -m -s /bin/bash tomcat
sudo useradd -m -s /bin/bash airflow
# DOCKER group add
sudo usermod -aG docker tomcat
sudo usermod -aG docker airflow
```

- 과제 VM 에 `tomcat` · `airflow` OS 계정을 만들고 `docker` 그룹에 넣음 (패스워드는 잠금)
- `docker` 그룹 = VM 의 docker 데몬을 마음대로 쓸 수 있는 권한 (사실상 root 와 같은 권한)
- 주석이 "운영이관 관련 계정" 이므로, 과제 코드를 운영 배치로 넘기는 과정에서 운영 쪽 도구 (Airflow · 배포 작업) 가 이 계정으로 VM 에 들어와 docker 를 실행할 가능성이 있음
- 스크립트만으로는 실제로 누가 · 어떻게 쓰는지 알 수 없음 → 조사 필요

### Pod 에서 안 되는 이유

| 항목 | VM | GKE Autopilot Pod |
|---|---|---|
| docker 데몬 | VM 마다 있음 | 없음. Pod 안에서 docker 를 돌리려면 특권 (privileged) 컨테이너가 필요한데 Autopilot 은 허용하지 않음 |
| OS 계정으로 접속 | SSH (QueryPie) | SSH 없음. 컨테이너 안 계정은 재시작 때 초기화됨 |
| 외부 도구가 들어와 명령 실행 | SSH 로 접속해 `docker run` | 불가. `kubectl exec` 는 사람 운영용이며 배치 경로로 쓰기 부적합 |

### 쓰임새별 대안

| VM 에서 쓰는 방식 (가정) | Pod 대안 | 비고 |
|---|---|---|
| 계정만 만들고 실제로는 안 씀 | 불필요 · 삭제 | 가장 흔한 경우일 수 있음 → 조사로 확인 |
| Airflow 가 SSH 로 과제 VM 에 들어와 `docker run` 실행 | Airflow 의 KubernetesPodOperator 로 GKE 에 Pod (Job) 실행, 또는 L2 운영 배치 환경으로 이관 | 과제 Sandbox 가 아니라 운영 배치 쪽에서 실행하는 것이 원래 목적에 맞음 |
| tomcat (웹 · 배포 도구) 이 과제 VM 에 파일을 놓거나 컨테이너 실행 | GCS · Filestore 로 파일 전달, 실행은 Cloud Build · GKE Job | 사내 Jenkins 대체 (Cloud Build) 방향과 맞출 수 있음 |
| 과제원이 노트북에서 `docker build` · `docker run` | 포탈 "이미지 만들기" (Cloud Build) 로 대체 · 실행은 불가 | 과제원 안내 필요 |

### 조사 방법 (VM 몇 대 표본)

| 확인 | 명령 (VM 안 · 읽기 전용) | 판단 |
|---|---|---|
| 계정 로그인 이력 | `last tomcat airflow` · `lastlog -u tomcat` | 이력 없음 → 안 쓰는 계정 |
| 계정의 크론 | `sudo crontab -l -u tomcat` · `sudo crontab -l -u airflow` | 등록 작업 확인 |
| 과제 컨테이너 외 docker 사용 | `docker ps -a --format '{{.Image}} {{.Names}}'` | `lguplus-deeplearning` 외 컨테이너가 있으면 사용 중 |
| 홈 디렉터리 | `sudo ls -la /home/tomcat /home/airflow` | 스크립트 · 설정 파일 유무 |
| Airflow DAG 쪽 | 운영 Airflow 에서 과제 VM 호스트 이름 · IP 검색 | 과제 VM 을 원격 실행 대상으로 쓰는지 |

## 5. Test04 에 추가한 것 · 남은 것

| 순위 | 항목 | 관련 포인트 | 상태 |
|---|---|---|---|
| 1 | 이전 도구가 과제별 `2.3-과제코드` 이미지 digest 를 자동 조회 (`-merged` · `-needs-merge` 확인 포함) | A1 · A3 | 구현 (가능) · `00_precheck.py image` · `migrate-task.sh --task-code` |
| 2 | 이전 사전 점검: `/home/jupyter` 디스크 위치 · 마지막 push 여부 · VM 서비스 계정 역할 비교 | A2 · B1 · E1 | 구현 (가능) · `00_precheck.py` |
| 3 | Pod 에 환경 변수 · `hostAliases` · `hostname` 지정 기능 | C7 · C8 · C9 | 구현 (가능) · 요청 JSON · 포탈 · `task_update.py` · `migrate-task.sh` |
| 4 | 노트북 직접 `pip install` 결과를 PV 에 남기기 | A4 | 구현 (가능) · `notebook_pip` (`PIP_USER` · `PYTHONUSERBASE`) |
| 5 | GPU Pod `LD_LIBRARY_PATH` 자동 지정 | D2 | 구현 (가능) |
| 6 | 이미지 만들기 sudoers 단계 | F1 | 구현 (가능) · Autopilot 동작 확인은 T26 |
| 7 | Cloud Storage FUSE CSI | E4 | 구현 (가능) · `workload.gcs_mount` |
| 8 | 디스크 하위 폴더 `subPath` | B2 | 미구현 (가능) · 사전 점검에서 해당 과제가 나오면 |

## 6. 결정 · 확인이 필요한 것

| 항목 | 필요한 자료 · 담당 |
|---|---|
| 이미지 안 Hub 설정 대조 (C2) | `lguplus-deeplearning:2.3` 안 `jupyterhub_config.py` · `okta_change_setting.sh` |
| 사용자 동기화 방식 (C6) | `cron_syncUser.sh` 내용 |
| `set_docker_account.sh` 역할 | 스크립트 내용 |
| Okta 외부 통신 (C5) | VPC 팀 확인 |
| docker · airflow · gcsfuse · QueryPie 사용 과제 (F2 · F3 · E4) | 4절 조사 방법으로 표본 조사 |
| GPU VM 과제 처리 (D4) | 과제별 결정 |
| 과제원 안내 문구 (A5) | 운영 정책 |

## 7. 과제 1건 이전 절차 (포인트 반영)

```mermaid
flowchart TB
  classDef pre fill:#fff4d6,stroke:#c98a00,color:#222
  classDef mv fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef ok fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef dec fill:#fdecea,stroke:#c0392b,color:#222
  A["① 사전 점검 00_precheck.py (VM 1대마다)<br/>과제코드 · /home/jupyter 디스크 위치<br/>이미지 태그 · 마지막 push · VM SA 권한 · 시작 스크립트"]:::pre
  B{"needs-merge 태그<br/>또는 층 100개 이상?"}:::dec
  C["merge 처리 후 진행"]:::pre
  D["② 마지막 상태 이미지 확정<br/>VM 1회 기동 → push 확인<br/>(종료 commit 은 다음 부팅 때 push)"]:::pre
  E["③ VM 중지 → 데이터 디스크 스냅샷<br/>→ GKE 프로젝트 · 같은 존에 디스크"]:::mv
  F["④ 요청 JSON (migrate-task.sh --task-code)<br/>image = 2.3-과제코드 digest · existing_disk<br/>hub_port 8081 · env · host_aliases · hostname · notebook_pip"]:::mv
  G["⑤ 포탈 · Provisioner 배포 (CREATE)"]:::mv
  H["⑥ 검증<br/>Okta 로그인 · 홈 파일 · 소유자(UID)<br/>conda/pip 패키지 · R sudo · gcloud · GPU · BigQuery"]:::ok
  I{"정상?"}:::dec
  J["VM 보관 (롤백용) → 일정 후 삭제"]:::ok
  K["롤백: Pod 종료 · VM 다시 기동"]:::dec
  A --> B
  B -- "예" --> C --> D
  B -- "아니오" --> D
  D --> E --> F --> G --> H --> I
  I -- "예" --> J
  I -- "아니오" --> K
```

| 단계 | 확인 항목 | 관련 포인트 |
|---|---|---|
| ① 사전 점검 | `00_precheck.py`: 과제코드 · `/home/jupyter` 디스크 · 이미지 태그 · 마지막 push · VM SA 역할 · 시작 스크립트 제안값 · (docker/airflow 사용은 4절 조사) | A1 · A2 · A3 · B1 · C7~C9 · E1 · F3 |
| ② 이미지 확정 | 마지막 commit 의 push 완료 · digest 기록 | A1 · A2 |
| ③ 디스크 이동 | 같은 존 · GPU 가능 여부 | B4 · D4 |
| ④ 요청 JSON | image digest · existing_disk · hub_port 8081 · 사양 · GPU · 구성원 · env · host_aliases · hostname · notebook_pip | A1 · A4 · C3 · C7~C9 · D1 |
| ⑤ 배포 | 포탈 과제 이전 화면 또는 `migrate-task.sh` | — |
| ⑥ 검증 | Okta 로그인 · 홈 파일 · UID · 패키지 · R sudo · gcloud · GPU · BigQuery | B3 · C4 · E1 · F1 |

## 7. 시작 스크립트 항목별 결정 (2026-12-07)

| 시작 스크립트 항목 | 결정 | Pod 에서 |
|---|---|---|
| `tomcat` · `airflow` 계정 · docker 그룹 (포탈 서버의 docker 빌드 테스트) | 결정 필요 | Pod 안 docker 불가 → Cloud Build 위임 · kaniko Pod · 포탈 서버 유지 중 선택 |
| LDAP `--add-host` | 호스트 이름 미확인 | 기본값으로 넣지 않음 · 확인되면 `host_aliases` |
| `/opt/conda/dlk/site-packages` (777) | PV 로 연결 | `workload.shared_site_packages` |
| gcc · g++ 11 · conda 컴파일러 · `libstdc++` 링크 | Pod 에 반영 | 이미지 만들기 VM 호환 작업 `gcc11` (+ `python-build`) |
| gcloud SDK 업그레이드 · NVIDIA apt 키 | Pod 에 반영 | 이미지 만들기 VM 호환 작업 `gcloud-sdk` |
| gcsfuse | 과제 GCS 버킷 연결 | `workload.gcs_mount` (Cloud Storage FUSE CSI) |
| `docker commit` · push · `-merged` · `-needs-merge` | 데이터 디스크 (PV) 만 유지 | 없음 · 포탈 안내문 |
| R sudo · `/etc/gshadow` input 그룹 · Ops Agent · QueryPie | 안 함 | 없음 |
| `okta_change_setting.sh` · `cron_syncUser.sh` · `set_docker_account.sh` | 미정 | 원본 내용 확인 후 |
