# The URL supplies exactly one SHA-256 digest; never a command, URL or filesystem path.
param([string]$Request)
$ErrorActionPreference = 'Stop'
$mutex = $null
$locked = $false
$temp = $null
Add-Type -AssemblyName System.Windows.Forms
try {
    if ($args.Count -ne 0 -or $Request -cnotmatch '\Aforenai-autopsy://open/([0-9a-f]{64})\z') { throw 'Invalid ForenAI request.' }
    $sha = $Matches[1]
    $mutex = New-Object System.Threading.Mutex($false, 'Local\ForenAI_AutopsyBridge_v1')
    try { $locked = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'Another ForenAI launch is already running.' }
    $confirm = [System.Windows.Forms.MessageBox]::Show('Open the requested local practice evidence in Autopsy? Only continue for a trusted instructor assignment.', 'ForenAI', 'YesNo', 'Question')
    if ($confirm -ne [System.Windows.Forms.DialogResult]::Yes) { return }
    if (Get-Process -Name autopsy64,autopsy -ErrorAction SilentlyContinue) { throw 'Close existing Autopsy windows first, then click the web button again.' }
    $roots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique
    $candidates = @(foreach ($dir in $roots) {
        Get-ChildItem -LiteralPath $dir -Directory -Filter 'Autopsy-*' -ErrorAction SilentlyContinue | ForEach-Object {
            $candidate = Join-Path $_.FullName 'bin\autopsy64.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { Get-Item -LiteralPath $candidate }
        }
    })
    $exe = $candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $exe) { throw 'Autopsy is not installed in Program Files. Install Autopsy first.' }
    $base = Join-Path $env:LOCALAPPDATA ('ForenAI\student_cases\' + $sha)
    [void](New-Item -ItemType Directory -Path $base -Force)
    $raw = Join-Path $base 'evidence.raw'
    $max = 512MB
    if (Test-Path -LiteralPath $raw) {
        if ((Get-Item -LiteralPath $raw).Length -gt $max -or (Get-FileHash -LiteralPath $raw -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sha) { throw 'Cached evidence hash mismatch. Preserve the evidence and contact your instructor.' }
    } else {
        $filename = 'ForenAI_' + $sha.Substring(0,16) + '.zip'
        $downloads = Join-Path $env:USERPROFILE 'Downloads'
        # Respect redirected Downloads when Windows exposes the known-folder path.
        $folders = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders' -ErrorAction SilentlyContinue
        if ($folders) {
            $value = $folders.'{374DE290-123F-4565-9164-39C4925E467B}'
            if ($value) { $downloads = [Environment]::ExpandEnvironmentVariables($value) }
        }
        $source = Join-Path $downloads $filename
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            $dialog = New-Object System.Windows.Forms.OpenFileDialog
            $dialog.Title = 'Select the downloaded ForenAI practice ZIP or evidence.raw'
            $dialog.Filter = 'Practice ZIP or RAW (*.zip;*.raw)|*.zip;*.raw'
            $dialog.Multiselect = $false
            if (Test-Path -LiteralPath $downloads) { $dialog.InitialDirectory = $downloads }
            try {
                if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
                $source = $dialog.FileName
            } finally { $dialog.Dispose() }
        }
        $temp = Join-Path $base ([Guid]::NewGuid().ToString('N') + '.tmp')
        if ([IO.Path]::GetExtension($source) -ieq '.zip') {
            if ((Get-Item -LiteralPath $source).Length -gt 128MB) { throw 'ZIP too large.' }
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $zip = [IO.Compression.ZipFile]::OpenRead($source)
            try {
                $entries = @($zip.Entries | Where-Object { $_.FullName -ceq 'evidence.raw' })
                if ($entries.Count -ne 1 -or $entries[0].Length -le 0 -or $entries[0].Length -gt $max) { throw 'Invalid evidence in ZIP.' }
                # Never extract any other ZIP entry, never execute files from the ZIP.
                $sourceStream = $entries[0].Open()
                try {
                    $output = [IO.File]::Open($temp, [IO.FileMode]::CreateNew)
                    try {
                        $buffer = New-Object byte[] 1048576
                        [long]$total = 0
                        while (($read = $sourceStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                            $total += $read
                            if ($total -gt $max -or $total -gt $entries[0].Length) { throw 'Evidence exceeds permitted size.' }
                            $output.Write($buffer, 0, $read)
                        }
                        if ($total -ne $entries[0].Length) { throw 'Evidence length mismatch.' }
                    } finally { $output.Dispose() }
                } finally { $sourceStream.Dispose() }
            } finally { $zip.Dispose() }
        } elseif ([IO.Path]::GetExtension($source) -ieq '.raw') {
            $size = (Get-Item -LiteralPath $source).Length
            if ($size -le 0 -or $size -gt $max) { throw 'Invalid RAW size.' }
            [IO.File]::Copy($source, $temp, $false)
            if ((Get-Item -LiteralPath $temp).Length -gt $max) { throw 'RAW too large.' }
        } else { throw 'Select a ZIP or RAW file.' }
        if ((Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sha) { throw 'Evidence SHA-256 does not match this assignment. Download the correct practice ZIP.' }
        [IO.File]::Move($temp, $raw)
        $temp = $null
    }
    $id = 'ForenAI_' + $sha.Substring(0,16)
    $cases = Join-Path $base 'cases'
    [void](New-Item -ItemType Directory -Path $cases -Force)
    # A completion marker is written only after successful case creation.
    $marker = Join-Path $base 'completed.txt'
    $case = $null
    if (Test-Path -LiteralPath $marker -PathType Leaf) {
        $completed = (Get-Content -LiteralPath $marker -Raw).Trim()
        if ($completed -cmatch '\A[0-9a-f]{32}\z') {
            $case = Get-ChildItem -LiteralPath (Join-Path $cases $completed) -Recurse -File -Filter "$id.aut" -ErrorAction SilentlyContinue | Select-Object -First 1
        }
    }
    if (-not $case) {
        $run = [Guid]::NewGuid().ToString('N')
        $caseBase = Join-Path $cases $run
        [void](New-Item -ItemType Directory -Path $caseBase)
        Write-Host 'Registering verified evidence in Autopsy...'
        $arguments = @('--createCase', "--caseName=$id", ('"--caseBaseDir=' + $caseBase + '"'), '--addDataSource', ('"--dataSourcePath=' + $raw + '"'))
        $proc = Start-Process -FilePath $exe.FullName -ArgumentList $arguments -PassThru
        if (-not $proc.WaitForExit(180000)) { throw 'Autopsy CLI did not finish. Check Autopsy before retrying. Evidence was preserved.' }
        if ($proc.ExitCode -ne 0) { throw "Autopsy CLI failed (exit $($proc.ExitCode))." }
        $case = Get-ChildItem -LiteralPath $caseBase -Recurse -File -Filter "$id.aut" | Select-Object -First 1
        if (-not $case) { throw 'Case file not created. Import the verified RAW manually.' }
        Set-Content -LiteralPath $marker -Value $run -Encoding ASCII
    }
    Start-Process -FilePath $exe.FullName -ArgumentList ('"' + $case.FullName + '"')
} catch {
    [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, 'ForenAI - Autopsy', 'OK', 'Error')
} finally {
    if ($temp -and (Test-Path -LiteralPath $temp)) { Remove-Item -LiteralPath $temp -ErrorAction SilentlyContinue }
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
