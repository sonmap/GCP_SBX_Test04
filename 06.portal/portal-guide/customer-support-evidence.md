# 요구사항 지원 확인서 (화면 근거)

- 목적: 요구사항분석 · 사용자 시나리오의 각 요구에 대해 지원 여부를 화면 캡처로 제시함
- 기준 문서: 요구사항분석_사용자시나리오_Test04_2026_1201.xlsx (시트 "요구사항분석")
- 확인 환경: Sandbox 시험 환경 (시험 포탈 · GKE Autopilot · 내부 ALB), 2026-12-07 화면
- 화면 썸네일을 누르면 원본 크기 화면이 열림 · 전체 화면 모음: `screens/00-thumbnails.png`
- 지원 여부 표기
    - 구현 (가능): 현재 화면에서 지원함
    - 일부 (현 구성 일부 · 추가 가능): 기본 기능은 지원하고 일부 보완이 남음
    - 미구현 (가능): 현재 화면 없음 · 개발 가능
    - 결정 필요 (구현 가능): 방식 결정 후 개발
    - 해당 없음 (가능): 본 프로젝트 범위 밖

## 1. 요약

| 구분 | 항목 | 구현 | 일부 | 미구현 | 결정 필요 | 해당 없음 |
|---|---|---|---|---|---|---|
| 사전 검토 사항 | 14 | 8 | 5 | 0 | 0 | 1 |
| 사용자 시나리오 | 25 | 15 | 8 | 1 | 1 | 0 |
| 계 | 39 | 23 | 13 | 1 | 1 | 1 |

<a href="screens/00-thumbnails.png"><img src="screens/00-thumbnails.png" width="640" alt="시험 포탈 화면 모음"></a>

## 2. 화면 번호

| 화면 | 이름 | 화면 | 이름 |
|---|---|---|---|
| ① | 노트북 GPU 확인 | ⑩ | 과제 신청 (인원 · Jupyter Hub) |
| ② | Sandbox 목록 | ⑪ | 과제 신청 (플랫폼 설정) |
| ③ | 과제 상세 | ⑫ | 과제 신청 (이미지 · GPU · GPU VM) |
| ④ | 과제 변경 (자원 · 이미지 · pip · GPU) | ⑬ | 과제 신청 (GPU 가격 · 시작/종료 시간) |
| ⑤ | 과제 변경 (VM 호환 · 시작/종료 시간) | ⑭ | 이미지 |
| ⑥ | 데이터 관리 | ⑮ | 요청 이력 |
| ⑦ | GCP 권한 · 분석 모형 · 진행 현황 | ⑯ | 과제 이전 |
| ⑧ | 종료 · 보관 · 삭제 | ⑰ | 운영 점검 |
| ⑨ | 과제 신청 (기본 정보) | ⑱ | API 명세 |

화면별 상세 정의: [screen-catalog.md](screen-catalog.md)

## 3. 사전 검토 사항

### 전환 대상 선정

