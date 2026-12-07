# 포탈 개발 시작 안내

포탈 개발자가 Sandbox 플랫폼 연동을 시작할 때 먼저 읽는 문서임
세부 규격은 [포탈 연동 개발 가이드](README.md) · [openapi.json](openapi.json) · [화면 정의](screen-catalog.md) 를 참고함
주소 · 이름은 시험 환경 값 (`sbxtest01` · `sonmap.net`) 이며 운영에서는 운영 값으로 바뀜

## 1. 먼저 알아 둘 것

포탈이 할 일은 세 가지뿐임

| 번호 | 할 일 | 방법 |
|---|---|---|
| ① | 요청 JSON 파일을 올림 | GCS 요청 버킷에 `approved/<요청번호>/request.json` 업로드 |
| ② | 처리해 달라고 호출함 | `POST /provision` 에 요청번호 전달 |
| ③ | 결과를 조회해 화면에 보여 줌 | `GET /requests/<요청번호>` 를 30 ~ 60초마다 호출 |

- 포탈은 GKE · Terraform · Cloud Build · kubectl 을 직접 다루지 않음
- 포탈은 GCP API 를 두 가지만 씀: Cloud Storage 업로드 · Cloud Run HTTPS 호출
- 신규 생성 · 변경 · 시작 · 종료 · 이미지 생성 · 이관이 모두 같은 ① ② ③ 절차임 (JSON 의 `action` 값만 다름)
- 개발 언어 제한 없음 · Java (Spring Boot) 로 개발 가능 (7장)
- 화면 흐름과 JSON 생성 방법은 시험 포탈 (`06.portal`, Python) 이 참조 구현임

| 구분 | 포탈 담당 | 플랫폼 담당 |
|---|---|---|
| 화면 · 로그인 (SSO) · 권한 · 승인 | ○ | |
| 요청번호 발급 · 요청 JSON 작성 · 요청 이력 저장 | ○ | |
| JSON 규격 · 정책 검사 · 거절 사유 반환 | | ○ |
| 프로젝트 · 그룹 · 데이터 · GKE Pod · ALB 경로 · 이미지 생성 | | ○ |
| 과제의 현재 상태 (과제 문서) 보관 | 사본만 | ○ (기준) |

## 2. 구성도: 포탈 · VPC · GKE 프로젝트

```mermaid
flowchart TB
  DEV["과제원 · 운영자<br/>(보안 클라우드 PC 브라우저)"]

  subgraph PORTAL["포탈 영역 (포탈 담당)"]
    WEB["포탈 웹 · WAS<br/>화면 · 로그인 · 승인"]
    PDB[("PostgreSQL<br/>요청 이력 · 과제 사본 · 신청서")]
    SA["호출 서비스 계정 1개<br/>sbx-manager"]
  end

  subgraph HOST["호스트 프로젝트 gcp-prod-edp-hub-vpchost"]
    subgraph VPC["Shared VPC vpc-prod-edp-hub (asia-northeast3)"]
      ALB["내부 ALB (HTTPS 443)<br/>https://sbx.&lt;도메인&gt;/&lt;종류&gt;/&lt;과제&gt;/"]
      SUBNET["GKE 서브넷<br/>노드 · Pod 대역"]
    end
  end

  subgraph GKEPRJ["GKE 프로젝트 gcp-sbx-gke01 (플랫폼 담당)"]
    REQ[("요청 버킷 (GCS)<br/>approved/&lt;요청번호&gt;/request.json")]
    RUN["Cloud Run Provisioner<br/>POST /provision · GET /requests · /tasks"]
    BUILD["Cloud Build (Private Pool)<br/>+ Infrastructure Manager (Terraform)"]
    STATE[("번들 버킷 (GCS)<br/>과제 문서 · 처리 기록")]
    subgraph GKE["GKE Autopilot 클러스터"]
      NS["Namespace sbx-&lt;종류&gt;-&lt;과제&gt;<br/>Jupyter Pod + 데이터 디스크 (PV)"]
    end
  end

  subgraph TASKPRJ["과제 프로젝트 gcp-sbx-edp-&lt;과제&gt; (과제마다 1개)"]
    BQ[("BigQuery 데이터셋")]
    BKT[("GCS 버킷")]
  end

  AR[("Artifact Registry<br/>Jupyter 이미지")]

  DEV -- "A. 포탈 접속" --> WEB
  WEB --- PDB
  WEB -- "① JSON 업로드 (HTTPS)" --> REQ
  WEB -- "② POST /provision<br/>③ GET /requests (HTTPS + ID 토큰)" --> RUN
  SA -. "roles/run.invoker<br/>roles/storage.objectCreator" .-> RUN
  REQ --> RUN
  RUN -- "배포 필요" --> BUILD
  RUN -- "시작 · 종료 (바로 적용)" --> GKE
  BUILD -- "Terraform 적용" --> GKE
  BUILD -- "프로젝트 · 데이터 생성" --> TASKPRJ
  BUILD --> STATE
  STATE --> RUN
  AR -- "이미지 pull" --> NS
  DEV -- "B. 노트북 접속 (HTTPS)" --> ALB
  ALB --> NS
  NS -- "Workload Identity" --> BQ
  NS --> BKT
  SUBNET -.- GKE
```

