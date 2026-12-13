#!/bin/sh
# ForenAI Alpine Linux 게스트 1회 초기 세팅 도우미 (root 권한으로 실행)
# 전제: setup-alpine으로 디스크(sys 모드) 설치 및 인터넷 연결 완료 상태
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "root 권한으로 실행해주세요." >&2
    exit 1
fi

VER="$(cut -d. -f1,2 /etc/alpine-release)"
printf 'https://dl-cdn.alpinelinux.org/alpine/v%s/main\nhttps://dl-cdn.alpinelinux.org/alpine/v%s/community\n' "$VER" "$VER" > /etc/apk/repositories

rc-update add networking boot 2>/dev/null || true

apk update
apk add virtualbox-guest-additions linux-pam e2fsprogs

mkdir -p /etc/pam.d
cat <<'EOF' > /etc/pam.d/other
auth     required pam_unix.so
account  required pam_unix.so
password required pam_unix.so
session  required pam_unix.so
EOF

rc-update add virtualbox-guest-additions default
rc-service virtualbox-guest-additions restart

echo "ForenAI Alpine 게스트 준비 완료. root 비밀번호가 설정되어 있는지 확인 후 poweroff 하세요."
