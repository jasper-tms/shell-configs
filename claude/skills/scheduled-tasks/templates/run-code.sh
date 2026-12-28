#!/usr/bin/env bash
# <What this task checks or does, and what makes it need attention.>
set -euo pipefail

# <Do the work, and set these three from its result.>
status=quiet  # or: report, attention
headline='<one line that says how it went>'
details='<the report itself, or empty>'

printf 'STATUS: %s\nHEADLINE: %s\n\n%s\n' "$status" "$headline" "$details" \
    > "$TASK_REPORT_FILE"

# <Only now update anything the task remembers, in "$TASK_STATE_DIRECTORY".>
