# 현재 자원 구성도 (2026-12-01 기준)

기준: `./03.sandbox_deploy/inventory.sh` 조회 결과 (2026-12-01 16:50 KST) 와 GCP_SBX_Test04 `main` 코드.
GitHub 화면은 아래 Mermaid 를 바로 그림. (2026-12-02 정리: 따로 두던 `01~04 .mmd · .png` 8개는 이 문서와 내용이 같아 삭제함)

> 이 4장은 2026-12-01 자원 조회 기준이며 개선 ③~⑪ (대기열 · 보관 · 재시도 · 갱신 · 드리프트 · ALB 대조) 이전 모습임. 구현 후 흐름은 [improvements/14-implemented.png](improvements/14-implemented.png) 를 함께 봄.

| 그림 | 내용 |
|---|---|
| 1. 전체 구성 | 프로젝트별 자원과 연결 (사용자 · Shared VPC · 플랫폼 · AR · 과제 · 데이터 레이크 · Workspace) |
| 2. 요청 처리 흐름 | 포탈 → 요청 버킷 → Provisioner → 바로 적용 / 배포 / 이미지 빌드 → 결과 조회 |
| 3. 네트워크 상세 | 서브넷 · IP 대역 · 방화벽 · NAT · Private DNS · Restricted VIP · ALB 트래픽 경로 |
| 4. 과제 1개의 자원 | task01 기준 배포 단계별 Terraform 자원과 ALB 연결 |

고해상도 PNG 가 필요하면 해당 Mermaid 블록을 `x.mmd` 로 저장해 `mmdc -i x.mmd -o x.png -w 3000 -s 2 -b white -c big.json` (ELK 배치)

## 1. 전체 구성