| 번호 | 검토 질문 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| Q1-1 | 기 운영 중인 환경을 GKE 로 어떻게 이관하는가 | 구현 (가능) | ⑯<br><a href="screens/16-migrate.png"><img src="screens/thumbs/16-migrate.png" width="220"></a> | 과제 이전 화면에서 ① 입력 → ② 점검 → ③ 이전 신청<br>VM 데이터 디스크를 PV 로 연결해 Pod 실행<br>기존 프로젝트 · 서비스 계정 재사용 |
| Q1-2 | 사용자 계정별로 구분해 이관 가능한가 | 구현 (가능) | ⑥<br><a href="screens/06-data-management.png"><img src="screens/thumbs/06-data-management.png" width="220"></a> | 사용자별 노트북 계정 · 홈 폴더 (/home/jupyter/<계정>) 가 데이터 디스크에 유지됨 |
| Q1-3 | 기 구성 모델 정상 동작을 어떻게 확인하는가 | 일부 (현 구성 일부 · 추가 가능) | ⑯ ①<br><a href="screens/16-migrate.png"><img src="screens/thumbs/16-migrate.png" width="220"></a> | 이전 전 점검 (디스크 · 이미지 · 요청 내용)<br>이전 후 노트북 접속 · 실행으로 과제 담당자가 확인 |
| Q1-4 | 두 환경 분리 운영 시 어려움 · 수용 가능 여부 | 구현 (가능) | ⑩ ⑫<br><a href="screens/10-new-members-hub.png"><img src="screens/thumbs/10-new-members-hub.png" width="220"></a> | 같은 신청 화면에서 신규 과제 (GKE Pod) · 이전 과제 · GPU VM 선택<br>병행 기간은 한시 운영 |
| Q1-5 | 종료 과제 복원 환경 (VM / GKE) | 일부 (현 구성 일부 · 추가 가능) | ⑧<br><a href="screens/08-archive-delete.png"><img src="screens/thumbs/08-archive-delete.png" width="220"></a> | 종료·보관: 중지 → 스냅샷 → 경로 제거 · 복원 가능 (GKE)<br>별도 보관 프로젝트 · 보관 기간은 결정 필요 |

### 환경 구분 필요성

| 번호 | 검토 질문 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| Q2-1 | 과제 성격별 프로젝트 · 클러스터 구분 | 구현 (가능) | ⑩ ⑥<br><a href="screens/11-new-platform.png"><img src="screens/thumbs/11-new-platform.png" width="220"></a> | 과제마다 그룹 · 프로젝트 · 서비스 계정 · BigQuery · GCS · Namespace 자동 생성<br>과제 종류는 URL 과 Namespace 로 구분 |
| Q2-2 | 과제별 환경 격리 | 일부 (현 구성 일부 · 추가 가능) | ⑥ ⑦<br><a href="screens/07-iam-model-history.png"><img src="screens/thumbs/07-iam-model-history.png" width="220"></a> | 과제별 Namespace · 서비스 계정 · 데이터 권한 · 접속 경로 분리<br>Namespace 간 통신 차단 · 노드 분리는 결정 필요 |

### GPU 제공 여부

| 번호 | 검토 질문 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| Q3-1 | 운영이관 GKE 에서도 GPU 제공 필요 여부 | 해당 없음 (가능) | — | 분석 환경에만 GPU 제공 · 운영이관 GKE 는 범위 밖 |
| Q3-2 | GPU 할당량 · 활용 제약 | 구현 (가능) | ④ ⑬ ③<br><a href="screens/13-new-gpu-schedule.png"><img src="screens/thumbs/13-new-gpu-schedule.png" width="220"></a> | GPU 모델 · 메모리 · 서울 존 · 선택 가능 개수 · 시간당 · 월 비용 표시<br>데이터 디스크 존에서 제공되는 GPU 만 선택 안내 |
| Q3-3 | GPU 별도 VM 제공 | 일부 (현 구성 일부 · 추가 가능) | ⑫<br><a href="screens/12-new-image-gpu-vm.png"><img src="screens/thumbs/12-new-image-gpu-vm.png" width="220"></a> | GPU VM 신청 항목 (GPU 모델 · 개수 · 머신 유형 · 부팅 이미지)<br>실제 VM 생성 시험 · 부팅 이미지 준비 남음 |
| Q3-4 | 기술적 가능성 | 구현 (가능) | ① ④<br><a href="screens/01-gpu-l4-nvidia-smi.png"><img src="screens/thumbs/01-gpu-l4-nvidia-smi.png" width="220"></a> | GKE Pod 에 NVIDIA L4 장착 · 노트북에서 동작 확인<br>변경 화면에서 GPU 장착 · 교체 · 제거 |

### 할당 자원의 변경