| 흐름 | 경로 | 포탈 개발 범위 |
|---|---|---|
| A. 관리 흐름 | 포탈 → 요청 버킷 · Cloud Run → Cloud Build → GKE · 과제 프로젝트 | ① ② ③ 호출만 개발 · 그 뒤는 플랫폼이 처리 |
| B. 사용 흐름 | 과제원 브라우저 → 내부 ALB → 과제 Pod (JupyterHub) | 개발 없음 · 응답의 `urls[]` 를 화면에 링크로 표시 |

| 프로젝트 · 자원 | 역할 | 포탈이 직접 접근 |
|---|---|---|
| 포탈 서버 · PostgreSQL | 화면 · 이력 | — |
| 요청 버킷 (GKE 프로젝트) | 요청 JSON 접수함 | ○ 업로드만 |
| Cloud Run Provisioner (GKE 프로젝트) | 접수 · 검사 · 조회 API | ○ HTTPS 호출 |
| Cloud Build · Infra Manager · GKE · 번들 버킷 | 인프라 생성 · 상태 보관 | × |
| 과제 프로젝트 (BigQuery · GCS) | 과제 데이터 | × |
| Shared VPC · 내부 ALB | 노트북 접속 경로 | × (URL 만 안내) |

네트워크 요건

| 항목 | 내용 |
|---|---|
| 포탈 서버 → 밖으로 | `storage.googleapis.com:443` · Cloud Run 주소 `:443` 두 곳 |
| 시험 환경 | Cloud Run 수신 `all` + IAM 인증 (ID 토큰 없으면 403) |
| 운영 환경 | Cloud Run 수신을 내부로 제한하면 포탈 서버가 같은 VPC 또는 Private Service Connect 경로에 있어야 함 (결정 필요) |
| 과제원 PC → 노트북 | 사내 DNS 에 `sbx.<도메인>` → 내부 ALB 주소 등록 필요 |

## 3. 처리 순서

```mermaid
sequenceDiagram
  autonumber
  actor U as 과제원 · 운영자
  participant P as 포탈 (WAS)
  participant D as PostgreSQL
  participant G as 요청 버킷 (GCS)
  participant R as Provisioner (Cloud Run)
  participant I as Cloud Build · GKE
  U->>P: 신청 · 변경 · 시작 · 종료
  P->>P: 로그인 · 권한 · 입력값 검사 · 승인
  P->>D: 요청번호 발급 · 요청 JSON 저장 (status = CREATED)
  P->>G: ① request.json 업로드 (이미 있으면 실패)
  P->>R: ② POST /provision {"request_id"}
  alt 바로 적용 (시작 · 종료 · 일정 · 일괄)
    R->>I: Pod 수 변경
    R-->>P: 200 SUCCEEDED
  else 배포 필요 (생성 · 규격 · 이미지 · 패키지)
    R-->>P: 202 ACCEPTED
    R->>I: Cloud Build → Terraform
    loop 30 ~ 60초마다 (스케줄러)
      P->>R: ③ GET /requests/{요청번호}
      R-->>P: WAITING → RUNNING → SUCCEEDED / FAILED
      P->>D: status · result 갱신
    end
  else 거절
    R-->>P: 400 {error}
    P->>D: status = REJECTED · 사유 저장
  end
  P-->>U: 결과 · 접속 URL · 오류 표시
```

## 4. 개발자가 꼭 지킬 규칙