```mermaid
flowchart TB
  classDef user fill:#fff4d6,stroke:#c98a00,color:#222
  classDef net fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef plat fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef store fill:#f3ecff,stroke:#6b3fb5,color:#222
  classDef task fill:#fff0ee,stroke:#c0392b,color:#222
  classDef off fill:#f2f2f2,stroke:#999,color:#666,stroke-dasharray:4 3

  subgraph USERS["사용자 · 운영자"]
    direction TB
    PC["PC 브라우저<br/>user01 · admin · 과제원"]:::user
    DNS["사내 DNS<br/>sbx.sonmap.net → 172.31.96.2"]:::user
    PUB["공개 DNS sonmap.net<br/>_acme-challenge CNAME<br/>인증서 발급 승인용"]:::user
  end

  subgraph WS["Google Workspace · Cloud Identity (sonmap.net · C03rw3vtp)"]
    GRP1["pgrp-gcp-dev-task01@sonmap.net<br/>과제원 그룹"]:::task
    GRP11["pgrp-gcp-dev-task11@sonmap.net<br/>T9 실패 잔여"]:::off
  end

  subgraph HUB["gcp-prod-edp-hub-vpchost · Shared VPC 호스트"]
    direction TB
    subgraph VPC["vpc-prod-edp-hub"]
      direction TB
      SN_ADMIN["subnet-prod-edp-admin-an3<br/>172.31.10.0/24 · PGA"]:::net
      VM["infra-son01 · e2-medium<br/>172.31.10.2 · asia-northeast3-b<br/>포탈 gunicorn :8088 · PostgreSQL<br/>예약 실행기 5분 · gcloud · kubectl"]:::user
      SN_ALB["subnet-prod-edp-alb-frontend-an3<br/>172.31.96.0/27"]:::net
      SN_PROXY["subnet-prod-sbx-ilb-proxy<br/>172.31.111.64/26 · 프록시 전용"]:::net
      SN_GKE["subnet-prod-sbx-gke-01<br/>10.252.0.0/24 · PGA"]:::net
      SN_CP["subnet-prod-sbx-control-plane-an3 10.253.3.16/28<br/>gke-…-pe-subnet 10.253.3.0/28"]:::net
    end
    RDNS["Private DNS<br/>googleapis.com · pkg.dev · gcr.io<br/>→ Restricted VIP"]:::net
    NAT["Cloud Router · NAT<br/>cr-prod-edp-admin-an3<br/>cr-prod-edp-infra-admin-an3<br/>cr-infra-son01 (hub1)"]:::net
    FW["방화벽<br/>fw-sbxtest01-alb-hc · fw-sbxtest01-ilb-proxy (8080-8089)<br/>IAP SSH 22 · egress-restricted-vip 443"]:::net
  end

  subgraph GKE01["gcp-sbx-gke01 · 플랫폼 (서비스 프로젝트)"]
    direction TB
    subgraph ALB["공유 내부 ALB (INTERNAL_MANAGED)"]
      direction TB
      VIP["ip-alb-sbxtest01-shared<br/>172.31.96.2"]:::plat
      FR["fr-alb-sbxtest01-shared-http :80<br/>fr-alb-sbxtest01-shared-https :443"]:::plat
      PX["http-proxy · https-proxy-alb-sbxtest01-shared<br/>cert-sbx-managed (sbx.sonmap.net)"]:::plat
      UM["urlmap-alb-sbxtest01-shared<br/>host sbx.sonmap.net · 경로 /area/task/"]:::plat
      BES1["bes-sbx-task01-jupyter<br/>Zonal NEG 2개 · hc-sbxtest01-jupyter-tcp"]:::plat
      BESD["bes-alb-sbxtest01-shared-default<br/>NEG 0개 → no healthy upstream"]:::off
    end
    subgraph CLUSTER["GKE Autopilot gke-sbx-main-an3 · 1.36 · DNS 엔드포인트"]
      direction TB
      NS1["Namespace sbx-general-task01<br/>Deployment jupyter (JupyterHub)<br/>init pip-packages · Service · ResourceQuota<br/>PVC data 100Gi"]:::task
    end
    PD["PD pvc-f20565f7… 100GB<br/>asia-northeast3-a"]:::store
    RUN["Cloud Run run-sbxtest01-provisioner<br/>릴리스 git-d683880470cd<br/>/provision · /requests · /tasks · /images · /health"]:::plat
    POOL["Cloud Build Private Pool<br/>pool-sbxtest01 · 외부 egress"]:::plat
    IM["Infrastructure Manager<br/>과제당 group · project · project-iam · data · workload"]:::plat
    B_REQ[("gcp-sbx-gke01-sbxtest01-requests<br/>approved/&lt;id&gt;/request.json")]:::store
    B_BUN[("gcp-sbx-gke01-sbxtest01-bundles<br/>tasks/ · requests/ · platform-releases/")]:::store
    B_SRC[("…-build-source · …-blueprint-config")]:::store
    SA["서비스 계정<br/>tf-manager (배포 · 빌드)<br/>sbx-manager (Cloud Run · 호출)"]:::plat
  end

  subgraph EDGE["gcp-prod-edp-edge-509423 · Artifact Registry"]
    AR1[("ar-sbxtest01-platform 3.3GB<br/>provisioner · runner · sbxtest01-jupyter-test<br/>sbx-user-jupyter-ml · sbx-user-jupyter-web")]:::store
    AR2[("ar-sbxtest01-pypi<br/>PyPI 원격 저장소")]:::store
  end

  subgraph T01["gcp-sbx-edp-task01 · 과제 프로젝트"]
    GSA1["sa-sbx-task01-notebook-1-user<br/>Workload Identity"]:::task
    BQ1[("BigQuery task01_main")]:::task
    GCS1[("gcp-sbx-edp-task01-data")]:::task
  end
  T11["gcp-sbx-edp-task11<br/>결제 없음 · T9 실패 잔여"]:::off

  subgraph DL["pjt-c-admin · 데이터 레이크"]
    DLBQ[("BigQuery sbx_a · dlk_sample …")]:::store
    DLGCS[("pjt-c-admin-sbx-a-data")]:::store
  end

  BILL["결제 계정 019BE7-53DD39-AF5098<br/>프로젝트 연결 한도"]:::off

  PC -- "IAP SSH · 포트 연결 18088" --> VM
  PC -- "https://sbx.sonmap.net/general/task01/" --> DNS --> VIP
  PUB -. "DNS 승인" .-> PX
  VIP --> FR --> PX --> UM
  UM -- "/general/task01/" --> BES1
  UM -- "일치 없음" --> BESD
  SN_PROXY -. "프록시 → Pod 8080-8089" .-> BES1
  BES1 --> NS1
  NS1 --- PD
  VM -- "① 업로드" --> B_REQ
  VM -- "② ③ ID 토큰 (sbx-manager)" --> RUN
  RUN --> B_REQ
  RUN <--> B_BUN
  RUN -- "바로 적용 · DNS 엔드포인트" --> CLUSTER
  RUN -- "배포 · 이미지 빌드" --> POOL
  POOL --> IM
  IM --> WS
  IM --> T01
  IM --> CLUSTER
  POOL -- "ALB 연결 runner" --> BES1
  POOL -- "push" --> AR1
  CLUSTER -- "image pull" --> AR1
  NS1 -- "pip (토큰)" --> AR2
  NS1 -- "WI" --> GSA1
  GSA1 --> BQ1
  GSA1 --> GCS1
  GSA1 -- "읽기" --> DLBQ
  GRP1 -- "권한" --> T01
  T01 -.- BILL
  SN_GKE -.- CLUSTER
  SN_ALB -.- VIP
  SN_ADMIN -.- VM
  VM -- "Google API" --> RDNS
```

