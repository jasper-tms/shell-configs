#!/usr/bin/env bash
set -euo pipefail
"$RUN_HEADLESS_CLAUDE" --directory "$(git rev-parse --show-toplevel)" <<'PROMPT'
<What to do.>

It needs attention only if <condition>.
PROMPT
