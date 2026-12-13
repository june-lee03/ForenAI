set -eu
MOUNT_ROOT="$1"
LAB_ROOT="$2"
REL="$3"

REAL_ROOT="$(realpath "$LAB_ROOT")"
SRC="$LAB_ROOT/$REL"
[ -f "$SRC" ] && [ ! -L "$SRC" ]
REAL_SRC="$(realpath "$SRC")"
case "$REAL_SRC" in
    "$REAL_ROOT"/*) ;;
    *) echo "원본 경로 루트 이탈" >&2; exit 2 ;;
esac

UID_NUM="$(id -u)"
TRASH_DIR="$MOUNT_ROOT/.Trash-$UID_NUM"
FILES_DIR="$TRASH_DIR/files"
INFO_DIR="$TRASH_DIR/info"
mkdir -p "$FILES_DIR" "$INFO_DIR"

BASE="$(basename "$REAL_SRC")"
TRASH_NAME="$BASE"
IDX=2
while [ -e "$FILES_DIR/$TRASH_NAME" ] || [ -e "$INFO_DIR/$TRASH_NAME.trashinfo" ]; do
    TRASH_NAME="${BASE%.*}_${IDX}.${BASE##*.}"
    IDX=$((IDX + 1))
done

DEL_UTC="$(date -u +%Y-%m-%dT%H:%M:%S)"
INFO_FILE="$INFO_DIR/$TRASH_NAME.trashinfo"
ENCODED_REL="$(printf '%s' "$REL" | sed 's/%/%25/g; s/ /%20/g')"
printf '[Trash Info]\nPath=lab/%s\nDeletionDate=%s\n' "$ENCODED_REL" "$DEL_UTC" > "$INFO_FILE"
mv "$REAL_SRC" "$FILES_DIR/$TRASH_NAME"
printf '.Trash-%s/info/%s.trashinfo\n' "$UID_NUM" "$TRASH_NAME"
