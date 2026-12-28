#!/usr/bin/env bash
# Run a headless Claude agent for a scheduled task. The prompt comes on
# standard input; instructions for writing the task's report are added to it.
# A task's script calls this as "$RUN_HEADLESS_CLAUDE", which run_task.py
# sets (see the SKILL.md next to this file).
#
# Usage: run_headless_claude.sh --directory DIRECTORY [options] < prompt
#   --directory DIRECTORY   where the agent works
#   --add-dir DIRECTORY     another directory it may use (repeatable)
#   --model MODEL           default: sonnet
#   --effort EFFORT         default: high
#   --attempts NUMBER       tries before giving up on a failing claude
#                           (default: 3)
#   --retry-only-if-clean   do not retry once the git checkout in --directory
#                           has uncommitted changes, for work that must not be
#                           done twice
set -uo pipefail

directory="" model=sonnet effort=high attempts=3 retry_only_if_clean=false
add_directories=()
while [ $# -gt 0 ]; do
    case "$1" in
        --directory) directory="$2"; shift ;;
        --add-dir) add_directories+=(--add-dir "$2"); shift ;;
        --model) model="$2"; shift ;;
        --effort) effort="$2"; shift ;;
        --attempts) attempts="$2"; shift ;;
        --retry-only-if-clean) retry_only_if_clean=true ;;
        *) echo "Unrecognized argument: $1" >&2; exit 2 ;;
    esac
    shift
done
[ -n "$directory" ] || { echo "--directory is required" >&2; exit 2; }
[ -n "${TASK_REPORT_FILE:-}" ] \
    || { echo "TASK_REPORT_FILE is not set; run this under run_task.py" >&2; exit 2; }
cd "$directory" || exit 2
directory="$(pwd -P)"

prompt="$(cat)

You are running headless from cron, with no user present, so never stop to ask
a question. Before you finish, write your report to this file:

    $TASK_REPORT_FILE

It goes into the one email a day that covers every scheduled task. The first
two lines must be:

    STATUS: <quiet, report or attention>
    HEADLINE: <one short line saying what happened>

- quiet: nothing worth reading happened. Only the headline is shown.
- report: worth reading, but nothing for the user to do.
- attention: the user must do or decide something, or something went wrong. Put
  that first in the report.

Then a blank line and the report itself, in plain text without hard-wrapped
lines. If you cannot finish, still write the file, with STATUS: attention."

# Mark the directory as trusted, since nobody can accept the trust prompt.
CLAUDE_JSON="$HOME/.claude.json" TRUSTED_DIRECTORY="$directory" python3 <<'PYTHON'
import json
import os

path = os.environ['CLAUDE_JSON']
try:
    with open(path) as settings_file:
        settings = json.load(settings_file)
except FileNotFoundError:
    settings = {}
project = settings.setdefault('projects', {}).setdefault(
    os.environ['TRUSTED_DIRECTORY'], {})
if not project.get('hasTrustDialogAccepted'):
    project['hasTrustDialogAccepted'] = True
    with open(path, 'w') as settings_file:
        json.dump(settings, settings_file, indent=2)
PYTHON

# Tells our hooks (e.g. gate-git-push.sh) to deny instead of asking.
export CLAUDE_HEADLESS=1

exit_code=1
for attempt in $(seq "$attempts"); do
    echo "Launching claude (attempt $attempt of $attempts)"
    claude -p "$prompt" \
        --model "$model" \
        --effort "$effort" \
        --permission-mode auto \
        --add-dir "$(dirname "$TASK_REPORT_FILE")" \
        ${add_directories[@]+"${add_directories[@]}"} \
        < /dev/null
    exit_code=$?
    echo "claude exited with code $exit_code"
    [ "$exit_code" -eq 0 ] && break
    if [ "$retry_only_if_clean" = true ] && [ -n "$(git status --porcelain)" ]; then
        break
    fi
    [ "$attempt" -lt "$attempts" ] && sleep 60
done
exit "$exit_code"
