# Legacy manual troubleshooting only. Normal operation: run teacher app, then auto publish.
# Start only the public tunnel. Keep start_student.ps1 running separately.
Set-Location $PSScriptRoot
$ErrorActionPreference = 'Stop'
if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
    Write-Host 'Install Cloudflare cloudflared first: winget install --id Cloudflare.cloudflared -e'
    Write-Host 'Then reopen PowerShell and run this script again.'
    exit 1
}
try {
    $health = Invoke-WebRequest -Uri 'http://127.0.0.1:8502/_stcore/health' -UseBasicParsing -TimeoutSec 5
    if ($health.StatusCode -ne 200) { throw 'Student server unavailable' }
} catch {
    Write-Host 'Start student_app.py on 127.0.0.1:8502 first.'
    exit 1
}
Write-Host 'Only port 8502 will be exposed. Verify student_app.py is running there, NOT app.py.'
Write-Host 'Use synthetic data only. Press Ctrl+C to stop the public link.'
cloudflared tunnel --url http://127.0.0.1:8502
