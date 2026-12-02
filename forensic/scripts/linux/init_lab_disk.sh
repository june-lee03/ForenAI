set -eu
MOUNT_ROOT="$1"
LAB_USER="$2"
LAB_PASS="${3:-}"

# 1) 필요한 내부 패키지(mkfs.ext4 / e2fsprogs) 미설치 시 자동 설치
if ! command -v mkfs.ext4 >/dev/null 2>&1; then
    if command -v apk >/dev/null 2>&1; then
        sed -i '/community/s/^#//' /etc/apk/repositories 2>/dev/null || true
        apk update
        apk add e2fsprogs
    elif command -v apt-get >/dev/null 2>&1; then
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y e2fsprogs
    else
        echo "mkfs.ext4가 없고 지원 패키지 관리자(apk/apt-get)를 찾을 수 없습니다." >&2
        exit 1
    fi
fi

# 2) 실습 계정(예: forensic) 미존재 시 자동 생성
if ! id "$LAB_USER" >/dev/null 2>&1; then
    if command -v adduser >/dev/null 2>&1; then
        adduser -D "$LAB_USER" 2>/dev/null || adduser --disabled-password --gecos "" "$LAB_USER"
    elif command -v useradd >/dev/null 2>&1; then
        useradd -m "$LAB_USER"
    else
        echo "사용자 생성 명령(adduser/useradd)을 찾을 수 없습니다." >&2
        exit 1
    fi
    if [ -n "$LAB_PASS" ]; then
        printf '%s:%s\n' "$LAB_USER" "$LAB_PASS" | chpasswd
    fi
fi

# 3) 64MB 실습용 보조 디스크 탐색 및 포맷/자동 마운트
DEV=""
for candidate in /dev/sdb /dev/vdb /dev/nvme0n2; do
    if [ -b "$candidate" ]; then
        DEV="$candidate"
        break
    fi
done

if [ -z "$DEV" ]; then
    echo "보조 디스크(/dev/sdb, /dev/vdb, /dev/nvme0n2)를 찾을 수 없습니다." >&2
    exit 1
fi

if ! grep -qs "$MOUNT_ROOT" /proc/mounts; then
    if [ -z "$(blkid "$DEV" 2>/dev/null || true)" ]; then
        mkfs.ext4 -F "$DEV"
    fi
    mkdir -p "$MOUNT_ROOT"
    if ! grep -qs "$MOUNT_ROOT" /etc/fstab; then
        printf '%s %s ext4 defaults 0 2\n' "$DEV" "$MOUNT_ROOT" >> /etc/fstab
    fi
    mount "$MOUNT_ROOT"
fi

mkdir -p "$MOUNT_ROOT/lab"
chown -R "$LAB_USER:$LAB_USER" "$MOUNT_ROOT"
