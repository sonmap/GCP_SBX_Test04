# PC 에서 내부망 서비스 2건 연결 (포탈 · Jupyter 노트북)
#
#   포탈      http://localhost:18088                      → infra-son01:8088
#   Jupyter   https://sbx.sonmap.net/general/task01/      → 내부 ALB 172.31.96.2:443
#
# 동작
#   1) hosts 파일에 "127.0.0.1 sbx.sonmap.net" 추가 (없을 때만)
#   2) IAP SSH 터널 (infra-son01 경유) 으로 18088 · 443 두 포트 연결 → PuTTY 창이 열림
#   3) 브라우저로 두 주소를 엶
#   PuTTY 창을 닫으면 연결이 끊김. 끝나면: .\connect.ps1 -Cleanup  (hosts 줄 삭제)
#
# 실행: 관리자 권한 PowerShell (hosts 파일 수정 때문)
#   Set-ExecutionPolicy -Scope Process Bypass
#   .\connect.ps1                 # task01
#   .\connect.ps1 -Task task02    # 다른 과제
#   .\connect.ps1 -Cleanup
param(
  [string]$Task = "task01",
  [string]$Area = "general",
  [string]$Account = "admin@sonmap.net",
  [string]$VmProject = "gcp-prod-edp-hub-vpchost",
  [string]$VmZone = "asia-northeast3-b",
  [string]$VmName = "infra-son01",
  [string]$JupyterHost = "sbx.sonmap.net",
  [string]$AlbAddress = "172.31.96.2",
  [int]$PortalLocalPort = 18088,
  [switch]$Cleanup
)

$ErrorActionPreference = "Stop"
$HostsFilePath = "$env:SystemRoot\System32\drivers\etc\hosts"
$HostsLine = "127.0.0.1 $JupyterHost"

function Test-Admin {
  $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
  return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Write-HostsFile([string[]]$Lines) {
  # hosts 는 백신 · DNS 서비스가 잠깐 잡고 있을 수 있어 재시도
  foreach ($RetryCount in 1..10) {
    try { [System.IO.File]::WriteAllLines($HostsFilePath, $Lines); return }
    catch { Start-Sleep -Seconds 1 }
  }
  throw "hosts 파일을 쓰지 못했습니다. 메모장(관리자)으로 직접 수정하세요: $HostsFilePath"
}

if (-not (Test-Admin)) { throw "관리자 권한 PowerShell 에서 실행하세요 (hosts 파일 수정)." }

$CurrentLines = [System.IO.File]::ReadAllLines($HostsFilePath)
$Pattern = "^\s*127\.0\.0\.1\s+" + [regex]::Escape($JupyterHost) + "\s*$"

if ($Cleanup) {
  Write-HostsFile ($CurrentLines | Where-Object { $_ -notmatch $Pattern })
  ipconfig /flushdns | Out-Null
  Write-Host "정리 완료: hosts 에서 '$HostsLine' 삭제"
  exit 0
}

Write-Host "== 1/4 gcloud 확인"
$Gcloud = (Get-Command gcloud.cmd -ErrorAction SilentlyContinue)
if (-not $Gcloud) { throw "gcloud.cmd 가 없습니다. Google Cloud SDK 설치 후 새 PowerShell 에서 실행하세요." }
& gcloud.cmd auth list --filter-account=$Account --format="value(account)"

Write-Host "== 2/4 hosts 파일"
if ($CurrentLines -match $Pattern) {
  Write-Host "이미 있음: $HostsLine"
} else {
  Write-HostsFile ($CurrentLines + $HostsLine)
  Write-Host "추가: $HostsLine"
}
ipconfig /flushdns | Out-Null

Write-Host "== 3/4 443 포트 확인"
$Busy = Get-NetTCPConnection -LocalPort 443 -State Listen -ErrorAction SilentlyContinue
if ($Busy) {
  $Owner = (Get-Process -Id $Busy[0].OwningProcess -ErrorAction SilentlyContinue).ProcessName
  throw "PC 의 443 포트를 다른 프로그램($Owner)이 쓰고 있습니다. 그 프로그램을 끄거나 기존 터널 창을 닫으세요."
}

Write-Host "== 4/4 터널 열기 (PuTTY 창이 뜨면 닫지 마세요)"
$TunnelArgs = @(
  "compute", "ssh", $VmName, "--project=$VmProject", "--zone=$VmZone", "--account=$Account", "--tunnel-through-iap",
  "--", "-L", "${PortalLocalPort}:localhost:8088", "-L", "443:${AlbAddress}:443"
)
Start-Process -FilePath $Gcloud.Source -ArgumentList $TunnelArgs
Start-Sleep -Seconds 15

$PortalUrl = "http://localhost:$PortalLocalPort"
$JupyterUrl = "https://$JupyterHost/$Area/$Task/"
Write-Host ""
Write-Host "포탈    : $PortalUrl"
Write-Host "Jupyter : $JupyterUrl"
Start-Process $PortalUrl
Start-Process $JupyterUrl
Write-Host ""
Write-Host "끝나면 PuTTY 창을 닫고 '.\connect.ps1 -Cleanup' 실행"
