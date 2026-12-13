set -eu
LAB_ROOT="$1"
REL="$2"

TARGET="$LAB_ROOT/$REL"
[ -f "$TARGET" ] && [ ! -L "$TARGET" ]
stat -c '%Y' "$TARGET"
