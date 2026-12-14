# Current-user installation only. No network requests or administrator access.
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'ForenAI\AutopsyBridge'
$key = 'HKCU:\Software\Classes\forenai-autopsy'
try {
    if ((Read-Host 'Install ForenAI local Autopsy bridge for this Windows user? Type YES') -cne 'YES') { exit 1 }
    if (Test-Path $key) {
        $owner = (Get-ItemProperty -LiteralPath $key -Name 'ForenAIOwner' -ErrorAction SilentlyContinue).ForenAIOwner
        if ($owner -ne 'ForenAI.AutopsyBridge.v1') { throw 'Protocol already belongs to another application. No changes made.' }
    }
    [void](New-Item -ItemType Directory -Path $root -Force)
    $script = Join-Path $root 'Launch_ForenAI.ps1'
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Launch_ForenAI.ps1') -Destination $script -Force
    # Explicit user installation of this inspected local script; do not change global execution policy.
    Unblock-File -LiteralPath $script
    $powershell = Join-Path $PSHOME 'powershell.exe'
    [void](New-Item -Path $key -Force)
    Set-Item -Path $key -Value 'URL:ForenAI Autopsy Bridge'
    [void](New-ItemProperty -Path $key -Name 'URL Protocol' -Value '' -PropertyType String -Force)
    [void](New-ItemProperty -Path $key -Name 'ForenAIOwner' -Value 'ForenAI.AutopsyBridge.v1' -PropertyType String -Force)
    $shell = Join-Path $key 'shell'
    [void](New-Item -Path $shell -Force)
    $open = Join-Path $shell 'open'
    [void](New-Item -Path $open -Force)
    $command = Join-Path $open 'command'
    [void](New-Item -Path $command -Force)
    Set-Item -Path $command -Value ('"' + $powershell + '" -NoProfile -STA -ExecutionPolicy RemoteSigned -File "' + $script + '" "%1"')
    Write-Host 'Installed. Return to the student web and click Autopsy.' -ForegroundColor Green
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
