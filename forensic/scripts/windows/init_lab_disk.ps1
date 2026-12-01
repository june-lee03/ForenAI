$ErrorActionPreference = 'Stop'
$letter = $env:FORENAI_DRIVE.TrimEnd(':')

if (-not (Get-Volume -DriveLetter $letter -ErrorAction SilentlyContinue)) {
    $disk = Get-Disk | Where-Object { $_.PartitionStyle -eq 'RAW' } | Select-Object -First 1
    if (-not $disk) {
        throw '초기화할 RAW 보조 디스크를 찾을 수 없습니다.'
    }
    Initialize-Disk -Number $disk.Number -PartitionStyle MBR -PassThru |
        New-Partition -DriveLetter $letter -UseMaximumSize |
        Format-Volume -FileSystem NTFS -NewFileSystemLabel 'ForenLab' -Confirm:$false | Out-Null
}

New-Item -ItemType Directory -Path $env:FORENAI_LAB_ROOT -Force | Out-Null
