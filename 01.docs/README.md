# 문서

| 문서 | 내용 |
|---|---|
| [architecture](architecture/README.md) | 전체 구성 · 요청 흐름 · 네트워크 · 과제 구조 그림 (Mermaid + PNG) |
| [architecture/improvements](architecture/improvements/README.md) | 과제 자동화 개선점 13개 AS-IS / TO-BE · 구현 상태 · 구현 후 흐름 |
| [../FILES.md](../FILES.md) | 저장소 폴더 · 파일 하나하나 설명 |

## 시작 순서

1. [1차 인프라 구축](../02.infra-setup/infra-setup-commend.md) — 공통 기반을 수작업으로 준비합니다.
2. [2차 과제 자동화](../03.sandbox_deploy/README.md) — 요청 JSON 으로 과제를 만들고 바꿉니다.
3. [기존 과제 이전](../05.migration/README.md) — VM 과제를 Pod 로 옮깁니다.
4. [포탈](../06.portal/README.md) — 화면에서 신청 · 승인 · 운영합니다. 실제 포탈 개발은 [portal-guide](../06.portal/portal-guide/README.md).
5. [실환경 시험](../04.tests/e2e-test/README.md) — 단계별 확인 (T3 ~ T23).
