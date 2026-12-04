# 과제 자동화 개선점 · AS-IS / TO-BE (운영 기준 재정리)

전제: 운영 환경은 결제 계정 프로젝트 한도 문제가 없음. VPC · 1차 인프라(gcloud 수동 구축)는 대상 아님.

![전체 순서](00-overview.png)

| 순위 | 항목 | 묶음 | 상태 | 구현 위치 | 실환경 확인 (2026-12-02) | 그림 |
|---|---|---|---|---|---|---|
| 1 | 버전 고정 | 1차 | 구현 (가능) | `platform-release.yaml` terraform-lock-validate · 소스 zip 에 `.terraform.lock.hcl` 포함 · `PROVIDER_SOURCE=registry` | 확인 T18 | [04-lock.png](04-lock.png) |
| 2 | 릴리스 전 자동 검사 | 1차 | 구현 (가능) · fmt 는 경고만 (`_TF_FMT_ENFORCE=false`) | validate (Terraform 1.5.7) · `terraform test` (1.9.8, 형식 A/B/C/이전) | 확인 T18 | [05-ci.png](05-ci.png) |
| 3 | 병렬 처리 | 1차 | 구현 (가능) · 할당량 · Pool 범위는 설정 명령만 (명령서 5-10) | 과제별 잠금 `locks/` · `MAX_PARALLEL_DEPLOYMENTS` · 대기열 `queue/` · `WAITING` · `/queue` · `/tick` | 확인 T19 | [03-parallel.png](03-parallel.png) |
| 4 | 종료 · 삭제 (ARCHIVE · DELETE) | 2차 | 구현 (가능) · 프로젝트 · 데이터 · 디스크 삭제는 수동 (의도) | `task-operation.schema.json` · `task_lifecycle.py` · 포탈 과제 화면 · D-7 안내 | 확인 T20 (삭제 미시험) | [06-lifecycle.png](06-lifecycle.png) |
| 5 | 실패 시 RETRY | 2차 | 구현 (가능) | `retry_of` · 포탈 "다시 시도" | 확인 T21 | [02-retry.png](02-retry.png) |
| 6 | 사전 점검 4가지 | 2차 | 구현 (가능) · 권한 없는 항목은 경고 | `preflight()` 프로젝트 ID · 그룹 · 이미지(+노드 pull) · 이전 디스크 | 확인 T21 | [01-preflight.png](01-preflight.png) |
| 7 | 릴리스 갱신 (UPGRADE) | 2차 | 구현 (가능) | 과제별 UPDATE `<요청>-U001…` · 대기열 순서 · 포탈 운영 점검 | 확인 T22 | [08-upgrade.png](08-upgrade.png) |
| 8 | ALB 경로 대조 | 3차 | 구현 (가능) | `GET /alb/check` · `/tasks/<과제>/alb` · `ops-check.sh alb` | 확인 T23 | [10-alb-check.png](10-alb-check.png) |
| 9 | 드리프트 감지 | 3차 | 구현 (가능) | `POST /drift` · `drift_check.py` (Infra Manager 미리보기) · `ops-check.sh drift-wait` | 확인 T23 | [09-drift.png](09-drift.png) |
| 10 | 완료 알림 | 3차 | 구현 (가능) · 토픽은 선택 (`NOTIFY_TOPIC`) | Pub/Sub 발행 1회 · `/tick` · 명령서 5-9 | 미시험 (토픽 미설정) | [07-notify.png](07-notify.png) |
| 11 | 50-workload 모듈 정리 | 3차 | 구현 (가능) | `modules/jupyter-pod` · `moved` (고정 8개 + 요청별 `workload-moves.tf`) | 확인 T18 · T22 · T23 | [11-module.png](11-module.png) |
| 12 | 권한 분리 | 결정 필요 | 결정 필요 (구현 가능) | — | — | [12-iam.png](12-iam.png) |
| 13 | 할당량 확인 (Infra Manager · Cloud Build) | 결정 필요 | 결정 필요 (구현 가능) | 명령서 5-10 (Pool vCPU 조회 · 증설 요청) | — | [13-quota.png](13-quota.png) |

구현 후 흐름: ![구현 결과](14-implemented.png) ([14-implemented.mmd](14-implemented.mmd))

### 4차 (2026-12-04) · VM 이전 대비 · 처리 속도