| 번호 | 검토 질문 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| Q4-1 | 전체 자원 (IP · CPU · MEM · GPU) 조정 | 일부 (현 구성 일부 · 추가 가능) | ⑰<br><a href="screens/17-ops.png"><img src="screens/thumbs/17-ops.png" width="220"></a> | 노드는 Autopilot 이 자동 증감 · 동시 배포 상한 관리<br>과제 전체 CPU · 메모리 총량 관리 기능은 남음 |
| Q4-2 | 분석과제별 자원 조정 | 구현 (가능) | ④ ⑦<br><a href="screens/04-task-change.png"><img src="screens/thumbs/04-task-change.png" width="220"></a> | 과제 변경 화면에서 CPU · 메모리 · 디스크 · GPU 변경 · 진행 현황에 반영 |
| Q4-3 | 협의 증설 · 기 구성 환경 조정 | 구현 (가능) | ④ ③<br><a href="screens/03-task-detail.png"><img src="screens/thumbs/03-task-detail.png" width="220"></a> | 실행 중 과제의 규격 변경 · 디스크 증설 · 문서 버전으로 동시 수정 방지 |

## 4. 사용자 시나리오

### 분석환경의 접근 (최초)

| 번호 | 요구사항 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| S1 | 포탈에 접속해 참여 과제를 확인함 | 일부 (현 구성 일부 · 추가 가능) | ②<br><a href="screens/02-sandbox-list.png"><img src="screens/thumbs/02-sandbox-list.png" width="220"></a> | 과제 목록 · 검색 (과제코드 · Sandbox명 · 부서 · 관리자) · 진행단계<br>과제원 본인 과제만 보기와 사내 인증은 포탈 연동 시 적용 |
| S2 | 분석할 과제를 선택함 | 구현 (가능) | ② ③<br><a href="screens/03-task-detail.png"><img src="screens/thumbs/03-task-detail.png" width="220"></a> | 목록에서 Sandbox명을 누르면 과제 상세로 이동 |
| S3 | 과제 자원 할당 · 실행 환경 · 사용 가능 자원 확인 | 일부 (현 구성 일부 · 추가 가능) | ③ ⑥<br><a href="screens/03-task-detail.png"><img src="screens/thumbs/03-task-detail.png" width="220"></a> | 규격 · 상태 · 데이터 디스크 · 존별 GPU · 자원 현황 보기<br>사용 가능 자원 규모 (잔여량) 는 남음 |
| S4 | 자원 규모 (GPU 포함) · 파이썬 버전을 선택해 요청 | 구현 (가능) | ⑩ ⑪ ⑫<br><a href="screens/10-new-members-hub.png"><img src="screens/thumbs/10-new-members-hub.png" width="220"></a> | vCPU · MEM · Disk 선택 · 이미지 (파이썬 버전) · GPU · pip 패키지 |
| S5 | 구성 진행 상태 확인 · 완료 후 접근 | 구현 (가능) | ⑮ ⑦ ①<br><a href="screens/15-requests.png"><img src="screens/thumbs/15-requests.png" width="220"></a> | 요청 상태 (SUCCEEDED 등) · 진행 현황 · 접속 URL · 노트북 접속 |
| S6 | 사용자 개인별 독립 환경 | 구현 (가능) | ⑪ ⑥<br><a href="screens/11-new-platform.png"><img src="screens/thumbs/11-new-platform.png" width="220"></a> | 신청 형식 3종 (1 Pod·1 컨테이너 / 1 Pod·여러 컨테이너 / 사용자별 Pod)<br>노트북 계정 · 홈 폴더 분리 |

### 분석환경의 접근 (기 생성)

