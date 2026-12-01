# PC 에서 내부망 연결 (포탈 · Jupyter 노트북)

PC 는 VPC 밖이라 infra-son01 을 거치는 IAP SSH 터널로 연결함. 터널 하나로 두 포트를 같이 엶.

| 대상 | PC 주소 | 터널 | 실제 대상 |
|---|---|---|---|
| 포탈 | `http://localhost:18088` | `-L 18088:localhost:8088` | infra-son01:8088 |
| Jupyter | `https://sbx.sonmap.net/general/task01/` | `-L 443:172.31.96.2:443` + hosts `127.0.0.1 sbx.sonmap.net` | 내부 ALB 172.31.96.2:443 |

Jupyter 는 반드시 `sbx.sonmap.net` 이름 · 포트 없이(443) 열어야 함. `:8443` 처럼 포트를 붙이면 ALB 호스트 규칙과 맞지 않아 `no healthy upstream`.

## 사용 (관리자 PowerShell)

```powershell
# 실행 위치: PC PowerShell (관리자) | 대상: hosts 파일 · infra-son01 터널 | 실행 계정: PC 관리자 · admin@sonmap.net
Set-ExecutionPolicy -Scope Process Bypass
.\connect.ps1
.\connect.ps1 -Task task02
.\connect.ps1 -Cleanup
```

| 단계 | 내용 |
|---|---|
| 1 | gcloud 확인 |
| 2 | hosts 에 `127.0.0.1 sbx.sonmap.net` 추가 (없을 때만) |
| 3 | PC 443 포트가 비었는지 확인 |
| 4 | 터널 열기 (PuTTY 창) → 브라우저로 두 주소 열기 |

끝나면 PuTTY 창을 닫고 `-Cleanup` 으로 hosts 줄을 지움.