| 번호 | 항목 | 상태 | 구현 위치 | 실환경 확인 |
|---|---|---|---|---|
| 1 | 동시 처리 10개 | 일부 (현 구성 일부 · 추가 가능) · 할당량 40 · Pool `/27` · `MAX_PARALLEL_DEPLOYMENTS` 10 은 명령만 | 명령서 5-10 ①~④ (값 자동 조회) | 할당량 승인 후 |
| 2 | 같은 과제 대기 중 변경 합치기 | 구현 (가능) | `coalesce_queued()` · `SUPERSEDED` · `COALESCE_QUEUED_UPDATES` · 포탈 요청 화면 | T28 |
| 5 | GPU 경로 자동 지정 | 구현 (가능) | Hub 설정 `gpu_enabled` 블록 (`LD_LIBRARY_PATH` · `PATH`) | T26-3 |
| 8 | 과제별 이미지 자동 조회 | 구현 (가능) | `05.migration/00_precheck.py image` · `migrate-task.sh --task-code` | T29 |
| 9 | 이전 사전 점검 | 구현 (가능) | `05.migration/00_precheck.py` (push · 홈 디스크 · 권한 · 시작 스크립트) | 운영 VM 에서 |
| 10 | Pod 환경 변수 · hostAliases · hostname | 구현 (가능) | `containers[].env` · `workload.host_aliases` · `hostname` · 포탈 VM 이전 호환 칸 · `task_update.py` | T26 |
| 11 | 노트북 pip install 디스크 유지 | 구현 (가능) | `workload.notebook_pip` (user · task · image) → `PIP_USER` · `PYTHONUSERBASE` | T26-2 |
| 13 | 이미지 만들기 sudoers | 구현 (가능) · Autopilot 권한 상승 제한 여부는 T26-4 로 확인 | `image.sudoers` (visudo 검사) · 포탈 · `build-image.sh --sudoers` | T26-4 |
| 15 | 과제 Git 저장소 (GitHub → SSM) | 구현 (가능) · 토큰 · 템플릿 · 경로는 명령서 5-14 | `repository.create` · `repo_provisioner.py` · Secret `sbx-git-<과제>` · 로그인 때 clone | T27 |

새 항목은 모두 선택이고 기본은 꺼짐: 기존 과제는 Hub 설정이 그대로라 다음 변경 때 Pod 가 재시작되지 않음. 포탈 신규 과제는 노트북 pip `user` · Git 저장소 만들기가 기본 선택.

새 JSON 은 모두 **선택**. 기존 2.1 과제 문서(CREATE · UPDATE) · SCALE · BUILD_IMAGE 는 바뀌지 않음. 새 동작은 별도 문서 `task-operation.schema.json` (ARCHIVE · DELETE · RETRY · UPGRADE) 과 응답의 새 상태 `WAITING` · `DISPATCHED` 뿐.

색: 빨강 = 현재 문제 · 초록 = 개선 후 · 회색 = 변화 없음

## 전체 순서

```mermaid
flowchart LR
  classDef p1 fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef p2 fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef p3 fill:#f5f7fa,stroke:#8a94a6,color:#222
  classDef d fill:#fff4d6,stroke:#c98a00,color:#222
  subgraph P1["1차 · 운영 전"]
    direction TB
    A1["① 버전 고정 (4)"]:::p1 --> A2["② 릴리스 전 검사 (5)"]:::p1 --> A3["③ 병렬 처리 (3)"]:::p1
  end
  subgraph P2["2차 · 운영 초기"]
    direction TB
    B1["④ 종료 · 삭제 (6)"]:::p2 --> B2["⑤ RETRY (2)"]:::p2 --> B3["⑥ 사전 점검 4가지 (1)"]:::p2 --> B4["⑦ 릴리스 갱신 (8)"]:::p2
  end
  subgraph P3["3차 · 운영 중"]
    direction TB
    C1["⑧ ALB 경로 대조 (10)"]:::p3 --> C2["⑨ 드리프트 감지 (9)"]:::p3 --> C3["⑩ 완료 알림 (7)"]:::p3 --> C4["⑪ 모듈 정리 (11)"]:::p3
  end
  D["결정 필요<br/>권한 분리 (12)<br/>할당량 확인 (13)"]:::d
  P1 --> P2 --> P3
  D -.-> P1
```

## 1. 버전 고정 (1차)

