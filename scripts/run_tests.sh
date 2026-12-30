#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

slow=(tests/test_unraid_service_script.py tests/test_unraid_live_backend.py tests/test_term_pane.py)

run_one() {
  local output
  case "$1" in
    *.js) output="$(node "$1" 2>&1)" ;;
    *) output="$("${PYTHON:-/usr/bin/python3}" -m unittest $1 2>&1)" ;;
  esac && { printf 'ok    %s\n' "$1"; return 0; }
  printf 'FAIL  %s\n%s\n' "$1" "$output"
  return 1
}
export -f run_one

{
  grep -HoP '^    def \Ktest_\w+' "${slow[@]}" | sed 's/:/ -k /'
  printf '%s\n' tests/test_*.js tests/test_*.py | grep -vxF "$(printf '%s\n' "${slow[@]}")"
} | xargs -d '\n' -P "$(nproc)" -n 1 bash -c 'run_one "$1"' _