## 2. 요청 처리 흐름

```mermaid
sequenceDiagram
  autonumber
  participant U as 사용자 (브라우저)
  participant P as 포탈 infra-son01<br/>gunicorn · PostgreSQL
  participant RQ as 요청 버킷<br/>…-sbxtest01-requests
  participant R as Provisioner<br/>Cloud Run
  participant BN as 번들 버킷<br/>…-sbxtest01-bundles
  participant CB as Cloud Build<br/>pool-sbxtest01 (tf-manager)
  participant IM as Infrastructure Manager
  participant K as GKE gke-sbx-main-an3
  participant A as 내부 ALB

  U->>P: 신청 · 변경 · 시작 · 종료 · 이미지
  P->>P: 입력 검사 (도메인 · 형식), 요청번호 발급, DB requests 저장
  P->>RQ: ① approved/<id>/request.json (ifGenerationMatch=0)
  P->>R: ② POST /provision {request_id} (ID 토큰 · sbx-manager)
  R->>RQ: 요청 JSON 읽기 · 규격 2.1 검사
  alt 시작 · 종료 · 일정 · SCALE (바로 적용)
    R->>K: Deployment replicas 0 ↔ 1 (DNS 엔드포인트)
    R->>BN: tasks/<task>/applied-request.json 갱신 · requests/<id>/direct|scale/result.json
    R-->>P: 200 SUCCEEDED
  else CREATE · UPDATE (배포)
    R->>BN: requests/<id>/<release>/ 배포 묶음 · dispatch.json
    R->>CB: 빌드 생성
    R-->>P: 202 ACCEPTED
    CB->>IM: 05-group → 10-project → 30-project-iam → 40-data → 50-workload
    IM->>K: Namespace · PV/PVC · ConfigMap · Deployment · Service
    CB->>A: runner: NEG → 백엔드 서비스 · URL 맵 경로 추가
    CB->>BN: postdeploy.json (pip 결과) · applied-request.json
  else BUILD_IMAGE
    R->>CB: docker build (Dockerfile base64) · push → ar-sbxtest01-platform
    R-->>P: 202 ACCEPTED
  end
  loop 30 ~ 60초
    P->>R: ③ GET /requests/<id>
    R->>BN: dispatch · result · postdeploy
    R->>IM: 단계 상태 (stages)
    R-->>P: QUEUED / RUNNING / SUCCEEDED / FAILED
  end
  P->>P: DB requests · tasks 사본 갱신
  P-->>U: 결과 · 접속 주소 https://sbx.sonmap.net/<area>/<task>/
```

## 3. 네트워크 상세

