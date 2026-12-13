$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName Microsoft.VisualBasic

$root = [System.IO.Path]::GetFullPath($env:FORENAI_LAB_ROOT).TrimEnd('\')
$src = [System.IO.Path]::GetFullPath((Join-Path $root $env:FORENAI_SRC))

if (-not $src.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw '원본 루트 이탈'
}

$item = Get-Item -LiteralPath $src
if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw '심볼릭 링크 거부'
}

$rbin = Join-Path ($env:FORENAI_DRIVE + '\') '$Recycle.Bin'
$before = @()
if (Test-Path -LiteralPath $rbin) {
    $before = @(Get-ChildItem -LiteralPath $rbin -Recurse -Force -Filter '$I*' -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty FullName)
}

[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($src, 'OnlyErrorDialogs', 'SendToRecycleBin')

$after = @(Get-ChildItem -LiteralPath $rbin -Recurse -Force -Filter '$I*' -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty FullName)
$created = $after | Where-Object { $before -notcontains $_ } | Select-Object -First 1
if (-not $created) {
    throw '휴지통 $I 아티팩트를 찾지 못했습니다.'
}

Write-Output $created
