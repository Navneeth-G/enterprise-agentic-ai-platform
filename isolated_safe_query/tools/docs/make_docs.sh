#!/bin/sh
# Runs inside the docs container. The project folder is mounted at /work.
set -eu

WORK=/work
OUT="$WORK/docs"
IMG=/tmp/img
mkdir -p "$OUT" "$IMG"

rsvg-convert -w 2800 "$WORK/safe_query.svg" -o "$IMG/safe_query.png"

node /tools/md2docx.js "$WORK/SAFE_QUERY_ARCHITECTURE.md" "$OUT/Safe_Query_Architecture.docx" "$IMG" \
  "Governed data access for AI agents" "Safe Query  |  Architecture"
node /tools/md2docx.js "$WORK/SAFE_QUERY_BUILD.md" "$OUT/Safe_Query_Build_Notes.docx" "$IMG" \
  "Tools, cloud setup and build plan" "Safe Query  |  Build notes"

soffice --headless --convert-to pdf --outdir "$OUT" "$OUT/Safe_Query_Architecture.docx" "$OUT/Safe_Query_Build_Notes.docx" >/dev/null 2>&1
ls -l "$OUT"

# Optional: page pictures for checking, when a folder is mounted at /check.
if [ -d /check ]; then
  for f in Safe_Query_Architecture Safe_Query_Build_Notes; do
    pdftoppm -jpeg -r 60 "$OUT/$f.pdf" "/check/$f"
  done
  echo "page pictures written to /check"
fi
