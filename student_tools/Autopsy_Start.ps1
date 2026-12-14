# Local student-side launcher. Does not connect to the teacher's computer.
$ErrorActionPreference = 'Stop'
try {
    $raw = Join-Path $PSScriptRoot 'evidence.raw'
    if (-not (Test-Path -LiteralPath $raw -PathType Leaf)) { throw 'Extract the entire practice ZIP first (evidence.raw must be beside this script).' }
    $raw = (Get-Item -LiteralPath $raw).FullName
    if (Get-Process -Name autopsy64,autopsy -ErrorAction SilentlyContinue) { throw 'Close Autopsy completely, then run this launcher again.' }
    $roots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique
    $candidates = @(foreach ($root in $roots) {
        Get-ChildItem -LiteralPath $root -Directory -Filter 'Autopsy-*' -ErrorAction SilentlyContinue | ForEach-Object {
            $candidate = Join-Path $_.FullName 'bin\autopsy64.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { Get-Item -LiteralPath $candidate }
        }
    })
    $exe = $candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $exe) { throw 'Autopsy (Windows) is not installed in Program Files. Install it or import evidence.raw manually.' }
    $id = 'ForenAI_' + (Get-FileHash -LiteralPath $raw -Algorithm SHA256).Hash.Substring(0,12)
    $base = Join-Path $env:LOCALAPPDATA ('ForenAI\student_cases\' + $id + '_' + [Guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $base)
    Write-Host 'Creating a local Autopsy case and adding evidence.raw...'
    # Quote complete Windows arguments, since paths may include spaces.
    $arguments = @('--createCase', "--caseName=$id", ('"--caseBaseDir=' + $base + '"'), '--addDataSource', ('"--dataSourcePath=' + $raw + '"'))
    $proc = Start-Process -FilePath $exe.FullName -ArgumentList $arguments -PassThru
    if (-not $proc.WaitForExit(180000)) { throw 'Autopsy CLI did not finish. Check Autopsy before retrying. No files were deleted.' }
    if ($proc.ExitCode -ne 0) { throw "Autopsy CLI failed (exit $($proc.ExitCode))." }
    $case = Get-ChildItem -LiteralPath $base -Recurse -File -Filter "$id.aut" | Select-Object -First 1
    if (-not $case) { throw 'Case file was not created. Open Autopsy and import evidence.raw manually.' }
    Start-Process -FilePath $exe.FullName -ArgumentList ('"' + $case.FullName + '"')
    Write-Host "Autopsy launch requested. Case: $($case.FullName)"
    Write-Host 'Keep the extracted evidence.raw in its current location.'
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}