| 번호 | 요구사항 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| S7 | 사용자별 환경을 선택해 구성 | 일부 (현 구성 일부 · 추가 가능) | ⑪<br><a href="screens/11-new-platform.png"><img src="screens/thumbs/11-new-platform.png" width="220"></a> | 사용자별 Pod 신청 지원<br>과제원이 자기 Pod 만 시작 · 종료하는 버튼은 남음 |
| S8 | 자원 정보 확인 · 필요 규모로 요청 | 구현 (가능) | ③ ④<br><a href="screens/04-task-change.png"><img src="screens/thumbs/04-task-change.png" width="220"></a> | 자원 현황 보기 → 과제 변경 (CPU · 메모리 · 디스크 · GPU) |
| S9 | 구성 진행 상태 확인 · 완료 후 접근 | 구현 (가능) | ⑦ ⑮<br><a href="screens/07-iam-model-history.png"><img src="screens/thumbs/07-iam-model-history.png" width="220"></a> | 과제별 진행 현황 · 전체 요청 이력 |
| S10 | 개인별 독립 · 이전 최종 상태 유지 | 구현 (가능) | ③ ⑥<br><a href="screens/06-data-management.png"><img src="screens/thumbs/06-data-management.png" width="220"></a> | 홈 폴더가 데이터 디스크에 있어 종료 후 다시 시작해도 유지 |

### 분석환경의 수정

| 번호 | 요구사항 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| S11 | 사용 가능한 파이썬 버전 확인 · 선택 · 변경 | 일부 (현 구성 일부 · 추가 가능) | ④ ⑭<br><a href="screens/14-images.png"><img src="screens/thumbs/14-images.png" width="220"></a> | 이미지 목록 · 현재 이미지 표시 · 이미지 선택으로 변경<br>목록의 파이썬 버전 표시 · 버전별 기본 이미지 준비는 남음 |
| S12 | 사용자 레벨에서 설치할 수 없는 패키지 설치 요청 | 구현 (가능) | ⑭<br><a href="screens/14-images.png"><img src="screens/thumbs/14-images.png" width="220"></a> | 새 이미지 만들기: 바탕 이미지 · pip · OS 패키지 (apt) |

### 분석환경의 활용

| 번호 | 요구사항 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| S13 | 원하는 패키지 설치 | 구현 (가능) | ④ ⑦<br><a href="screens/04-task-change.png"><img src="screens/thumbs/04-task-change.png" width="220"></a> | pip 패키지 목록 · pip 최신 · 패키지 저장소 주소 · 분석 모형에 설치 패키지 표시 |
| S14 | 설치 패키지는 삭제 전까지 유지 | 일부 (현 구성 일부 · 추가 가능) | ⑥ ⑤<br><a href="screens/05-task-change-schedule.png"><img src="screens/thumbs/05-task-change-schedule.png" width="220"></a> | 포탈에 적은 pip 패키지는 데이터 디스크에 설치되어 유지<br>노트북에서 직접 설치한 패키지 유지는 노트북 pip 위치 설정으로 지원 · 기본값 결정 필요 |
| S15 | 최초 구성 시 필요 패키지 설치 | 구현 (가능) | ⑪ ⑫<br><a href="screens/12-new-image-gpu-vm.png"><img src="screens/thumbs/12-new-image-gpu-vm.png" width="220"></a> | 과제 신청 화면의 pip 패키지 · pip 최신 · 저장소 주소 |
| S16 | 사용이 끝나면 종료 요청 | 구현 (가능) | ② ③<br><a href="screens/02-sandbox-list.png"><img src="screens/thumbs/02-sandbox-list.png" width="220"></a> | 목록 · 상세의 종료 버튼 (수 초 안에 적용) |
| S17 | 종료 시 최종 상태 유지 | 구현 (가능) | ③ ⑧<br><a href="screens/08-archive-delete.png"><img src="screens/thumbs/08-archive-delete.png" width="220"></a> | 데이터 디스크 · 접속 URL 유지 |
| S18 | 종료 완료 여부 확인 | 구현 (가능) | ② ⑮<br><a href="screens/02-sandbox-list.png"><img src="screens/thumbs/02-sandbox-list.png" width="220"></a> | 목록 Jupyter 상태 "실행 중 / 종료" · 요청 이력 결과 |
| S19 | 20시 자동 종료 예외 신청 | 구현 (가능) | ⑤ ⑬<br><a href="screens/05-task-change-schedule.png"><img src="screens/thumbs/05-task-change-schedule.png" width="220"></a> | 자동 시작 · 자동 종료 (기본 20:00) · 적용 요일 · 예외 만료일 · 예외 사유<br>기존 예외 신청 프로세스 연결은 결정 필요 |

