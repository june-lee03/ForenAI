set -eu
MODE="$1"
LAB_ROOT="$2"
SRC_REL="$3"
DST_PARENT="$4"
DST_NAME="$5"

REAL_ROOT="$(realpath "$LAB_ROOT")"
SRC="$LAB_ROOT/$SRC_REL"
[ -f "$SRC" ] && [ ! -L "$SRC" ]
REAL_SRC="$(realpath "$SRC")"
case "$REAL_SRC" in
    "$REAL_ROOT"/*) ;;
    *) echo "원본 경로 루트 이탈" >&2; exit 2 ;;
esac

mkdir -p "$DST_PARENT"
REAL_DST_PARENT="$(realpath "$DST_PARENT")"
case "$REAL_DST_PARENT" in
    "$REAL_ROOT"|"$REAL_ROOT"/*) ;;
    *) echo "목적지 경로 루트 이탈" >&2; exit 2 ;;
esac

DST="$REAL_DST_PARENT/$DST_NAME"
if [ -e "$DST" ] || [ -L "$DST" ]; then
    echo "목적지 파일 충돌" >&2
    exit 3
fi

if [ "$MODE" = "copy" ]; then
    cp -p "$REAL_SRC" "$DST"
else
    mv "$REAL_SRC" "$DST"
fi
stat -c '%Y' "$DST"