| 번호 | 규칙 | 어기면 |
|---|---|---|
| 1 | 요청번호는 한 번만 씀 (`^REQ-[A-Z0-9-]{6,64}$`) · 실패해도 새 번호로 재신청 | 업로드 412 |
| 2 | 업로드는 덮어쓰기 금지 (`ifGenerationMatch=0`) | 같은 번호 재사용 사고 |
| 3 | JSON 의 `request_id` = 업로드 경로 번호 = 호출 본문 번호 | 400 |
| 4 | 변경은 항상 `GET /tasks/{과제}` 로 **현재 문서를 읽어서 고친 뒤 문서 전체**를 보냄 | 빠진 항목은 삭제로 처리됨 |
| 5 | 변경 때 `document_version` 은 현재 값 + 1 | 다른 사람이 먼저 바꿨으면 400 |
| 6 | 과제 정보의 기준은 플랫폼 과제 문서 · 포탈 DB 는 화면 표시용 사본 | 화면과 실제가 어긋남 |
| 7 | `source` · `gke` 항목은 넣지 않음 (플랫폼이 채움) | 불필요 |
| 8 | 400 응답의 `error` 문구를 화면에 그대로 보여 줌 | 사용자가 원인을 모름 |
| 9 | 500 · 시간 초과는 **같은 번호로** ② 를 다시 호출 (중복 실행 안 됨) | 중복 요청 |
| 10 | `SUCCEEDED` 여도 `warnings` 가 있으면 경고로 표시 (예: pip 설치 실패) | 설치 실패를 놓침 |
| 11 | 이미지는 태그가 아닌 `@sha256:` digest 주소로 넣음 (`GET /images` 응답값 사용) | 400 |
| 12 | 호출 계정은 서비스 계정 1개 · 사용자 권한 검사는 포탈이 함 | 권한 없는 사용자가 변경 |

## 5. 요청 JSON

### 5-1. 종류

| 하고 싶은 일 | `action` | JSON | ② 응답 | 규격 파일 |
|---|---|---|---|---|
| 과제 신규 생성 | `CREATE` | 과제 문서 | 202 → ③ 조회 | sandbox-request.schema.json |
| 규격 · 이미지 · pip · GPU · 과제원 변경 | `UPDATE` | 현재 과제 문서를 고쳐서 | 202 → ③ 조회 | 〃 |
| 시작 · 종료 · 일정 변경 | `UPDATE` | 현재 문서의 `running` · `schedule` 만 바꿔서 | 200 바로 적용 | 〃 |
| 여러 과제 일괄 시작 · 종료 | `SCALE` | 일괄 요청 | 200 바로 적용 | bulk-scale.schema.json |
| 새 이미지 만들기 | `BUILD_IMAGE` | 이미지 요청 | 202 → ③ 조회 | image-build.schema.json |
| 보관 · 삭제 · 재시도 · 릴리스 갱신 | `ARCHIVE` · `DELETE` · `RETRY` · `UPGRADE` | 운영 요청 | 202 → ③ 조회 | task-operation.schema.json |

규격 파일 위치: `03.sandbox_deploy/03.1.request/` · 예시: 같은 폴더 `examples/`

### 5-2. 과제 문서 구조

| 블록 | 내용 | 누가 채움 |
|---|---|---|
| `schema_version` · `request_id` · `requested_by` · `approval` · `action` · `document_version` | 요청 봉투 (매 요청 새로 채움) | 포탈 |
| `task` | 과제 ID · 표시 이름 · 만료일 · 신규/이전 구분 | 화면 입력 |
| `identity` | 과제 그룹 · 과제원 이메일 · 노트북 서비스 계정 | 이름 규칙으로 포탈이 생성 + 화면 입력 |
| `project` | 과제 프로젝트 ID · 결제 계정 · 폴더 | 이름 규칙 + 포탈 설정값 |
| `data` | BigQuery 데이터셋 · GCS 버킷 | 이름 규칙 |
| `workload` | 종류 · Namespace · 실행 여부 · CPU · 메모리 · 디스크 · 컨테이너 (이미지 · 경로) · pip · GPU · 일정 | 화면 입력 + 이름 규칙 |

- 이름 규칙 (그룹 · 프로젝트 · 버킷 · Namespace · 경로) 은 가이드 2-4 표를 그대로 코드로 옮김
- 화면에서 받는 값은 과제 ID · 이름 · 종류 · 만료일 · 과제원 · CPU · 메모리 · 디스크 · 이미지 · pip · 일정 정도임