```mermaid
flowchart TB
  classDef net fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef vm fill:#fff4d6,stroke:#c98a00,color:#222
  classDef lb fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef g fill:#f3ecff,stroke:#6b3fb5,color:#222

  subgraph HOST["Shared VPC 호스트 gcp-prod-edp-hub-vpchost · 리전 asia-northeast3"]
    direction TB
    subgraph V1["vpc-prod-edp-hub (CUSTOM)"]
      direction LR
      subgraph S1["subnet-prod-edp-admin-an3 · 172.31.10.0/24 · PGA"]
        VM["infra-son01 172.31.10.2<br/>e2-medium · 외부 IP 없음"]:::vm
      end
      subgraph S2["subnet-prod-edp-alb-frontend-an3 · 172.31.96.0/27"]
        VIP["내부 ALB VIP 172.31.96.2<br/>:80 · :443 · global access"]:::lb
      end
      subgraph S3["subnet-prod-sbx-ilb-proxy · 172.31.111.64/26<br/>REGIONAL_MANAGED_PROXY"]
        ENV["Envoy 프록시 (Google 관리)"]:::lb
      end
      subgraph S4["subnet-prod-sbx-gke-01 · 10.252.0.0/24 · PGA"]
        NODE["Autopilot 노드 · Pod IP<br/>jupyter Pod :8081 (hub_port)"]:::vm
      end
      subgraph S5["제어 영역"]
        CP["subnet-prod-sbx-control-plane-an3 10.253.3.16/28<br/>gke-gke-sbx-main-an3-…-pe-subnet 10.253.3.0/28"]:::net
      end
      S6["subnet-prod-edp-infra-admin-an3 · 172.32.10.0/24 · PGA"]:::net
    end
    subgraph V2["vpc-prod-edp-hub1"]
      S7["subnet-common-admin · 172.32.10.0/24"]:::net
    end
    R1["cr-prod-edp-admin-an3 + NAT"]:::net
    R2["cr-prod-edp-infra-admin-an3 + NAT"]:::net
    R3["cr-infra-son01 + NAT (hub1)"]:::net
    DNS["Private DNS zone<br/>googleapis.com · pkg.dev · gcr.io"]:::net
    FW1["fw-sbxtest01-alb-hc<br/>35.191.0.0/16 · 130.211.0.0/22 → tcp 8080-8089"]:::net
    FW2["fw-sbxtest01-ilb-proxy<br/>172.31.111.64/26 → tcp 8080-8089"]:::net
    FW3["allow-ssh-ingress-from-iap 외<br/>35.235.240.0/20 → tcp 22"]:::net
    FW4["fw-prod-edp-egress-restricted-vip<br/>EGRESS tcp 443"]:::net
    FW5["gke-gke-sbx-main-an3-…-all · -vms<br/>GKE 자동 생성"]:::net
  end

  RVIP["Restricted VIP<br/>restricted.googleapis.com"]:::g
  GAPI["Google API<br/>Cloud Run · GCS · AR · IAM · Infra Manager · BigQuery"]:::g
  IAP["IAP TCP 전달<br/>35.235.240.0/20"]:::g
  HC["Google 상태 확인<br/>35.191.0.0/16 · 130.211.0.0/22"]:::g
  PC["사용자 PC"]:::vm
  POOL["Cloud Build Private Pool<br/>pool-sbxtest01 (Google 관리 VPC · 외부 egress)"]:::g

  PC -- "SSH 22 (IAP)" --> IAP --> VM
  PC -- "HTTPS 443 · sbx.sonmap.net" --> VIP
  VIP --> ENV -- "tcp 8081 (FW2)" --> NODE
  HC -- "tcp 8081 (FW1)" --> NODE
  VM -- "443 (FW4) · DNS → Restricted VIP" --> DNS --> RVIP --> GAPI
  VM -. "Cloud Billing · Cloud Identity API 차단 (Restricted VIP 미지원)" .-> RVIP
  NODE -- "PGA" --> GAPI
  POOL -- "GKE DNS 엔드포인트 · Google API" --> GAPI
  CP -.- NODE
  R1 -.- S1
  R2 -.- S6
  R3 -.- S7
  FW5 -.- NODE
  FW3 -.- VM
```