### 운영이관 실행

| 번호 | 요구사항 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| S20 | 개발 완료 모델 운영이관 (SSM 전환 고려) | 결정 필요 (구현 가능) | — | 검증 · 이관 방식 (검증 이미지 · 검증 실행 · 운영 저장소 반영) 결정 후 개발 |

### 분석환경의 관리 (운영자)

| 번호 | 요구사항 | 지원 여부 | 근거 화면 | 지원 내용 |
|---|---|---|---|---|
| S21 | 과제별 사용자별 할당 자원 현황 | 일부 (현 구성 일부 · 추가 가능) | ② ③ ⑥<br><a href="screens/06-data-management.png"><img src="screens/thumbs/06-data-management.png" width="220"></a> | 과제별 규격 · 사용자 · 자원 현황<br>전체 과제 합산 화면은 남음 |
| S22 | 과제별 과거 자원 사용 현황 | 미구현 (가능) | — | 현재 변경 이력만 제공 (화면 ⑦ ⑮)<br>사용량 대시보드 또는 내보내기 개발 필요 |
| S23 | 과제별 자원 할당량 조정 | 일부 (현 구성 일부 · 추가 가능) | ④<br><a href="screens/04-task-change.png"><img src="screens/thumbs/04-task-change.png" width="220"></a> | 과제 CPU · 메모리 · 디스크 · GPU 조정<br>과제 전체 총량 (할당량) 설정은 남음 |
| S24 | 파이썬 버전 변경 · 관리자 레벨 패키지 (java 등) 설치 | 구현 (가능) | ⑭ ④<br><a href="screens/14-images.png"><img src="screens/thumbs/14-images.png" width="220"></a> | OS 패키지 (apt) 를 넣은 이미지 생성 → 과제 이미지 변경 |
| S25 | 공통 환경을 별도 이미지로 관리 | 일부 (현 구성 일부 · 추가 가능) | ⑭<br><a href="screens/14-images.png"><img src="screens/thumbs/14-images.png" width="220"></a> | 이미지 저장소 · 이미지 목록 · 사용 과제 · digest 관리<br>이미지 설명 (포함 패키지 · 파이썬 버전) · 정리 기능은 남음 |

## 5. 화면 캡처 보완 예정

현재 캡처로 근거가 부족한 항목은 아래 화면을 추가 캡처해 보완함

| 번호 | 캡처할 화면 | 보완 대상 |
|---|---|---|
| C1 | 과제 상세 › 자원 현황 보기 결과 (실행 중 Pod · 요청 자원 · 시작 시각) | S3 · S8 · S21 |
| C2 | 요청 상세 (단계별 결과 · 접속 주소 · pip 설치 결과) | S5 · S9 · S13 |
| C3 | 과제 이전 ② 점검 결과 · ③ 신청 결과 | Q1-1 · Q1-3 |
| C4 | 새 이미지 만들기 진행 · 완료 (digest) | S12 · S24 |
| C5 | 사용자별 Pod 과제의 상세 (Pod 별 URL · 규격 · 실행 여부) | S6 · S7 |
| C6 | 노트북 파일 탐색기 (홈 폴더 · 종료 후 재시작 시 파일 유지) | S10 · S14 · S17 |
| C7 | GPU 장착 과정 (변경에서 L4 선택 → 상세 규격에 GPU 표시) | Q3-4 |
| C8 | 보관된 과제 상태 · 복원 | Q1-5 |
| C9 | 과제원 계정으로 로그인한 화면 | S1 |