### 5-3. 신규 생성 예

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-TASK41-20261201093000-7F3A",
  "requested_by": "user01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0101", "approved_at": "2026-12-01T00:30:00Z"},
  "action": "CREATE",
  "document_version": 1,
  "task": {"name": "task41", "display_name": "고객 이탈 분석", "expires_on": "2027-06-30", "origin": "NEW"},
  "identity": {
    "group_email": "pgrp-gcp-dev-task41@sonmap.net", "manage_group": true,
    "members": ["user01@sonmap.net", "user02@sonmap.net"],
    "jupyter_gsa": {"email": "sa-sbx-task41-notebook-1-user@gcp-sbx-edp-task41.iam.gserviceaccount.com", "create": true}
  },
  "project": {"manage": true, "project_id": "gcp-sbx-edp-task41", "create_project": true,
              "project_name": "Sandbox task41", "billing_account": "<결제 계정 ID>", "folder_id": "<폴더 ID>"},
  "data": {"manage": true, "bigquery_dataset": "task41_main", "gcs_bucket": "gcp-sbx-edp-task41-data"},
  "workload": {
    "area": "general", "namespace": "sbx-general-task41", "running": true,
    "cpu": 4, "memory_gib": 16,
    "storage": {"size_gb": 100, "zone": "asia-northeast3-a"},
    "containers": [{"name": "jupyter", "image": "<저장소>/<이미지>@sha256:<digest>",
                    "hub_port": 8081, "host": "sbx.sonmap.net", "base_path": "/general/task41/"}],
    "packages": {"pip": ["pandas==2.2.2"]},
    "schedule": {"stop": "20:00"}
  }
}
```

### 5-4. 변경 · 종료 방법

| 순서 | 작업 |
|---|---|
| 1 | `GET /tasks/task41` → 응답의 `document` 를 꺼냄 |
| 2 | 봉투 6개 항목 (`schema_version` · `request_id` · `approval` · `action` · `document_version` · `requested_by`) 을 지움 |
| 3 | 값을 고침 — 예: `workload.memory_gib` 16 → 32, 종료는 `workload.running` = false |
| 4 | 봉투를 새로 채움 — 새 `request_id` · `action` = `UPDATE` · `document_version` = 읽은 값 + 1 · `approval` · `requested_by` |
| 5 | ① 업로드 → ② 호출 (실행 여부 · 일정만 바뀌면 200, 그 외는 202) |

### 5-5. 일괄 종료 예

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-SCALE-20261201110000-A1B2",
  "requested_by": "ops01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0200", "approved_at": "2026-12-01T11:00:00Z"},
  "action": "SCALE",
  "workload": {"running": false},
  "tasks": ["task01", "task02"]
}
```

`"tasks"` 대신 `"selector": {"all": true}` 또는 `{"area": "sa"}` 를 쓸 수 있음

## 6. 요청 방법 (API)

| 호출 | 용도 | 응답 |
|---|---|---|
| `POST /provision` `{"request_id"}` | ② 처리 요청 | 200 바로 적용 · 202 접수 · 400 거절 |
| `GET /requests/{요청번호}` | ③ 결과 조회 | `status` · `urls[]` · `stages[]` · `error` · `warnings` |
| `GET /tasks` | 과제 목록 (실행 여부 · URL · 일정) | `tasks[]` |
| `GET /tasks/{과제}` | 현재 과제 문서 | `document` · `summary` |
| `GET /tasks/{과제}/resources` | 실행 중 Pod · 자원 · 시작 시각 | `pods[]` · `requested` |
| `GET /images` · `GET /gpus` | 이미지 목록 (digest) · GPU 목록 (가격 · 존) | 선택 목록용 |

인증

| 항목 | 값 |
|---|---|
| 헤더 | `Authorization: Bearer <ID 토큰>` |
| ID 토큰의 audience | Provisioner 주소 (Cloud Run URL) |
| 토큰 유효 시간 | 1시간 · 45분마다 새로 받기 권장 |
| 호출 계정 권한 | Cloud Run `roles/run.invoker` · 요청 버킷 `roles/storage.objectCreator` (플랫폼 담당이 부여) |
| 계정 연결 | 포탈 서버가 GCP VM 이면 VM 에 서비스 계정 연결 (키 파일 없음 · 권장) · GCP 밖이면 Workload Identity Federation |

상태 값과 화면 처리

| `status` | 화면 표시 | 조회 |
|---|---|---|
| `REJECTED` (포탈 전용 · ② 가 400) | 거절 · 사유 표시 | 종료 |
| `WAITING` | 배포 대기 (`queue_position` 번째) | 계속 |
| `ACCEPTED` · `QUEUED` · `RUNNING` | 진행 중 (`stages` 로 단계 표시) | 계속 |
| `SUCCEEDED` | 완료 · `urls[]` 안내 · `warnings` 있으면 경고 | 종료 |
| `FAILED` | 실패 · `error.message` 표시 | 종료 |
| `PARTIAL` · `DISPATCHED` · `SUPERSEDED` | 일부 실패 · 과제별로 넘김 · 더 새 변경으로 합쳐짐 | 종료 |

걸리는 시간 (시험 환경): 신규 20 ~ 30분 · 규격 변경 10 ~ 15분 · 시작 · 종료 수 초 · 이미지 5 ~ 15분

## 7. Java 로 개발하기

Java 로 개발 가능함 · 필요한 것은 HTTPS 호출 · GCS 업로드 · JSON 처리 · 주기 실행뿐임

| 용도 | 권장 (Java 17 · Spring Boot 3 기준) |
|---|---|
| ID 토큰 | `com.google.auth:google-auth-library-oauth2-http` |
| GCS 업로드 | `com.google.cloud:google-cloud-storage` |
| HTTP 호출 | JDK `java.net.http.HttpClient` 또는 Spring `RestClient` |
| JSON | Jackson (`ObjectNode` 로 과제 문서를 통째로 다룸) |
| JSON 규격 검사 (선택) | `com.networknt:json-schema-validator` + 규격 파일 3개 |
| ③ 조회 반복 | Spring `@Scheduled` (30 ~ 60초) |
| DB | PostgreSQL · `jsonb` 컬럼 · Flyway 로 스키마 관리 |
| API 모델 생성 (선택) | `openapi.json` 을 OpenAPI Generator 에 넣어 클라이언트 생성 |

