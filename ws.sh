#!/usr/bin/env bash
# Run `ws` without installing: ./ws.sh status
# Prefers python3, then python, then the Windows launcher (`py -3`). On Windows the
# "python3" Microsoft Store stub exits with an error, so it is probed before use.
for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
    exec "$py" -m ws "$@"
  fi
done
if command -v py >/dev/null 2>&1; then
  exec py -3 -m ws "$@"
fi
echo "ws: Python 3.10+ not found" >&2
exit 1
