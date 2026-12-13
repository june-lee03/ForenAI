$ErrorActionPreference = 'Stop'
$root = [System.IO.Path]::GetFullPath($env:FORENAI_LAB_ROOT).TrimEnd('\')
$parent = [System.IO.Path]::GetFullPath($env:FORENAI_PARENT).TrimEnd('\')

if ($parent -ne $root -and -not $parent.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw '루트 이탈 감지'
}

New-Item -ItemType Directory -Path $parent -Force | Out-Null
$target = Join-Path $parent $env:FORENAI_NAME
if (Test-Path -LiteralPath $target) {
    throw '기존 파일 덮어쓰기 금지'
}