```xml
<dependency><groupId>com.google.auth</groupId><artifactId>google-auth-library-oauth2-http</artifactId></dependency>
<dependency><groupId>com.google.cloud</groupId><artifactId>google-cloud-storage</artifactId></dependency>
<dependency><groupId>com.fasterxml.jackson.core</groupId><artifactId>jackson-databind</artifactId></dependency>
<dependency><groupId>org.postgresql</groupId><artifactId>postgresql</artifactId></dependency>
```

버전은 `com.google.cloud:libraries-bom` 으로 맞춤

### 7-1. 연동 클라이언트 (참조 코드를 Java 로 옮긴 것)

```java
public class SandboxClient {
    private static final Set<String> FINAL =
        Set.of("SUCCEEDED", "FAILED", "PARTIAL", "DISPATCHED", "SUPERSEDED", "NOT_FOUND");
    private static final List<String> ENVELOPE = List.of(
        "schema_version", "request_id", "approval", "action", "document_version", "requested_by");

    private final String url;            // Provisioner 주소 (끝의 / 없이)
    private final String bucket;         // 요청 버킷
    private final ObjectMapper json = new ObjectMapper();
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    private final Storage storage = StorageOptions.getDefaultInstance().getService();
    private final IdTokenCredentials idToken;

    public SandboxClient(String provisionerUrl, String requestBucket) throws IOException {
        this.url = provisionerUrl.replaceAll("/+$", "");
        this.bucket = requestBucket;
        // 서버에 연결된 서비스 계정 (Application Default Credentials) 으로 ID 토큰 발급
        GoogleCredentials adc = GoogleCredentials.getApplicationDefault();
        this.idToken = IdTokenCredentials.newBuilder()
            .setIdTokenProvider((IdTokenProvider) adc)
            .setTargetAudience(this.url)
            .build();
    }

    private String bearer() throws IOException {
        idToken.refreshIfExpired();
        return "Bearer " + idToken.getAccessToken().getTokenValue();
    }

    /** ① 업로드: 같은 요청번호가 이미 있으면 StorageException(412) */
    public void upload(ObjectNode request) throws IOException {
        String id = request.get("request_id").asText();
        BlobInfo blob = BlobInfo.newBuilder(BlobId.of(bucket, "approved/" + id + "/request.json"))
            .setContentType("application/json").build();
        storage.create(blob, json.writeValueAsBytes(request), Storage.BlobTargetOption.doesNotExist());
    }

    /** ② 처리 요청: 200 바로 적용 · 202 접수 · 400 거절(SandboxRejected) */
    public JsonNode provision(String requestId) throws IOException, InterruptedException {
        HttpRequest call = HttpRequest.newBuilder(URI.create(url + "/provision"))
            .timeout(Duration.ofMinutes(5))
            .header("Authorization", bearer()).header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(
                json.writeValueAsString(Map.of("request_id", requestId)))).build();
        HttpResponse<String> answer = http.send(call, HttpResponse.BodyHandlers.ofString());
        JsonNode body = json.readTree(answer.body());
        if (answer.statusCode() == 400) throw new SandboxRejected(body.path("error").asText());
        if (answer.statusCode() != 200 && answer.statusCode() != 202)
            throw new IOException("provision HTTP " + answer.statusCode());   // 같은 번호로 다시 호출 가능
        return body;
    }

    /** ③ 결과 조회 */
    public JsonNode requestStatus(String requestId) throws IOException, InterruptedException {
        return get("/requests/" + requestId);
    }

    /** 현재 과제 문서 */
    public ObjectNode taskDocument(String task) throws IOException, InterruptedException {
        return (ObjectNode) get("/tasks/" + task).get("document");
    }

    /** 고친 과제 문서를 UPDATE 요청으로 만듦 */
    public ObjectNode asUpdate(ObjectNode edited, String requestedBy, String approvalId) {
        int version = edited.path("document_version").asInt(0);
        ObjectNode update = edited.deepCopy();
        ENVELOPE.forEach(update::remove);
        update.put("schema_version", "2.1");
        update.put("request_id", newRequestId(edited.path("task").path("name").asText()));
        update.put("action", "UPDATE");
        update.put("requested_by", requestedBy);
        update.put("document_version", version + 1);
        update.putObject("approval").put("status", "APPROVED").put("approval_id", approvalId)
            .put("approved_at", Instant.now().truncatedTo(ChronoUnit.SECONDS).toString());
        return update;
    }

    public static String newRequestId(String label) {
        String stamp = DateTimeFormatter.ofPattern("yyyyMMddHHmmss").withZone(ZoneOffset.UTC).format(Instant.now());
        String random = String.format("%04X", ThreadLocalRandom.current().nextInt(0x10000));
        return "REQ-" + label.toUpperCase().replaceAll("[^A-Z0-9]", "") + "-" + stamp + "-" + random;
    }

    public static boolean isFinal(String status) { return FINAL.contains(status); }

    private JsonNode get(String path) throws IOException, InterruptedException {
        HttpRequest call = HttpRequest.newBuilder(URI.create(url + path))
            .timeout(Duration.ofSeconds(60)).header("Authorization", bearer()).GET().build();
        HttpResponse<String> answer = http.send(call, HttpResponse.BodyHandlers.ofString());
        if (answer.statusCode() == 404) return json.createObjectNode().put("status", "NOT_FOUND");
        if (answer.statusCode() != 200) throw new IOException("GET " + path + " HTTP " + answer.statusCode());
        return json.readTree(answer.body());
    }
}
```