## 4. 과제 1개의 자원 (task01)

```mermaid
flowchart TB
  classDef st fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef r fill:#fff0ee,stroke:#c0392b,color:#222
  classDef s fill:#f3ecff,stroke:#6b3fb5,color:#222
  classDef k fill:#e8f1ff,stroke:#2f6fd0,color:#222

  DOC["과제 문서 tasks/task01/applied-request.json<br/>schema 2.1 · document_version · running · schedule · packages"]:::s

  subgraph ST05["05-group · sbxtest01-task01-e0f070bd-group · ACTIVE"]
    G["google_cloud_identity_group<br/>pgrp-gcp-dev-task01@sonmap.net"]:::r
    GM["group_membership<br/>과제원 이메일 각각"]:::r
  end
  subgraph ST10["10-project · …-project · ACTIVE"]
    P["google_project gcp-sbx-edp-task01<br/>폴더 154455658682 · 결제 계정 연결"]:::r
    PS["google_project_service<br/>필요 API 19개"]:::r
  end
  subgraph ST30["30-project-iam · …-project-iam · ACTIVE"]
    PI["google_project_iam_member<br/>그룹 → 과제 프로젝트 역할"]:::r
  end
  subgraph ST40["40-data · …-data · ACTIVE"]
    GSA["google_service_account<br/>sa-sbx-task01-notebook-1-user"]:::r
    BQ["BigQuery task01_main<br/>IAM: 그룹 · GSA"]:::r
    GCS["GCS gcp-sbx-edp-task01-data<br/>IAM: 그룹 · GSA"]:::r
    DLR["datalake_reader<br/>pjt-c-admin 데이터셋 읽기"]:::r
    JOB["roles/bigquery.jobUser (GSA)"]:::r
  end
  subgraph ST50["50-workload · …-workload · ACTIVE (gke-sbx-main-an3)"]
    NS["Namespace sbx-general-task01<br/>ResourceQuota"]:::k
    KSA["KSA jupyter ↔ WI 바인딩 → GSA"]:::k
    PV["PV · PVC data 100Gi<br/>PD pvc-f20565f7… (asia-northeast3-a)"]:::k
    CM["ConfigMap hub-config-jupyter<br/>ConfigMap pip (requirements)<br/>Secret hub-oauth"]:::k
    DEP["Deployment jupyter (replicas 0/1)<br/>init pip-packages → data/.sandbox/site-packages<br/>container JupyterHub :8081<br/>image sbxtest01-jupyter-test@sha256"]:::k
    SVC["Service jupyter + NEG 주석"]:::k
    ARP["AR reader: ar-sbxtest01-pypi ← GSA"]:::k
  end
  subgraph ALB["ALB 연결 (runner · reconcile_postdeploy.py)"]
    NEG["Zonal NEG × 2"]:::st
    BES["bes-sbx-task01-jupyter<br/>hc-sbxtest01-jupyter-tcp"]:::st
    UM["urlmap-alb-sbxtest01-shared<br/>sbx.sonmap.net /general/task01/*"]:::st
  end

  DOC --> ST05 --> ST10 --> ST30 --> ST40 --> ST50 --> ALB
  G --- GM
  P --- PS
  GSA --- BQ
  GSA --- GCS
  NS --- KSA --- DEP
  PV --- DEP
  CM --- DEP
  DEP --- SVC --- NEG --- BES --- UM
  KSA -. "Workload Identity" .-> GSA
  ARP -. "pip 설치" .-> DEP
```

## 표기

| 색 | 의미 |
|---|---|
| 노랑 | 사용자 · VM · 실행 환경 |
| 파랑 | 네트워크 · GKE 리소스 |
| 초록 | 플랫폼 서비스 · ALB |
| 보라 | 저장소 (GCS · AR · BigQuery) |
| 빨강 | 과제별로 만들어지는 자원 |
| 회색 점선 | 쓰지 않거나 실패 잔여 (기본 백엔드 · task11 · 결제 한도) |
