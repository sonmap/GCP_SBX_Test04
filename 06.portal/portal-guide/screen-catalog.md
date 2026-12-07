# 시험 포탈 화면 정의 (구현 내용)

기준: 시험 포탈 (infra-son01 · 06.portal), 릴리스 git-914d422857ef, 2026-12-07 화면
썸네일: `screens/thumbs/` (가로 480px) · 원본: `screens/` · 전체 모음: `screens/00-thumbnails.png`
요구 번호: [requirements-matching.md](requirements-matching.md) 의 Q (사전 검토) · S (사용자 시나리오) · 남은 차이 번호
썸네일을 누르면 원본 화면이 열림

<a href="screens/00-thumbnails.png"><img src="screens/00-thumbnails.png" width="720" alt="전체 화면 모음"></a>

## 화면 목록

| 화면 | 이름 | 메뉴 | 사용자 | 주요 호출 |
|---|---|---|---|---|
| ① | 노트북 GPU 확인 | 과제 URL (JupyterLab) | 과제원 | — (Pod 안) |
| ② | Sandbox 목록 | Sandbox | 운영자 · 과제원 | GET /tasks · UPDATE (running) · SCALE |
| ③ | 과제 상세 | Sandbox › 과제 | 운영자 · 과제원 | GET /tasks/{task} · /resources |
| ④ | 과제 변경 (자원 · 이미지 · pip · GPU) | 과제 › 변경 | 운영자 · 과제원 | UPDATE · GET /images · /gpus |
| ⑤ | 과제 변경 (VM 호환 · 시작/종료 시간) | 과제 › 변경 | 운영자 | UPDATE (schedule · env · hosts) |
| ⑥ | 데이터 관리 | 과제 › 데이터 관리 | 운영자 | GET /tasks/{task} · /resources |
| ⑦ | GCP 권한 · 분석 모형 · 진행 현황 | 과제 | 운영자 · 과제원 | GET /tasks/{task} · GET /requests |
| ⑧ | 종료 · 보관 · 삭제 | 과제 › 종료·보관 | 운영자 | ARCHIVE · DELETE |
| ⑨ | 과제 신청 (기본 정보) | 과제 신청 | 신청자 | 포탈 DB (임시 저장 · 승인 요청) |
| ⑩ | 과제 신청 (인원 · Jupyter Hub) | 과제 신청 | 신청자 | 포탈 DB |
| ⑪ | 과제 신청 (플랫폼 설정) | 과제 신청 | 운영자 | CREATE |
| ⑫ | 과제 신청 (이미지 · GPU · GPU VM) | 과제 신청 | 운영자 | CREATE · GET /gpus |
| ⑬ | 과제 신청 (GPU 가격 · 시작/종료 시간) | 과제 신청 | 운영자 | CREATE (schedule) |
| ⑭ | 이미지 | 이미지 | 운영자 | GET /images · /image-repositories · BUILD_IMAGE |
| ⑮ | 요청 이력 | 요청 이력 | 운영자 | GET /requests/{id} |
| ⑯ | 과제 이전 | 과제 이전 | 운영자 | 점검 → CREATE (origin MIGRATED) |
| ⑰ | 운영 점검 | 운영 점검 | 운영자 | GET /queue · /tick · /alb/check · /drift · UPGRADE |
| ⑱ | API 명세 | API 명세 | 포탈 개발자 | — (OpenAPI 파일) |

---

## ① 노트북 GPU 확인

<a href="screens/01-gpu-l4-nvidia-smi.png"><img src="screens/thumbs/01-gpu-l4-nvidia-smi.png" width="360"></a>

**정의** 과제 Pod 에 장착한 GPU 를 과제원이 노트북에서 확인하는 화면

**구현 내용**
- 과제 Pod 에 NVIDIA L4 1장 장착 (Autopilot GPU 노드 자동 할당)
- 드라이버 580.178.04 · CUDA 13.0 · 메모리 23,034MiB 확인
- 접속 경로: https://sbx.sonmap.net/general/task01/user/<이메일>/lab (내부 ALB → JupyterHub)
- 노트북 환경 변수에 GPU 경로 자동 추가 (0c7017a · 재확인 필요)

