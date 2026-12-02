# Runner — ALB 연결

Terraform 은 모두 Infrastructure Manager 가 실행합니다. 이 이미지는 그 뒤의 **ALB 연결 단계**만 맡습니다.

| 파일 | 하는 일 |
|---|---|
| `reconcile_postdeploy.py` | 요청 JSON 내려받기 → 클러스터 접속 → Workload Identity 확인 → 컨테이너별 백엔드 서비스 + NEG 연결 → URL Map 경로 규칙 추가 → 상태 확인 → 적용 기록 |
| `task_lifecycle.py` | ARCHIVE · DELETE 빌드: 중지 → 디스크 스냅샷 → URL Map 경로 제거 (→ 백엔드 · Deployment 삭제 · 배포 ABANDON) |
| `drift_check.py` | 드리프트 점검 빌드: Infrastructure Manager 미리보기 → 바뀔 자원 · 값 → `drift/<id>/report.json` |
| `requirements.txt` | 실행기 Python 패키지 (PyYAML) |
| `Dockerfile` | gcloud · kubectl · Python 과 위 스크립트 3개를 담은 이미지 |
| `cloudbuild/platform-release.yaml` | 릴리스: Terraform 검사(lock · validate · test) → 실행기 · Provisioner 이미지 → 소스 zip → Provisioner 교체 |
| `cloudbuild/publish-sandbox-source.sh` | `deployments/` 를 zip 으로 묶어 번들 버킷에 게시 (lock 파일 포함 · tests 제외) |
| `cloudbuild/bootstrap-build.yaml` | 1차 구축 때 한 번: `:bootstrap` 실행기 이미지 (명령서 · Private Pool 점검용) |

**URL Map** · 모든 과제가 하나를 같이 쓰므로 Terraform 에 넣지 않았습니다. 내보내기 → 규칙 추가 → 가져오기 순서이며, 그 사이 다른 과제가 바꾸면 fingerprint 불일치로 실패하고 다시 시도합니다.
