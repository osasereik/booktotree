#!/usr/bin/env bash
# Starts one of the booktotree programs on Linux (the .bat files do this on
# Windows). Run setup_linux.sh once first. This file has to stay next to the
# .py files.
#
#   ./booktotree.sh            the records counter window
#   ./booktotree.sh review     the review window (merge review)
#   ./booktotree.sh tree       the tree review window
#   ./booktotree.sh extract    the extraction review window
#   ./booktotree.sh console    the counter without a window (add --once for one check)
here="$(dirname "$(readlink -f "$0")")"

case "${1:-counter}" in
    counter) script=booktotree_gui.py ;;
    review)  script=booktotree_review.py ;;
    tree)    script=booktotree_tree.py ;;
    extract) script=booktotree_extract.py ;;
    console) script=booktotree_counter.py ;;
    *) echo "Usage: $0 [counter|review|tree|extract|console]" >&2; exit 2 ;;
esac
[ $# -gt 0 ] && shift

python="$here/.venv/bin/python"
if [ ! -x "$python" ]; then
    echo "Run ./setup_linux.sh first: it has not been run in this folder yet." >&2
    python=python3
fi
cd "$here" && exec "$python" "$script" "$@"
