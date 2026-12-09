#!/usr/bin/env bash
# Thin wrapper: all verification logic lives in scripts/python/flow_forward.py.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
py="$script_dir/../python/flow_forward.py"

if command -v python3 >/dev/null 2>&1; then
  python_bin="python3"
elif command -v python >/dev/null 2>&1; then
  python_bin="python"
else
  echo '{"error": "python3 is required (3.9 or newer)"}' >&2
  exit 1
fi

if [[ $# -eq 0 ]]; then
  exec "$python_bin" "$py" check
fi

case "$1" in
  check|lock|verify-immutable|graph|report|-h|--help)
    exec "$python_bin" "$py" "$@"
    ;;
  *)
    exec "$python_bin" "$py" check "$@"
    ;;
esac