**관련 요구** Q3-4 · S4 · 남은 차이 6

---

## ② Sandbox 목록

<a href="screens/02-sandbox-list.png"><img src="screens/thumbs/02-sandbox-list.png" width="360"></a>

**정의** 전체 과제를 한눈에 보고 시작 · 종료 · 접속하는 첫 화면

**구현 내용**
- 검색: 진행단계 · 요청일 기간 · 과제코드 · Sandbox명 · 부서 · 관리자
- 목록 열: 번호 · 과제코드 · Sandbox명 · 수행부서 · 대표관리자 · 대행여부 · 분석데이터유형 · 요청일 · 과제진행단계 · 디스크 존 · GPU · Jupyter 상태 · 접속
- 과제별 시작 · 종료 버튼 (빌드 없이 수 초 안에 적용)
- 열기: 과제 접속 URL
- 일괄 시작 · 종료: 선택 과제 · 전체 · 종류별, 자동 종료 예외 과제 포함 여부, 사유
- 목록 새로 읽기 (과제 문서 · 요청 상태 다시 읽기)

**관련 요구** S1 · S2 · S16 · S18 · S21

---

## ③ 과제 상세

<a href="screens/03-task-detail.png"><img src="screens/thumbs/03-task-detail.png" width="360"></a>

**정의** 과제 한 건의 신청 정보와 현재 상태를 보는 화면

**구현 내용**
- 기본정보: 대표관리자 · 사업부서 · 분석데이터유형 · 분석 기간 · 종류 (영역) · Sandbox명 · 과제 목적 · 활용 계획 · 첨부파일
- 과제 인원: 역할 · 이메일 · 부서 · 대행관리자 · 만료일
- Sandbox 정보: 상태 (실행 중) · 방식·규격 (jupyter 2 vCPU / 16 GB · GPU 없음) · 문서 버전 (48 · 마지막 요청 번호)
- 데이터 디스크 크기 · 존, 이 존에서 쓸 수 있는 GPU (L4) 와 존 제약 안내
- 접속 URL · 종료 버튼 · 자원 현황 보기 (실행 중 Pod · 요청 자원 · 시작 시각)
- 바로가기: 기본 정보 · 과제 인원 · Sandbox 정보 · 데이터 관리 · 분석 모형 · 진행 현황 · 종료·보관

**관련 요구** S2 · S3 · S8 · S10 · S17 · Q3-2

---

## ④ 과제 변경 (자원 · 이미지 · pip · GPU)

<a href="screens/04-task-change.png"><img src="screens/thumbs/04-task-change.png" width="360"></a>

**정의** 실행 중인 과제의 규격 · 이미지 · 패키지 · GPU 를 바꾸는 화면

**구현 내용**
- 실행 체크 (시작 · 종료)
- CPU · 메모리 (GiB) · 디스크 (GB, 증설만)
- 이미지: 목록에서 선택 (현재 이미지 표시) 또는 digest 주소 직접 입력 · "파이썬 버전은 이미지로 바꿈" 안내
- pip 패키지 (한 줄에 하나) · pip 도 최신으로 · 패키지 저장소 주소 (폐쇄망)
- GPU 모델 · 개수 · 예상 비용, GPU 가격표 (메모리 · 머신 · 서울 존 · 선택 가능 개수 · 시간당 · 월 · 용도 · 상태)
- GPU 를 바꾸거나 빼면 Pod 재시작 · 데이터 디스크 유지 안내
- 바뀐 항목만 UPDATE 로 보내고, 바뀐 단계만 배포 (50-workload)

**관련 요구** S8 · S11 · S13 · S23 · Q3-2 · Q3-4 · Q4-2 · Q4-3

---

## ⑤ 과제 변경 (VM 호환 · 시작/종료 시간)

<a href="screens/05-task-change-schedule.png"><img src="screens/thumbs/05-task-change-schedule.png" width="360"></a>

**정의** VM 에서 옮긴 과제의 실행 환경과 자동 시작 · 종료 일정을 정하는 화면

