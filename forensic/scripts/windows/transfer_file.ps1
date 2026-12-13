$ErrorActionPreference = 'Stop'
$root = [System.IO.Path]::GetFullPath($env:FORENAI_LAB_ROOT).TrimEnd('\')
$src = [System.IO.Path]::GetFullPath((Join-Path $root $env:FORENAI_SRC))
$dst = [System.IO.Path]::GetFullPath((Join-Path $root $env:FORENAI_DST))

if (-not $src.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw '원본 루트 이탈'
}
if (-not $dst.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw '목적지 루트 이탈'
}

$srcItem = Get-Item -LiteralPath $src
if ($srcItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw '심볼릭 링크 거부'
}
if (Test-Path -LiteralPath $dst) {
    throw '목적지 파일 충돌'
}

New-Item -ItemType Directory -Path (Split-Path -Parent $dst) -Force | Out-Null
if ($env:FORENAI_MODE -eq 'copy') {
    Copy-Item -LiteralPath $src -Destination $dst
} else {
    Move-Item -LiteralPath $src -Destination $dst
}

(Get-Item -LiteralPath $dst).LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