`SandboxRejected` 는 400 거절 사유를 담는 예외로, 포탈에서 `RuntimeException` 을 상속해 정의함

### 7-2. 사용 예: 메모리 변경

```java
ObjectNode document = client.taskDocument("task41");                 // 현재 문서 읽기
((ObjectNode) document.get("workload")).put("memory_gib", 32);       // 값 수정
ObjectNode request = client.asUpdate(document, loginUser, approvalId);
String requestId = request.get("request_id").asText();

requestRepository.insert(requestId, "UPDATE", "task41", loginUser, "CREATED", request);   // DB 먼저 저장
try {
    client.upload(request);                                           // ①
    JsonNode answer = client.provision(requestId);                    // ②
    requestRepository.updateResult(requestId, answer.get("status").asText(), answer);
} catch (SandboxRejected rejected) {
    requestRepository.updateResult(requestId, "REJECTED", rejected.getMessage());   // 사유를 화면에 표시
}
```

### 7-3. 결과 조회 스케줄러

```java
@Scheduled(fixedDelay = 30_000)
public void followRequests() {
    for (SandboxRequest row : requestRepository.findUnfinished()) {   // 종료 상태가 아닌 요청
        try {
            JsonNode status = client.requestStatus(row.requestId());  // ③
            requestRepository.updateResult(row.requestId(), status.get("status").asText(), status);
            if ("SUCCEEDED".equals(status.get("status").asText())) taskSync.refresh(row.task());   // 과제 사본 갱신
        } catch (Exception error) {
            log.warn("조회 실패 {} — 다음 주기에 다시 시도", row.requestId(), error);
        }
    }
}
```

- WAS 가 여러 대면 스케줄러가 겹치지 않게 함 (ShedLock 또는 DB `SELECT … FOR UPDATE SKIP LOCKED`)
- 1시간이 넘도록 끝나지 않은 요청은 화면에 "지연" 으로 표시하고 플랫폼 담당에게 요청번호 전달

## 8. PostgreSQL 구성

원칙

- 플랫폼은 SQL DB 를 쓰지 않음 · 포탈 DB 는 포탈만 읽고 씀
- 꼭 필요한 것은 **요청 이력** (요청번호 · JSON 원본 · 상태 · 결과) 과 **과제원 매핑** 두 가지임
- 과제 표는 `GET /tasks` 결과의 사본임 · 주기적으로 통째로 다시 채움 · 과제 규격을 포탈 DB 에서 고치지 않음
- JSON 은 `jsonb` 로 저장함 (요청 원본과 마지막 응답을 그대로 보관)

```mermaid
erDiagram
  sbx_application ||--o| sbx_request : "승인 후 CREATE 요청"
  sbx_task ||--o{ sbx_request : "대상 과제"
  sbx_task ||--o{ sbx_task_member : "과제원"
  sbx_request ||--o{ sbx_schedule_run : "예약 실행"
  sbx_application {
    bigint application_id PK
    text task_code
    text status "DRAFT REQUESTED APPROVED REJECTED"
    jsonb form "신청 양식 입력값"
    text requested_by
    text approver
    text request_id FK
  }
  sbx_request {
    text request_id PK
    text action
    text task
    text requested_by
    text status
    jsonb payload "요청 JSON 원본"
    jsonb result "마지막 응답"
    timestamptz created_at
    timestamptz updated_at
  }
  sbx_task {
    text task PK
    text area
    text display_name
    boolean running
    jsonb summary "GET /tasks 요약"
    timestamptz synced_at
  }
  sbx_task_member {
    text task PK
    text email PK
  }
  sbx_schedule_run {
    text task PK
    date day PK
    text kind PK "start stop"
    text request_id FK
  }
```