![버전 고정](04-lock.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["릴리스: provider ~> 7.0"]:::n --> a2["오늘 실행 7.3"]:::n
    a1 --> a3["다음 달 실행 7.9"]:::bad
    a2 & a3 --> a4["같은 JSON 인데 결과가 다를 수 있음"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["릴리스에 .terraform.lock.hcl<br/>+ Terraform 버전 명시"]:::good --> b2["언제 실행해도 같은 버전"]:::good --> b3["버전 올림은 릴리스로만<br/>(시험 후 반영)"]:::good
  end
  AS ~~~ TB
```

## 2. 릴리스 전 자동 검사 (1차)

![릴리스 전 자동 검사](05-ci.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["Python 테스트 통과"]:::n --> a2["릴리스 게시"]:::n --> a3["실제 과제 배포 때<br/>Terraform 오류 발견"]:::bad --> a4["과제 FAILED"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["Python 테스트"]:::n --> b2["terraform fmt · validate"]:::good --> b3["terraform test<br/>A · B · C · 이전 · VM 형식별 계획"]:::good
    b3 -- 통과 --> b4["릴리스 게시"]:::good
    b3 -- 실패 --> b5["릴리스 중단<br/>과제 영향 없음"]:::good
  end
  AS ~~~ TB
```

## 3. 병렬 처리 (Pool 할당량 · 범위 + 중복 방지 · 상한) (1차)

![병렬 처리 (Pool 할당량 · 범위 + 중복 방지 · 상한)](03-parallel.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["요청 10건"]:::n --> a2["Pool vCPU 할당량 4<br/>= 과제 1건분<br/>(과제 1건 = 작업자 2대 × 2 vCPU)"]:::bad --> a3["1건 실행 · 9건 QUEUED<br/>20~30분 × 10"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["요청 10건"]:::n --> b2["할당량 40 · Pool 범위 /26"]:::good --> b3["같은 과제 중복 방지<br/>동시 실행 상한 10"]:::good --> b4["10건 동시 실행"]:::good --> b5["ALB URL 맵 충돌 시<br/>자동 재시도 (구현됨)"]:::n
  end
  AS ~~~ TB
```

## 4. 종료 · 삭제 (ARCHIVE · DELETE) (2차)

![종료 · 삭제 (ARCHIVE · DELETE)](06-lifecycle.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["expires_on 지남"]:::n --> a2["아무 처리 없음"]:::bad --> a3["Pod · ALB 경로 · 프로젝트<br/>계속 남음 · 비용 · 보안 위험"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["만료 D-7 포탈 알림"]:::good --> b2["ARCHIVE<br/>Pod 중지 · ALB 경로 제거<br/>디스크 스냅샷 · 디스크 보존"]:::good --> b3{"보존 기간 후<br/>승인?"}:::n
    b3 -- 예 --> b4["DELETE<br/>프로젝트 · 그룹 · 디스크 삭제"]:::good
    b3 -- 연장 --> b5["UPDATE expires_on"]:::n
  end
  AS ~~~ TB
```

## 5. 실패 시 RETRY (2차)

![실패 시 RETRY](02-retry.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["API 일시 오류 ·<br/>IAM 전파 지연으로 실패"]:::bad --> a2["FAILED · 멈춤"]:::bad --> a3["새 요청번호로<br/>처음부터 재신청"]:::n
  end
  subgraph TB["TO-BE · 단순 RETRY"]
    direction TB
    b1["실패"]:::n --> b2["결과에 실패 단계 표시"]:::good --> b3["포탈 '다시 시도'<br/>= RETRY 요청"]:::good --> b4["실패한 단계부터 이어서<br/>(성공한 단계는 건너뜀)"]:::good
  end
  AS ~~~ TB
```

## 6. 사전 점검 4가지 (2차)

![사전 점검 4가지](01-preflight.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["CREATE 접수<br/>형식 · 이름만 검사"]:::n --> a2["202 접수 → 배포 시작"]:::n --> a3["중간 단계에서 실패<br/>(ID 중복 · 그룹 있음<br/>이미지 권한 · 디스크 연결)"]:::bad --> a4["일부 자원만 남음"]:::bad
  end
  subgraph TB["TO-BE · 운영 기준 4가지만"]
    direction TB
    b1["CREATE 접수"]:::n --> b2{"사전 점검<br/>① 프로젝트 ID 중복<br/>② 그룹 이미 있음<br/>③ 이미지 pull 권한<br/>④ 이전 디스크 영역 · VM 연결"}:::good
    b2 -- 통과 --> b3["202 접수 → 배포"]:::good
    b2 -- 실패 --> b4["400 즉시 거절<br/>아무것도 만들지 않음"]:::good
    b5["결제 한도 점검은 제외<br/>(운영은 한도 문제 없음)"]:::n
  end
  AS ~~~ TB
```

## 7. 릴리스 갱신 (UPGRADE) (2차)

![릴리스 갱신 (UPGRADE)](08-upgrade.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["새 릴리스<br/>(예: Okta 켜기)"]:::n --> a2["새 과제만 반영"]:::n
    a3["기존 과제 300개<br/>생성 당시 release 그대로"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["새 릴리스"]:::n --> b2["UPGRADE 시험 과제 1개"]:::good --> b3{"정상?"}:::n
    b3 -- 예 --> b4["일괄 UPGRADE<br/>10개씩 순서대로"]:::good
    b3 -- 아니요 --> b5["중단 · 이전 릴리스 유지"]:::good
  end
  AS ~~~ TB
```

## 8. ALB 경로 대조 (3차)

![ALB 경로 대조](10-alb-check.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["runner 가 경로 추가만"]:::n --> a2["Terraform state 밖"]:::n --> a3["빠진 경로 · 남은 경로<br/>알 수 없음 (no healthy upstream)"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["과제 문서 목록"]:::n --> b3{"대조"}:::good
    b2["URL 맵 경로 · 백엔드 · NEG"]:::n --> b3
    b3 --> b4["빠짐 · 남음 · 상태 이상 보고"]:::good
  end
  AS ~~~ TB
```

## 9. 드리프트 감지 (3차)

![드리프트 감지](09-drift.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["콘솔에서 수동 변경"]:::n --> a2["Terraform state 와 다름"]:::bad --> a3["다음 UPDATE 때<br/>되돌려지거나 실패"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["매일 과제별<br/>Infra Manager preview"]:::good --> b2{"차이 있음?"}:::n
    b2 -- 예 --> b3["보고서 · 포탈 표시<br/>(자동 수정 안 함)"]:::good
    b2 -- 아니요 --> b4["정상"]:::n
  end
  AS ~~~ TB
```

## 10. 완료 알림 (3차)

![완료 알림](07-notify.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS · polling"]
    direction TB
    a1["포탈"]:::n -- "30~60초마다 GET" --> a2["Provisioner"]:::n
    a2 --> a3["과제 300개 × 진행 중<br/>조회 요청 누적"]:::bad
  end
  subgraph TB["TO-BE · 이벤트"]
    direction TB
    b1["Cloud Build 완료"]:::n --> b2["Pub/Sub 이벤트<br/>또는 포탈 webhook"]:::good --> b3["포탈 즉시 갱신"]:::good
    b4["GET 조회는 그대로 유지<br/>(누락 대비)"]:::n
  end
  AS ~~~ TB
```

## 11. 50-workload 모듈 정리 (3차)

![50-workload 모듈 정리](11-module.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["main.tf<br/>1 Pod 용 PV · PVC · Deployment · Service"]:::n
    a2["pods.tf<br/>여러 Pod 용 같은 자원 한 벌 더"]:::n
    a1 & a2 --> a3["한쪽만 고칠 위험"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["modules/jupyter-pod<br/>(한 벌)"]:::good --> b2["1 Pod 형식"]:::n
    b1 --> b3["여러 Pod 형식"]:::n
    b4["moved 블록으로<br/>기존 자원 유지"]:::good
  end
  AS ~~~ TB
```

## 12. 권한 분리 (결정 필요)

![권한 분리](12-iam.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["tf-manager 하나"]:::bad --> a2["Workspace 그룹"]:::n
    a1 --> a3["프로젝트 · 결제"]:::n
    a1 --> a4["IAM · 데이터"]:::n
    a1 --> a5["GKE · ALB"]:::n
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["sa-group"]:::good --> b2["Workspace 그룹만"]:::n
    b3["sa-project"]:::good --> b4["프로젝트 · IAM · 데이터"]:::n
    b5["sa-workload"]:::good --> b6["GKE · ALB만"]:::n
  end
  AS ~~~ TB
```

## 13. 할당량 확인 (Infra Manager · Cloud Build) (결정 필요)

![할당량 확인 (Infra Manager · Cloud Build)](13-quota.png)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["과제 1개 = 배포 4~5개"]:::n --> a2["과제 300개 ≈ 1,500개"]:::n --> a3["Infra Manager · Cloud Build<br/>운영 할당량 미확인"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["운영 할당량 확인<br/>(프로젝트 · 결제 한도는 제외)"]:::good --> b2{"충분?"}:::n
    b2 -- 예 --> b3["현 구조 유지"]:::n
    b2 -- 아니요 --> b4["증설 요청 또는<br/>05 · 10 · 30 단계 통합"]:::good
  end
  AS ~~~ TB
```
