$ErrorActionPreference = 'Stop'
$item = Get-Item -LiteralPath (Join-Path $env:FORENAI_LAB_ROOT $env:FORENAI_REL)
if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw '재분석 지점 거부'
}
$item.CreationTimeUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
