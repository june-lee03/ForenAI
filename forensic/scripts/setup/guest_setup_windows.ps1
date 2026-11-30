# ForenAI Windows 게스트 1회 준비 상태 점검 도우미 (관리자 PowerShell에서 실행)
$ErrorActionPreference = 'Stop'

Write-Host '=== ForenAI Windows 게스트 환경 점검 ==='

$svc = Get-Service -Name 'VBoxService' -ErrorAction SilentlyContinue
if ($null -eq $svc) {
    Write-Error 'VirtualBox Guest Additions(VBoxService)가 설치되어 있지 않습니다. [장치 -> 게스트 확장 CD 이미지 삽입] 후 VBoxWindowsAdditions.exe를 설치하세요.'
    exit 1
}

if ($svc.Status -ne 'Running') {
    Start-Service -Name 'VBoxService'
}
Write-Host "[OK] VBoxService 상태: $((Get-Service -Name 'VBoxService').Status)"

$userName = 'forensic'
$user = Get-LocalUser -Name $userName -ErrorAction SilentlyContinue
if ($null -eq $user) {
    Write-Warning "실습 계정 '$userName'이 없습니다. 아래 명령으로 계정을 생성하거나 .env의 VM_USERNAME에 맞춰주세요:"
    Write-Host "  net user $userName <비밀번호> /add"
} else {
    Write-Host "[OK] 실습 계정 '$userName' 확인됨 (Enabled=$($user.Enabled))"
}

Write-Host '점검 완료. VM을 정상 종료한 뒤 호스트에서 setup_base_from_existing 또는 export_base_to_ova를 실행하세요.'