```sql
-- 신청서: 승인 전 단계 (포탈 고유 업무)
CREATE TABLE sbx_application (
    application_id bigserial PRIMARY KEY,
    task_code      text        NOT NULL UNIQUE,          -- 과제 ID (중복확인 대상)
    status         text        NOT NULL,                 -- DRAFT · REQUESTED · APPROVED · REJECTED
    form           jsonb       NOT NULL,                 -- 분석목적 · 활용계획 · 인원 · 규격 등 화면 입력값
    requested_by   text        NOT NULL,
    approver       text,
    reject_reason  text,
    request_id     text,                                 -- 승인 후 보낸 CREATE 요청번호
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

-- 요청 이력: 플랫폼에 보낸 모든 요청 (연동의 핵심)
CREATE TABLE sbx_request (
    request_id   text        PRIMARY KEY,                -- REQ-...
    action       text        NOT NULL,                   -- CREATE · UPDATE · SCALE · BUILD_IMAGE · ARCHIVE ...
    task         text        NOT NULL DEFAULT '',        -- 대상 과제 (일괄 · 이미지는 빈 값)
    requested_by text        NOT NULL,
    status       text        NOT NULL,                   -- CREATED · REJECTED · WAITING · RUNNING · SUCCEEDED · FAILED ...
    note         text        NOT NULL DEFAULT '',        -- 화면 표시용 요약 (예: 메모리 16 → 32)
    payload      jsonb       NOT NULL,                   -- 보낸 요청 JSON 원본
    result       jsonb       NOT NULL DEFAULT '{}',      -- 마지막 응답 JSON
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sbx_request_task_idx   ON sbx_request (task, created_at DESC);
CREATE INDEX sbx_request_open_idx   ON sbx_request (status)
    WHERE status NOT IN ('SUCCEEDED','FAILED','PARTIAL','REJECTED','DISPATCHED','SUPERSEDED');

-- 과제 사본: GET /tasks 로 다시 채움 (기준은 플랫폼 과제 문서)
CREATE TABLE sbx_task (
    task         text        PRIMARY KEY,
    area         text        NOT NULL,
    display_name text        NOT NULL,
    compute      text        NOT NULL,                   -- gke · vm
    running      boolean     NOT NULL,
    summary      jsonb       NOT NULL,                   -- urls · schedule · document_version · pods
    synced_at    timestamptz NOT NULL
);

-- 과제원 매핑: "내 과제만 보기" · 변경 권한 검사에 사용
CREATE TABLE sbx_task_member (
    task  text NOT NULL,
    email text NOT NULL,
    PRIMARY KEY (task, email)
);
CREATE INDEX sbx_task_member_email_idx ON sbx_task_member (email);

-- 예약 실행 기록: 같은 날 같은 시작 · 종료를 두 번 보내지 않게 함
CREATE TABLE sbx_schedule_run (
    task       text NOT NULL,
    day        date NOT NULL,
    kind       text NOT NULL,                            -- start · stop
    request_id text NOT NULL,
    PRIMARY KEY (task, day, kind)
);
```

| 표 | 쓰는 때 | 비고 |
|---|---|---|
| `sbx_application` | 신청 · 임시 저장 · 승인 | 기존 포탈의 결재 체계가 있으면 그것으로 대체 |
| `sbx_request` | ① 전에 INSERT · ② ③ 응답으로 UPDATE | 감사 추적 겸용 · 삭제하지 않음 |
| `sbx_task` · `sbx_task_member` | 요청 성공 직후 + 5 ~ 10분마다 `GET /tasks` 로 동기화 | 과제원은 과제 문서 `identity.members` 에서 채움 |
| `sbx_schedule_run` | 예약 실행기를 포탈이 맡을 때만 | 실행 주체를 플랫폼으로 옮기면 불필요 (결정 필요) |

- 사용자 · 역할 표는 사내 SSO · 기존 포탈 사용자 체계를 그대로 씀 (새로 만들지 않음)
- 시험 포탈의 실제 표는 가이드 9-1 과 시험 포탈 `/api-docs` 화면 참고

## 9. 화면과 API 대응

| 포탈 화면 | 읽기 | 쓰기 (`action`) | 화면 정의 |
|---|---|---|---|
| 과제 목록 | `sbx_task` (사본) | 시작 · 종료 `UPDATE` · 일괄 `SCALE` | ② |
| 과제 상세 · 자원 현황 | `GET /tasks/{과제}` · `/resources` | — | ③ ⑥ ⑦ |
| 과제 신청 | `GET /images` · `/gpus` | `CREATE` | ⑨ ~ ⑬ |
| 과제 변경 | `GET /tasks/{과제}` · `/images` · `/gpus` | `UPDATE` | ④ ⑤ |
| 요청 이력 · 요청 상세 | `sbx_request` · `GET /requests/{번호}` | — | ⑮ |
| 이미지 | `GET /images` | `BUILD_IMAGE` | ⑭ |
| 종료 · 보관 · 삭제 | — | `ARCHIVE` · `DELETE` | ⑧ |
| 과제 이전 | `GET /images` | `CREATE` (`task.origin` = `MIGRATED`) | ⑯ |

