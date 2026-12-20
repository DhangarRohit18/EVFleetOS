#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_BIN="${PY_BIN:-${REPO_ROOT}/backend/.venv/bin/python}"

if [[ ! -x "${PY_BIN}" ]]; then
  PY_BIN="$(command -v python3 || command -v python)"
fi

cd "${REPO_ROOT}/backend"
exec "${PY_BIN}" "${REPO_ROOT}/scripts/reset_demo_data.py" "$@"
