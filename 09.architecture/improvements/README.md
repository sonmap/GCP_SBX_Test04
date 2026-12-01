# 과제 자동화 개선점 · AS-IS / TO-BE

범위: 과제 JSON → Provisioner → Cloud Build → Terraform(Infra Manager) → ALB 연결 → 결과. VPC · 1차 인프라(gcloud 수동 구축)는 대상 아님.

| 번호 | 개선점 | 묶음 | JSON 영향 | 그림 |
|---|---|---|---|---|
| 01 | 사전 점검 (preflight) | 1차 | JSON 변경 없음 | [01-preflight.png](01-preflight.png) |
| 02 | 중간 실패 복구 | 2차 | action RETRY 추가 (선택) | [02-retry.png](02-retry.png) |
| 03 | 대량 처리 (병렬) | 2차 | 없음 | [03-parallel.png](03-parallel.png) |
| 04 | 버전 고정 | 1차 | 없음 | [04-lock.png](04-lock.png) |
| 05 | 릴리스 전 자동 검사 | 1차 | 없음 | [05-ci.png](05-ci.png) |
| 06 | 과제 종료 · 삭제 | 2차 | action ARCHIVE · DELETE 추가 (선택) | [06-lifecycle.png](06-lifecycle.png) |
| 07 | 완료 알림 | 3차 | 없음 | [07-notify.png](07-notify.png) |
| 08 | 릴리스 갱신 | 3차 | action UPGRADE 추가 (선택) | [08-upgrade.png](08-upgrade.png) |
| 09 | 드리프트 감지 | 3차 | 없음 | [09-drift.png](09-drift.png) |
| 10 | ALB 경로 대조 | 3차 | 없음 | [10-alb-check.png](10-alb-check.png) |
| 11 | 50-workload 중복 정리 | 3차 | 없음 | [11-module.png](11-module.png) |
| 12 | 권한 축소 (단계별 계정) | 결정 필요 | 없음 | [12-iam.png](12-iam.png) |
| 13 | 규모 · 할당량 | 결정 필요 | 없음 | [13-quota.png](13-quota.png) |

색: 빨강 = 현재 문제 · 초록 = 개선 후 · 회색 = 변화 없음

## 1. 사전 점검 (preflight)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["CREATE 접수<br/>형식 · 이름만 검사"]:::n --> a2["202 접수"]:::n --> a3["05-group 생성"]:::n --> a4["10-project<br/>결제 한도 초과 FAILED"]:::bad --> a5["그룹 · 프로젝트 반쯤 남음<br/>수동 정리"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["CREATE 접수"]:::n --> b2{"사전 점검<br/>결제 여유 · 프로젝트 ID · 그룹<br/>이미지 권한 · 디스크 · GPU 할당량"}:::good
    b2 -- 통과 --> b3["202 접수 → 배포"]:::good
    b2 -- 실패 --> b4["400 즉시 거절<br/>아무것도 만들지 않음"]:::good
  end
  AS ~~~ TB
```

## 2. 중간 실패 복구

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["group ✔ → project ✘"]:::bad --> a2["FAILED · 멈춤"]:::bad --> a3["사람이 원인 파악<br/>Cloud Shell · abandon 삭제"]:::bad --> a4["새 번호로 처음부터 재신청"]:::n
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["group ✔ → project ✘"]:::n --> b2["결과에 실패 단계 · 남은 자원 표시"]:::good --> b3["원인 해소<br/>(예: 결제 한도)"]:::n --> b4["RETRY · 포탈 '다시 시도'<br/>project 단계부터 이어서"]:::good
  end
  AS ~~~ TB
```

## 3. 대량 처리 (병렬)

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS · 한 번에 1건"]
    direction TB
    a1["과제1 20~30분"]:::n --> a2["과제2 20~30분"]:::n --> a3["…"]:::n --> a4["과제300<br/>합계 100시간 이상"]:::bad
  end
  subgraph TB["TO-BE · 과제 단계 병렬 · ALB 만 순서대로"]
    direction TB
    b0["대기열"]:::n --> b1["과제1 Terraform"]:::good & b2["과제2 Terraform"]:::good & b3["… 동시 10건"]:::good
    b1 & b2 & b3 --> b4["ALB 단계 잠금<br/>URL 맵은 1건씩"]:::good --> b5["300건 약 10~15시간"]:::good
  end
  AS ~~~ TB
```

## 4. 버전 고정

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

## 5. 릴리스 전 자동 검사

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

## 6. 과제 종료 · 삭제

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

## 7. 완료 알림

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

## 8. 릴리스 갱신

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

## 9. 드리프트 감지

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

## 10. ALB 경로 대조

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

## 11. 50-workload 중복 정리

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

## 12. 권한 축소 (단계별 계정)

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

## 13. 규모 · 할당량

```mermaid
flowchart LR
  classDef bad fill:#fff0ee,stroke:#c0392b,color:#222
  classDef good fill:#e9f7ee,stroke:#1c7c3c,color:#222
  classDef n fill:#f5f7fa,stroke:#8a94a6,color:#222

  subgraph AS["AS-IS"]
    direction TB
    a1["과제 1개 = 배포 4~5개"]:::n --> a2["과제 300개 ≈ 1,500개"]:::n --> a3["Infra Manager · Cloud Build<br/>할당량 미확인"]:::bad
  end
  subgraph TB["TO-BE"]
    direction TB
    b1["할당량 확인 · 증설 요청"]:::good --> b2{"충분?"}:::n
    b2 -- 예 --> b3["현 구조 유지"]:::n
    b2 -- 아니요 --> b4["신규 과제 05 · 10 · 30 단계 통합<br/>과제 1개 = 배포 2~3개"]:::good
  end
  AS ~~~ TB
```