**구현 내용**
- VM 이전 호환 · 노트북 환경 (접기): 환경 변수 · hosts · hostname · 노트북 pip 위치 · 공용 pip 폴더 · 과제 GCS 연결
- 과제원 이메일 (과제 그룹 구성원)
- 자동 시작 (HH:MM) · 자동 종료 (HH:MM, 기본 20:00) · 적용 요일
- 자동 종료 예외 만료일 · 예외 사유
- 전체 단계 다시 적용 (손으로 고친 설정을 되돌릴 때만)
- 실행 여부 · 시간만 바꾸면 바로 적용, 그 외는 바뀐 단계만 배포 안내

**관련 요구** S19 · S14 · 남은 차이 5

---

## ⑥ 데이터 관리

<a href="screens/06-data-management.png"><img src="screens/thumbs/06-data-management.png" width="360"></a>

**정의** 과제에 만들어진 GCP 자원 · 접속 정보 · 사용자 계정을 한 표로 보는 화면

**구현 내용**
- 자원: 프로젝트 · 그룹 (이름 · 구성원 수) · 노트북 서비스 계정 · BigQuery 데이터셋 · GCS 버킷 · GKE Namespace
- 접속 URL · 접속 IP (DNS 조회) · Pod IP (조회 버튼) · 스펙 (규격 · 디스크 · GPU · 노트북 pip 위치)
- 관리 열: 플랫폼이 생성 · 종류 · 내부 ALB 경로
- 사용자 (노트북 계정): 이메일 · 노트북 계정 · 홈 폴더 (데이터 디스크)
- GCP 권한 (플랫폼이 부여): 누구 · 대상 · 역할 · 단계 (30-project-iam · 40-data · 50-workload)

**관련 요구** Q1-2 · Q2-1 · Q2-2 · S3 · S21

---

## ⑦ GCP 권한 · 분석 모형 · 진행 현황

<a href="screens/07-iam-model-history.png"><img src="screens/thumbs/07-iam-model-history.png" width="360"></a>

**정의** 과제의 권한 · 실행 이미지 · 변경 이력을 확인하는 화면

**구현 내용**
- GCP 권한 (계속): 노트북 서비스 계정의 GCS · BigQuery 권한, KSA → GSA Workload Identity
- 다른 프로젝트 BigQuery 읽기는 과제 문서 `data.datalake_datasets` 로 추가 안내
- 분석 모형: Pod · 컨테이너 · 이미지 (digest) · pip 패키지 · 실행 방식 (플랫폼 JupyterHub)
- 진행 현황: 요청 번호 · 종류 · 상태 · 요청자 · 내용 (시작 · 종료 · 바뀐 항목) · 시각

**관련 요구** S5 · S9 · S13 · S22 · Q2-2 · Q4-2

---

## ⑧ 종료 · 보관 · 삭제

<a href="screens/08-archive-delete.png"><img src="screens/thumbs/08-archive-delete.png" width="360"></a>

**정의** 끝난 과제를 보관하거나 삭제하는 화면

**구현 내용**
- 종료·보관: 중지 → 데이터 디스크 스냅샷 → ALB 경로 제거 · 전부 남음 (복원 가능)
- 삭제: 보관 + 백엔드 · Deployment · Service 삭제, 워크로드 배포 기록 해제 (ABANDON) · 프로젝트 · 그룹 · BigQuery · GCS · 디스크 · 스냅샷은 남음
- 사유 입력 · 삭제 확인 (과제 ID 입력) · 스냅샷 먼저 만들기 선택

**관련 요구** Q1-5 · S17 · 남은 차이 9

---

## ⑨ 과제 신청 (기본 정보)

<a href="screens/09-new-basic.png"><img src="screens/thumbs/09-new-basic.png" width="360"></a>

**정의** 고객 신청 양식의 기본 항목을 받는 화면

**구현 내용**
- 과제 코드 (영문 소문자 3~20자 · 중복확인) · Sandbox명 · 분석 데이터 유형 (MNO · MVNO · 타사)
- 분석목적 · 활용계획 · 분석 기간 (종료일 = 과제 만료일) · 사업 부서 · 종류 (영역)
- 첨부파일 목록 (시험 포탈은 저장하지 않음)
- 임시 저장 · 승인 요청 · 목록

