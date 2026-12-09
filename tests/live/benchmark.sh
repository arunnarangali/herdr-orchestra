#!/usr/bin/env bash
# The benchmark is `orch benchmark` (see tests/live/README.md); this runs it with the orch of this checkout.
#   bash tests/live/benchmark.sh <coder kind>[:model] [reviewer kind[:model]] [--note "what changed"]
exec "$(cd "$(dirname "$0")/../.." && pwd)/bin/orch" benchmark "$@"
