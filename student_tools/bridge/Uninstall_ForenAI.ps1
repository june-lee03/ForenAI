$ErrorActionPreference = 'Stop'
$key = 'HKCU:\Software\Classes\forenai-autopsy'
if (Test-Path $key) {
    if ((Get-ItemProperty -LiteralPath $key -Name 'ForenAIOwner' -ErrorAction SilentlyContinue).ForenAIOwner -ne 'ForenAI.AutopsyBridge.v1') { throw 'Not a ForenAI-owned protocol.' }
    if ((Read-Host 'Remove ForenAI protocol registration? Type YES') -cne 'YES') { exit 1 }
    Remove-Item -LiteralPath $key -Recurse
}
Write-Host 'Protocol removed. Existing evidence, cases and launcher files were preserved.'
