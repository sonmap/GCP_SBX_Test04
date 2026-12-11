# 로컬 검증

GCP 접속 없이 코드와 설정이 서로 맞는지 확인합니다. 실제 배포 · 로그인 · 디스크 보존은 실환경에서 확인합니다.

| 파일 | 확인하는 내용 |
|---|---|
| `test_provisioning.py` | 요청 형식, 환경 규칙, 변경 불가 값, 단계 선택, 빌드 구성 |
| `test_workload.py` | 요청 → 50-workload 변수 대응, Infrastructure Manager 조건(버전 · backend 없음 · 토큰 접속), `prevent_destroy` |
| `test_internal_alb.py` | URL Map 규칙 병합(경로 · 호스트 방식), 백엔드 서비스, Workload Identity 확인 |
| `test_build_paths.py` | Cloud Build 의 Docker 경로 |
| `test_release_bootstrap.py` | 릴리스 게시 설정 |
| `test_commandbooks.py` | 인프라 명령서와 설정 파일의 일치 |
| `test_portal_api.py` | 포탈이 부르는 두 호출(`POST /provision`, `GET /requests/<번호>`) |
| `test_schema21.py` | 규격 2.1: Pod 여러 개, pip 패키지, 일정, GPU VM, 직접 적용, 일괄 시작·종료, 이미지 빌드, 과제 조회 |
| `test_task_update.py` | `update-task.sh` 가 만드는 `UPDATE` 문서 (바로 적용 / 배포 구분 포함) |
| `test_portal_contract.py` | 포탈 연동 규격: `source` · `gke` 생략 요청, 참조 코드(`06.portal/portal-guide/portal_client.py`), 가이드의 JSON 예시 |
| `test_pip_repository.py` | PyPI 저장소(Artifact Registry) 기본값, 설치 스크립트의 토큰 처리 · 결과 기록, 결과 보고(`packages` · `warnings`) |
| `test_portal_app.py` | 포탈(06.portal): 요청 JSON 생성, 예약 규칙, 화면과 권한 (가짜 Provisioner · SQLite) |
| `test_portal_run.py` | Cloud Run 포탈(07.portal-run): 06 의 화면 시험 전체를 다시 실행 + 버킷 저장(세대 조건 · 재시도) · Okta 로그인 · `/internal/schedule` · `/portal` 접두어 · URL Map 경로 병합 |

```bash
python3 -m venv .local/test-venv
.local/test-venv/bin/python -m pip install -r 04.tests/requirements-dev.txt
.local/test-venv/bin/python -m unittest discover -s 04.tests -v
```

`test_commandbooks.py` 의 두 항목은 건너뜁니다. Test02 에서 이미 명령서와 어긋나 있던 검사이며, 명령서 블록을 실제로 실행하는 방식이라 정리 대상입니다.
