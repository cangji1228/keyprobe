#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
export PYTHONPATH=src

exec .venv/bin/python -m store_farm.cli verify \
  --devices config/devices.yaml \
  --stores config/stores.yaml \
  --cases config/cases.yaml \
  --oaid config/oaid.yaml \
  --mail config/mail.yaml \
  --output artifacts \
  "$@"
