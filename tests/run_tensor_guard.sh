#!/bin/bash
set -euo pipefail

# Run inside the MRtrix 3.0_RC3 environment. Python needs only its standard library.
cd "$(dirname "$0")/.."
exec python3 tests/test_tensor_guard.py "$@"
