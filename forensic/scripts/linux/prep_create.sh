set -eu
LAB_ROOT="$1"
PARENT_DIR="$2"
FILENAME="$3"

mkdir -p "$PARENT_DIR"
REAL_ROOT="$(realpath "$LAB_ROOT")"
REAL_PARENT="$(realpath "$PARENT_DIR")"
case "$REAL_PARENT" in
    "$REAL_ROOT"|"$REAL_ROOT"/*) ;;
    *) echo "실습 루트 이탈 감지" >&2; exit 2 ;;
esac

TARGET="$REAL_PARENT/$FILENAME"
if [ -e "$TARGET" ] || [ -L "$TARGET" ]; then
    echo "기존 파일 덮어쓰기 금지: $TARGET" >&2
    exit 3
fi