**관련 요구** S4 · 남은 차이 2 · 10

---

## ⑩ 과제 신청 (인원 · Jupyter Hub)

<a href="screens/10-new-members-hub.png"><img src="screens/thumbs/10-new-members-hub.png" width="360"></a>

**정의** 과제 인원과 분석 환경 규격을 받는 화면

**구현 내용**
- 대표관리자 · 사업 부서 · 과제 인원 (이메일 · 부서 · 대행 여부) 추가 · 삭제 · 허용 도메인 안내
- Jupyter Hub 사용 여부 (BigQuery Only / Jupyter Hub) · Slot
- vCPU · MEM (vCPU 의 1~8배) · Disk 선택 · 발의 후 증설 가능 안내
- 플랫폼 설정: 신청 유형 (신규 과제 / 이전 과제)
- 자동으로 만들어지는 자원 이름 미리 보기 (그룹 · 프로젝트 · 서비스 계정)

**관련 요구** S4 · S6 · Q1-4 · Q2-1

---

## ⑪ 과제 신청 (플랫폼 설정)

<a href="screens/11-new-platform.png"><img src="screens/thumbs/11-new-platform.png" width="360"></a>

**정의** 운영자가 분석 환경의 방식 · 위치 · 형식을 정하는 화면

**구현 내용**
- 자동 생성 자원: 그룹 · 프로젝트 · 서비스 계정 · BigQuery · GCS · Namespace · 접속 주소
- 방식 (GKE Pod / GPU VM) · 영역 (데이터 디스크 존 · 그 존의 GPU)
- 신청 형식: 1 Pod·1 컨테이너 / 1 Pod·여러 컨테이너 (최대 9) / 사용자별 Pod (최대 20) · 접속 주소 · 디스크 비교표
- 이미지 (digest, 비우면 기본) · pip 패키지

**관련 요구** S4 · S6 · S7 · S15 · Q2-1 · 남은 차이 1

---

## ⑫ 과제 신청 (이미지 · GPU · GPU VM)

<a href="screens/12-new-image-gpu-vm.png"><img src="screens/thumbs/12-new-image-gpu-vm.png" width="360"></a>

**정의** 패키지 · 실행 방식 · GPU 를 정하는 화면

**구현 내용**
- pip 도 최신으로 · 패키지 저장소 주소 · 실행 방식 (고급 · 기존 이미지를 그대로 쓸 때)
- GPU (GKE Pod): 모델 · 개수 · 예상 비용 · 가격표
- VM 이전 호환 · 노트북 환경 (접기)
- GPU VM 일 때: GPU 모델 · 개수 · 머신 유형 · 부팅 이미지

**관련 요구** S4 · S15 · Q3-2 · Q3-3 · Q3-4

---

## ⑬ 과제 신청 (GPU 가격 · 시작/종료 시간)

<a href="screens/13-new-gpu-schedule.png"><img src="screens/thumbs/13-new-gpu-schedule.png" width="360"></a>

**정의** GPU 비용 안내와 자동 시작 · 종료 일정을 받는 화면

**구현 내용**
- GPU 가격표: L4 · T4 · A100 40GB · H100 80GB (메모리 · 머신 · 서울 존 · 선택 가능 개수 · 시간당 · 월 · 용도 · 상태)
- 노드 단위 과금 · 쓰지 않을 때 종료 · 디스크 존 제약 안내
- 자동 시작 · 자동 종료 (기본 20:00) · 예외 만료일 · 예외 사유 · 적용 요일

**관련 요구** S19 · Q3-2

---

## ⑭ 이미지

<a href="screens/14-images.png"><img src="screens/thumbs/14-images.png" width="360"></a>

**정의** 분석 환경 이미지를 조회하고 새로 만드는 화면