## 10. 개발 순서 (권장)

| 단계 | 내용 | 완료 기준 |
|---|---|---|
| 1 | 연동 값 수령 · 호출 계정 연결 | 포탈 서버에서 `GET /tasks` 가 200 |
| 2 | 연동 클라이언트 (7-1) · `sbx_request` 표 | 시험 과제 종료 · 시작이 화면에서 됨 (200 바로 적용) |
| 3 | 결과 조회 스케줄러 · 요청 이력 화면 | 규격 변경 요청이 `SUCCEEDED` 까지 표시됨 |
| 4 | 과제 목록 · 상세 · 과제 사본 동기화 | 내 과제만 보임 · 접속 URL 링크 |
| 5 | 과제 신청 (이름 규칙 · `CREATE`) · 승인 | 신규 과제 생성 후 노트북 접속 |
| 6 | 변경 · 일정 · pip · 이미지 · GPU | 가이드 5장 기능별 확인 |
| 7 | 일괄 · 보관 · 이전 · 운영 화면 | 운영자 시나리오 확인 |

시험 방법

| 항목 | 방법 |
|---|---|
| 시험 환경 | 플랫폼 담당이 시험용 Provisioner 주소 · 요청 버킷 · 호출 계정 제공 |
| 호출 확인 | Postman 에 `openapi.json` 가져오기 · ID 토큰은 `gcloud auth print-identity-token --audiences=<Provisioner 주소>` |
| JSON 확인 | 규격 파일 (JSON Schema) 로 포탈에서 먼저 검사 · `examples/` 와 비교 |
| 동작 비교 | 시험 포탈에서 같은 작업을 하고 요청 이력의 JSON 과 비교 |

## 11. 시작 전에 받을 값 · 정할 것

| 구분 | 항목 | 담당 |
|---|---|---|
| 받을 값 | Provisioner 주소 · 요청 버킷 이름 · 과제 종류 목록 · 이름 규칙 · 허용 이미지 저장소 · 결제 계정 · 폴더 ID | 플랫폼 → 포탈 |
| 받을 값 | 호출 서비스 계정과 권한 부여 | 플랫폼 → 포탈 |
| 정할 것 | 포탈 서버 위치와 인증 방식 (GCP VM / 사내 서버 + Workload Identity Federation) | 포탈 · 보안 |
| 정할 것 | Cloud Run 수신 범위 (공개 + IAM / 내부 전용) 와 포탈 서버의 네트워크 경로 | 플랫폼 · 네트워크 |
| 정할 것 | 예약 시작 · 종료 실행 주체 (포탈 스케줄러 / 플랫폼) | 포탈 · 플랫폼 |
| 정할 것 | 결과 전달 방식 (포탈이 조회 — 현재 / 플랫폼이 통지) | 포탈 · 플랫폼 |
| 정할 것 | 승인 절차와 기존 결재 체계 연결 | 포탈 |

## 12. 자주 하는 실수

| 증상 | 원인 | 해결 |
|---|---|---|
| ② 가 401 · 403 | ID 토큰의 audience 가 Provisioner 주소와 다름 · 호출 계정에 `run.invoker` 없음 | audience 를 Cloud Run URL 로 · 권한 요청 |
| 업로드 403 | 호출 계정에 요청 버킷 `objectCreator` 없음 | 권한 요청 |
| 업로드 412 | 같은 요청번호를 다시 씀 | 새 번호 발급 |
| 400 `document_version` | 읽은 뒤 다른 변경이 먼저 적용됨 | 다시 읽고 고쳐서 재요청 |
| 변경 후 항목이 사라짐 | 바꾼 항목만 보냄 | 문서 전체를 보냄 |
| 400 이미지 형식 | 태그 주소 (`:v1`) 를 넣음 | `GET /images` 의 `@sha256:` 주소 사용 |
| 시작을 눌렀는데 `WAITING` | 같은 과제의 다른 변경이 배포 중 | 앞 배포가 끝나면 자동 적용됨 · 계속 조회 |
| 화면은 실행 중인데 접속 안 됨 | 과제 사본이 오래됨 | `GET /tasks` 동기화 주기 확인 |
| `SUCCEEDED` 인데 패키지가 없음 | pip 설치만 실패 (`warnings`) | 경고 표시 · 패키지 이름 · 저장소 주소 확인 |