**구현 내용**
- 이미지 저장소 선택 (빌드 저장소 · 프로젝트) · 이미지 수 · 저장소 주소
- 플랫폼 이미지 보기 (기본 숨김)
- 목록: 구분 (Pod) · 이름 · 태그 · 사용 과제 · 수정 시각 · 주소 (digest) · 사용 중 이미지 굵게 표시
- 새 이미지 만들기: 이름 · 태그 · 바탕 이미지 (digest) · pip 패키지 · OS 패키지 (apt) · VM 호환 작업 (gcloud SDK · gcc 11 · 파이썬 빌드 도구)

**관련 요구** S11 · S12 · S24 · S25 · 남은 차이 7

---

## ⑮ 요청 이력

<a href="screens/15-requests.png"><img src="screens/thumbs/15-requests.png" width="360"></a>

**정의** 모든 과제의 요청과 처리 결과를 보는 화면

**구현 내용**
- 요청 번호 · 종류 (UPDATE 등) · 대상 과제 · 상태 (SUCCEEDED · FAILED · WAITING 등) · 요청자 · 내용 · 시각 (UTC)
- 내용: 시작 · 종료 · 바뀐 항목 (예: workload.cpu, workload.gpu, source.release_id)
- 상태 새로 읽기 · 요청 번호를 누르면 단계별 결과 · 빌드 로그 · 접속 주소

**관련 요구** S5 · S9 · S18 · S22

---

## ⑯ 과제 이전

<a href="screens/16-migrate.png"><img src="screens/thumbs/16-migrate.png" width="360"></a>

**정의** 기존 VM 과제를 GKE Pod 로 옮기는 화면

**구현 내용**
- 순서: ① 입력 → ② 점검 (디스크 · 이미지 · 요청 내용 확인, 변경 없음) → ③ 이전 신청 (데이터 디스크를 PV 로 붙이고 Pod 실행)
- 입력: 과제 ID · 과제 이름 · 종류 · 만료일 · 데이터 디스크 (GKE 프로젝트 PD) · 이미지 (태그 또는 digest) · 기존 프로젝트 · 기존 노트북 서비스 계정 · CPU · 메모리 · 실행 방식 · 과제원 이메일
- 지켜야 할 것: 원본 VM · 디스크 삭제 금지 · VM 과 Pod 동시 실행 금지 · PV Retain · 로그인 방식

**관련 요구** Q1-1 · Q1-2 · Q1-3 · Q1-5 · 남은 차이 9

---

## ⑰ 운영 점검

<a href="screens/17-ops.png"><img src="screens/thumbs/17-ops.png" width="360"></a>

**정의** 운영자가 플랫폼 상태를 점검하고 일괄 갱신하는 화면

**구현 내용**
- 배포 대기열: 동시 배포 상한 · 실행 중 · 대기 · 대기 목록 · 대기열 처리 · 완료 알림 (/tick, 예약 실행기가 몇 분마다 호출)
- ALB 경로 대조: 과제 문서 ↔ URL 맵 · 백엔드 · NEG 상태 비교
- 드리프트: Terraform 상태 ↔ 실제 자원 (과제 · 단계 · 결과 · 바뀔 자원), 점검 시작
- 릴리스 갱신 (UPGRADE): 최신 릴리스로 과제 다시 적용 · 대상 (전체 / 지정 과제) · 사유

**관련 요구** S19 · Q4-1

---

## ⑱ API 명세

<a href="screens/18-api-docs.png"><img src="screens/thumbs/18-api-docs.png" width="360"></a>

**정의** 실제 포탈 개발팀이 플랫폼을 호출하는 방법을 보는 화면

**구현 내용**
- 처리 순서: ① 요청 JSON 업로드 (GCS, 덮어쓰기 금지) → ② POST /provision → ③ GET /requests/{id} 조회
- 하고 싶은 일별 action · 요청 JSON · 응답 (CREATE · UPDATE · SCALE · BUILD_IMAGE)
- 인증 · 연결 값: Provisioner 주소 · ID 토큰 · 호출 계정 · 요청 버킷 · 본문 형식
- API 목록 · 요청 JSON 규격 · 상태 값 · 데이터 구조 · 포탈 DB 테이블
- OpenAPI 파일 받기 (Swagger · Postman)

**관련 요구** 남은 차이 10 (기존 포탈 연동)
