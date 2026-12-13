#!/usr/bin/env bash
# Launch a new `claude` interactive session with Remote Control enabled,
# inside a detached GNU screen so it keeps running after this shell exits.
#
# Working directory:
#   --dir <path>, else a positional argument that is an existing directory
#   (the first or last positional; the other one is the initial prompt, so
#   `. "some prompt"` and `"some prompt" .` both work), else the directory a
#   conversation resumed by session id started in, else $CLAUDE_WORK_DIR,
#   else <claude config dir>/remote-sessions/
#   Created if missing. Workspace trust is pre-accepted for this directory
#   in the Claude config dir's .claude.json so the trust prompt never appears.
#   See the claude-home resolution block below for how that dir is located.
#
# Account (Claude config dir):
#   --config-dir <path>, else chosen from the working directory by
#   claude_config_dir_for_directory in shell-configs' aliases/claude.sh
#   (e.g. scoreTec paths use the scoreTec Team seat). An inherited
#   $CLAUDE_CONFIG_DIR is ignored, unless aliases/claude.sh can't be found.
#
# Session naming (auto-numbered from existing claude-N screens):
#   - screen name:     claude-N[_<suffix>]
#   - --name (RC UI):  <prefix>-N[_<suffix>], where <prefix> is
#                      machine-dependent (see the prefix-detection block
#                      below) and <suffix> comes from --suffix, or is
#                      derived from --model (e.g. claude-2_fable and
#                      rpi-2_fable).
#
# Usage:
#   ./launch-new-claude-remote-control.sh [options] [initial-prompt]
#
# Options:
#   -m, --model  <model>   Model to run. Accepts a full model id
#                          (e.g. claude-fable-5) or a shorthand:
#                            fable   -> claude-fable-5
#                            opus    -> claude-opus-4-8
#                            sonnet  -> claude-sonnet-5
#                            haiku   -> claude-haiku-4-5-20251001
#                          When set, a short label is appended to the
#                          screen and Remote Control display names (e.g.
#                          rpi-2_fable), unless overridden by --suffix.
#                          With no --model, the account default model is
#                          used and no suffix is added.
#   -s, --suffix <text>    Explicit suffix for the screen and Remote Control
#                          display names, appended after the auto-numbered
#                          name and an underscore. Letters, digits, `-`, `_`
#                          and `#` are kept (case too); any other run of
#                          characters becomes `-`. Overrides any
#                          model-derived suffix.
#   -d, --dir    <path>    Working directory for the session. Overrides
#                          $CLAUDE_WORK_DIR. Defaults to
#                          <claude config dir>/remote-sessions.
#   --config-dir <path>    Claude config dir (account) to run under, instead
#                          of the one chosen from the working directory.
#   -e, --effort <level>   Reasoning effort (default: high).
#   -p, --prompt <text>    Initial prompt. May also be given as a trailing
#                          positional argument. Defaults to
#                          "Wait for further instructions" so the new
#                          session takes a first turn for initialization.
#   -t, --tui    <mode>    Terminal renderer: default (classic) or fullscreen.
#                          Default (the script default) prints to the terminal
#                          so screen copy mode (ctrl+A esc) scrolls history;
#                          fullscreen's mouse-wheel scrollback is dead here
#                          (mouse disabled). Set here, not via /tui (restarts).
#   -c, --continue         Continue the most recent conversation in the
#                          working directory (claude -c). No default
#                          initial prompt is sent, so the conversation
#                          resumes as it was; pass a prompt explicitly to
#                          send one anyway.
#   -r, --resume <value>   Resume a specific conversation by session id or
#                          search term (claude -r <value>). The value is
#                          required. Like --continue, sends no default
#                          initial prompt. With a session id and no --dir,
#                          runs in the directory the conversation started in.
#   --session-id <uuid>    Give the conversation this session id (a valid
#                          UUID with no existing transcript), e.g. so it can
#                          be resumed later with --resume <uuid>. With
#                          --continue or --resume, requires --fork-session.
#   --fork-session         With --continue or --resume, branch into a new
#                          session id instead of reusing the original
#                          (claude --fork-session).
#   --settings <file-or-json>
#                          Extra settings for this session only, e.g. deny
#                          rules (claude --settings).
#   -a, --add-dir <path>   Give the session access to another directory,
#                          and load the skills in its .claude/skills/
#                          (claude --add-dir). Repeatable. Trust is
#                          pre-accepted for it, like the working directory,
#                          since otherwise claude asks at startup and an
#                          unattended session hangs there.
#   -h, --help             Show this help and exit.
#
# Examples:
#   ./launch-new-claude-remote-control.sh
#   ./launch-new-claude-remote-control.sh "Wait for further instructions"
#   ./launch-new-claude-remote-control.sh --model fable "/developer Run a loop"
#   ./launch-new-claude-remote-control.sh -m fable -d ~/repos/jasper-tms/swiss-table-tennis-chat
#   ./launch-new-claude-remote-control.sh . "Wait for further instructions"
#   ./launch-new-claude-remote-control.sh "Fix the failing test" ~/repos/jasper-tms/npimage
#   ./launch-new-claude-remote-control.sh --tui fullscreen
#   ./launch-new-claude-remote-control.sh -d ~/repos/scoreTec/tasks --continue
#   ./launch-new-claude-remote-control.sh --resume <session-id>
#   ./launch-new-claude-remote-control.sh --session-id "$(uuidgen)" -s worker "Do the task"
#   ./launch-new-claude-remote-control.sh --resume <session-id> --fork-session --session-id "$(uuidgen)"
#   CLAUDE_WORK_DIR=/some/path ./launch-new-claude-remote-control.sh

set -euo pipefail

usage() {
    sed -n '2,/^$/p' "$0" | sed -e '/^$/d' -e 's/^# \{0,1\}//'
}

# --- Defaults ---
MODEL_INPUT=""
NAME_SUFFIX=""
SUFFIX_EXPLICIT=0
EFFORT="high"
PROMPT=""
PROMPT_SET=0
DIR_OVERRIDE=""
CONFIG_DIR_OVERRIDE=""
TUI_MODE="default"
CONTINUE=0
RESUME_VALUE=""
SESSION_ID=""
FORK_SESSION=0
SETTINGS=""
ADD_DIRS=()
POSITIONALS=()

# --- Parse options (order-independent flags plus up to two positionals: a
# directory and/or a prompt, sorted out after the loop) ---
while [ $# -gt 0 ]; do
    case "$1" in
        -m|--model)  MODEL_INPUT="${2:-}"; shift 2 ;;
        -s|--suffix) NAME_SUFFIX="${2:-}"; SUFFIX_EXPLICIT=1; shift 2 ;;
        -d|--dir)    DIR_OVERRIDE="${2:-}"; shift 2 ;;
        --config-dir)
            if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
                echo "--config-dir requires a directory" >&2; exit 2
            fi
            CONFIG_DIR_OVERRIDE="$2"; shift 2 ;;
        -e|--effort) EFFORT="${2:-}"; shift 2 ;;
        -t|--tui)    TUI_MODE="${2:-}"; shift 2 ;;
        -c|--continue) CONTINUE=1; shift ;;
        -r|--resume)
            if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
                echo "--resume requires a session id or search term" >&2; exit 2
            fi
            RESUME_VALUE="$2"; shift 2 ;;
        --session-id)
            if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
                echo "--session-id requires a UUID" >&2; exit 2
            fi
            SESSION_ID="$2"; shift 2 ;;
        --fork-session) FORK_SESSION=1; shift ;;
        --settings)
            if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
                echo "--settings requires a file path or JSON" >&2; exit 2
            fi
            SETTINGS="$2"; shift 2 ;;
        -a|--add-dir)
            if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
                echo "--add-dir requires a directory" >&2; exit 2
            fi
            ADD_DIRS+=( "$2" ); shift 2 ;;
        -p|--prompt) PROMPT="${2:-}"; PROMPT_SET=1; shift 2 ;;
        -h|--help)   usage; exit 0 ;;
        --)          shift
                     POSITIONALS+=( "$@" ); set -- ;;
        -*)          echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
        *)           POSITIONALS+=( "$1" ); shift ;;
    esac
done

# --- Sort positionals into a working directory and/or an initial prompt ---
# The first or last positional may be an existing directory; the other one (if
# any) is the prompt. A lone positional is a directory if one exists by that
# name, else it is the prompt. --prompt and --dir count as already supplying
# their half, so an extra positional then has to be the other half.
POSITIONAL_DIR=""
case "${#POSITIONALS[@]}" in
    0) ;;
    1) if [ -d "${POSITIONALS[0]}" ] && [ -z "$DIR_OVERRIDE" ]; then
           POSITIONAL_DIR="${POSITIONALS[0]}"
       elif [ "$PROMPT_SET" -eq 0 ]; then
           PROMPT="${POSITIONALS[0]}"; PROMPT_SET=1
       else
           echo "Unexpected extra argument: ${POSITIONALS[0]}" >&2; exit 2
       fi ;;
    2) if [ -n "$DIR_OVERRIDE" ] || [ "$PROMPT_SET" -eq 1 ]; then
           echo "Too many positional arguments (--dir/--prompt already given): ${POSITIONALS[*]}" >&2
           exit 2
       elif [ -d "${POSITIONALS[0]}" ]; then
           POSITIONAL_DIR="${POSITIONALS[0]}"; PROMPT="${POSITIONALS[1]}"; PROMPT_SET=1
       elif [ -d "${POSITIONALS[1]}" ]; then
           POSITIONAL_DIR="${POSITIONALS[1]}"; PROMPT="${POSITIONALS[0]}"; PROMPT_SET=1
       else
           echo "Two positional arguments given but neither is an existing directory: ${POSITIONALS[*]}" >&2
           exit 2
       fi ;;
    *) echo "Too many positional arguments (expected at most a directory and a prompt): ${POSITIONALS[*]}" >&2
       exit 2 ;;
esac
if [ -n "$POSITIONAL_DIR" ]; then
    DIR_OVERRIDE="$POSITIONAL_DIR"
fi

if [ "$CONTINUE" -eq 1 ] && [ -n "$RESUME_VALUE" ]; then
    echo "--continue and --resume are mutually exclusive" >&2
    exit 2
fi

# claude enforces these rules itself, but its error would vanish with the
# detached screen, so check them here where the caller sees it.
RESUMING=0
if [ "$CONTINUE" -eq 1 ] || [ -n "$RESUME_VALUE" ]; then
    RESUMING=1
fi
if [ "$FORK_SESSION" -eq 1 ] && [ "$RESUMING" -eq 0 ]; then
    echo "--fork-session only applies with --continue or --resume" >&2
    exit 2
fi
if [ -n "$SESSION_ID" ]; then
    uuid_pattern='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
    if ! [[ "$SESSION_ID" =~ $uuid_pattern ]]; then
        echo "--session-id must be a valid UUID, got: $SESSION_ID" >&2
        exit 2
    fi
    if [ "$RESUMING" -eq 1 ] && [ "$FORK_SESSION" -eq 0 ]; then
        echo "--session-id with --continue or --resume also requires --fork-session" >&2
        exit 2
    fi
fi

# A continued or resumed conversation should pick up as it was, so the
# "Wait for further instructions" default is only for brand-new sessions.
if [ "$PROMPT_SET" -eq 0 ]; then
    if [ "$RESUMING" -eq 1 ]; then
        PROMPT=""
    else
        PROMPT="Wait for further instructions"
    fi
fi

case "$TUI_MODE" in
    fullscreen|default) : ;;
    *) echo "Invalid --tui mode: $TUI_MODE (expected fullscreen or default)" >&2
       exit 2 ;;
esac

# --- Resolve model shorthand to (full id, short label) ---
# An empty MODEL_INPUT leaves MODEL_ID empty: no --model flag is passed and
# the account default model is used. Known shorthands expand to their full id
# and contribute a short label used as the display-name suffix. An unrecognized
# value is passed through verbatim, with a sanitized label derived from it.
MODEL_ID=""
MODEL_LABEL=""
case "$MODEL_INPUT" in
    "" )
        : ;;
    fable )
        MODEL_ID="claude-fable-5"; MODEL_LABEL="fable" ;;
    claude-fable-5 )
        MODEL_ID="$MODEL_INPUT"; MODEL_LABEL="fable" ;;
    opus )
        MODEL_ID="claude-opus-4-8"; MODEL_LABEL="opus" ;;
    claude-opus-4-8|"claude-opus-4-8[1m]" )
        MODEL_ID="$MODEL_INPUT"; MODEL_LABEL="opus" ;;
    sonnet )
        MODEL_ID="claude-sonnet-5"; MODEL_LABEL="sonnet" ;;
    claude-sonnet-5 )
        MODEL_ID="$MODEL_INPUT"; MODEL_LABEL="sonnet" ;;
    haiku )
        MODEL_ID="claude-haiku-4-5-20251001"; MODEL_LABEL="haiku" ;;
    claude-haiku-4-5-20251001 )
        MODEL_ID="$MODEL_INPUT"; MODEL_LABEL="haiku" ;;
    * )
        MODEL_ID="$MODEL_INPUT"
        MODEL_LABEL="$(printf '%s' "$MODEL_INPUT" \
            | tr '[:upper:]' '[:lower:]' \
            | sed -e 's/^claude-//' -e 's/[^a-z0-9]\{1,\}/-/g' \
                  -e 's/^-//' -e 's/-$//')"
        ;;
esac

# A model-derived label becomes the name suffix unless one was
# given explicitly with --suffix.
if [ "$SUFFIX_EXPLICIT" -eq 0 ] && [ -n "$MODEL_LABEL" ]; then
    NAME_SUFFIX="$MODEL_LABEL"
fi

# Sanitize the suffix so it is safe inside a screen/RC display name. A `/`
# breaks screen names (screen reads `a/b` as <account>/<name>), and a `$`
# would be expanded by `screen -X stuff`.
if [ -n "$NAME_SUFFIX" ]; then
    NAME_SUFFIX="$(printf '%s' "$NAME_SUFFIX" \
        | sed -e 's/[^A-Za-z0-9#_-]\{1,\}/-/g' -e 's/^-//' -e 's/-$//')"
fi

# Pick the Remote Control display-name prefix for this machine:
# First check RUNPOD_POD_ID to see if we're a Runpod node.
# If not, check `hostname` to determine which machine we are.
# Unrecognized machines fall back to the lowercased short
# hostname (tr, not ${var,,}, for Bash 3.2/macOS).
# Extend this section manually as new computers are added.
if [ -n "${RUNPOD_POD_ID:-}" ]; then
    PREFIX="runpod"
else
    HOST_SHORT="$(hostname -s)"
    case "$HOST_SHORT" in
        Jaspers-Mac*) PREFIX="mac" ;;
        jaspberrypi)  PREFIX="rpi" ;;
        thorax)       PREFIX="thorax" ;;
        *)            PREFIX="$(printf '%s' "$HOST_SHORT" | tr '[:upper:]' '[:lower:]')" ;;
    esac
fi

# Run claude under $CLAUDE_HOME where defined, else our own $HOME. Exported so
# the claude we screen-launch below inherits it, rather than relying on our caller.
claude_home="${CLAUDE_HOME:-$HOME}"
export HOME="$claude_home"

# When resuming by session id without --dir, run in the directory the
# conversation started in, read from the first "cwd" in its transcript.
# Searches every account's config dir, since the account is chosen from the
# working directory below.
TRANSCRIPT_DIR=""
uuid_pattern='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
if [ -n "$RESUME_VALUE" ] && [ -z "$DIR_OVERRIDE" ] && [[ "$RESUME_VALUE" =~ $uuid_pattern ]]; then
    for transcript in ${CONFIG_DIR_OVERRIDE:+"$CONFIG_DIR_OVERRIDE"/projects/*/"$RESUME_VALUE".jsonl} \
                      "$claude_home"/.claude*/projects/*/"$RESUME_VALUE".jsonl; do
        [ -f "$transcript" ] || continue
        # sed quits at the first match itself: piping to `head -n 1` can kill sed
        # with SIGPIPE, which pipefail and set -e turn into a silent exit.
        TRANSCRIPT_DIR="$(sed -n '/"cwd":"[^"]*"/{s/.*"cwd":"\([^"]*\)".*/\1/p;q;}' "$transcript")"
        if [ -n "$TRANSCRIPT_DIR" ] && [ ! -d "$TRANSCRIPT_DIR" ]; then
            echo "Warning: conversation's directory $TRANSCRIPT_DIR no longer exists;" \
                 "using the default working directory" >&2
            TRANSCRIPT_DIR=""
        fi
        break
    done
fi

# Resolve work directory: --dir wins, then the resumed conversation's
# directory, then $CLAUDE_WORK_DIR, then the default under the inherited
# config dir. Canonicalize so the path used as a key in .claude.json matches
# what claude itself will use at startup.
WORK_DIR_RAW="${DIR_OVERRIDE:-${TRANSCRIPT_DIR:-${CLAUDE_WORK_DIR:-${CLAUDE_CONFIG_DIR:-$claude_home/.claude}/remote-sessions}}}"
mkdir -p "$WORK_DIR_RAW"
WORK_DIR="$(cd "$WORK_DIR_RAW" && pwd -P)"

# Pick the account from the working directory, using the same rule as the
# interactive `claude` shell function. Exported (or unset) so the claude we
# screen-launch below inherits it.
claude_aliases_file="${SHELL_CONFIGS_DIR:-}/aliases/claude.sh"
if [ -n "$CONFIG_DIR_OVERRIDE" ]; then
    # The default dir must be selected by leaving CLAUDE_CONFIG_DIR unset, since
    # setting it moves .claude.json from beside the dir to inside it.
    if [ "$(cd "$CONFIG_DIR_OVERRIDE" && pwd -P)" = "$(cd "$claude_home/.claude" && pwd -P)" ]; then
        unset CLAUDE_CONFIG_DIR
    else
        export CLAUDE_CONFIG_DIR="$CONFIG_DIR_OVERRIDE"
    fi
elif [ -n "${SHELL_CONFIGS_DIR:-}" ] && [ -f "$claude_aliases_file" ]; then
    source "$claude_aliases_file"
    directory_config_dir="$(claude_config_dir_for_directory "$WORK_DIR")"
    if [ -n "$directory_config_dir" ]; then
        export CLAUDE_CONFIG_DIR="$directory_config_dir"
    else
        unset CLAUDE_CONFIG_DIR
    fi
fi

# .claude.json normally sits *beside* the config dir, but claude moves it
# *inside* when $CLAUDE_CONFIG_DIR is set. Mirror both so we write the trust
# setting to the file claude will actually read.
if [ -n "${CLAUDE_CONFIG_DIR:-}" ]; then
    claude_config_dir="$CLAUDE_CONFIG_DIR"
    claude_json="$CLAUDE_CONFIG_DIR/.claude.json"
else
    claude_config_dir="$claude_home/.claude"
    claude_json="$claude_home/.claude.json"
fi

# A requested session id must not already belong to a saved conversation;
# that conversation should be continued with --resume instead.
if [ -n "$SESSION_ID" ]; then
    for transcript in "$claude_config_dir"/projects/*/"$SESSION_ID".jsonl; do
        if [ -e "$transcript" ]; then
            echo "--session-id $SESSION_ID already has a transcript at" \
                 "$transcript; use --resume to continue it" >&2
            exit 2
        fi
    done
fi

# Ensure .claude.json marks the working directory and every --add-dir as
# trusted. An untrusted --add-dir makes claude ask "Adding a new directory ...
# do you trust it?" at startup, which hangs an unattended session.
trusted_dirs="$WORK_DIR"
for add_dir in "${ADD_DIRS[@]+"${ADD_DIRS[@]}"}"; do
    if [ -d "$add_dir" ]; then
        trusted_dirs+=$'\n'"$(cd "$add_dir" && pwd -P)"
    fi
done
CLAUDE_JSON="$claude_json" TRUSTED_DIRS="$trusted_dirs" python3 <<'EOF'
import json, os
p = os.environ["CLAUDE_JSON"]
try:
    with open(p) as f:
        d = json.load(f)
except FileNotFoundError:
    d = {}
projects = d.setdefault("projects", {})
for trusted_dir in os.environ["TRUSTED_DIRS"].splitlines():
    entry = projects.setdefault(trusted_dir, {})
    entry["hasTrustDialogAccepted"] = True
with open(p, "w") as f:
    json.dump(d, f, indent=2)
EOF

# Auto-number the session: pick the lowest unused N among existing
# claude-N[_<suffix>] screens, so killed sessions free up their numbers.
# (Sorted list instead of an associative array — works on Bash 3.2 / macOS.)
existing_ns="$(screen -ls 2>/dev/null \
    | grep -oE '\.claude-[0-9]+' \
    | sed 's/.*-//' \
    | sort -n -u || true)"

N=1
while printf '%s\n' "$existing_ns" | grep -qx "$N"; do
    N=$(( N + 1 ))
done
SCREEN_NAME="claude-${N}"
RC_DISPLAY_NAME="${PREFIX}-${N}"
if [ -n "$NAME_SUFFIX" ]; then
    SCREEN_NAME="${SCREEN_NAME}_${NAME_SUFFIX}"
    RC_DISPLAY_NAME="${RC_DISPLAY_NAME}_${NAME_SUFFIX}"
fi

cd "$WORK_DIR"

# GNU screen before version 5.0 cannot render 24-bit truecolor: when
# COLORTERM=truecolor is set, claude emits truecolor background sequences that
# these older screen versions mangle into reverse-video boxes (dark text on a
# light background). screen launches claude directly below, with no intervening
# shell to source shell_misc.sh (which performs this same unset for interactive
# in-screen shells), so we must drop the hint here in the environment that
# screen, and therefore claude, inherits. claude then falls back to 256-color,
# which screen renders correctly. screen 5.0 and later support truecolor, so
# leave COLORTERM untouched there.
screen_major_version="$(screen --version 2>/dev/null | sed -n 's/^Screen version \([0-9][0-9]*\).*/\1/p')"
if [ -n "$screen_major_version" ] && [ "$screen_major_version" -lt 5 ]; then
    unset COLORTERM
fi
unset screen_major_version

# Assemble the claude command. --model is only added when a model was
# requested, so the default (no flag) behavior is unchanged.
CLAUDE_ARGS=( --remote-control --name "$RC_DISPLAY_NAME" )
# claude's --add-dir takes any number of values, so it must be followed by
# another option, or it swallows the prompt as one more directory.
for add_dir in "${ADD_DIRS[@]+"${ADD_DIRS[@]}"}"; do
    CLAUDE_ARGS+=( --add-dir "$add_dir" )
done
CLAUDE_ARGS+=( --permission-mode auto --effort "$EFFORT" )
if [ -n "$MODEL_ID" ]; then
    CLAUDE_ARGS+=( --model "$MODEL_ID" )
fi
if [ "$CONTINUE" -eq 1 ]; then
    CLAUDE_ARGS+=( --continue )
fi
if [ -n "$RESUME_VALUE" ]; then
    CLAUDE_ARGS+=( --resume "$RESUME_VALUE" )
fi
if [ "$FORK_SESSION" -eq 1 ]; then
    CLAUDE_ARGS+=( --fork-session )
fi
if [ -n "$SESSION_ID" ]; then
    CLAUDE_ARGS+=( --session-id "$SESSION_ID" )
fi
if [ -n "$SETTINGS" ]; then
    CLAUDE_ARGS+=( --settings "$SETTINGS" )
fi
if [ -n "$PROMPT" ]; then
    CLAUDE_ARGS+=( "$PROMPT" )
fi

# This script is often run by another Claude session (e.g. claude-boss),
# which automatically sets CLAUDE_CODE_CHILD_SESSION=1 in the new Claude, which
# stops the new Claude from saving its transcript to ~/.claude/projects. Setting
# CLAUDE_CODE_FORCE_SESSION_PERSISTENCE=1 overrides that behavior, making the
# transcript save to the projects folder like a typical (non-child) session.
#
# CLAUDE_CODE_NO_FLICKER picks the renderer: 1 fullscreen, 0 classic. Set here
# rather than with /tui, which relaunches claude and drops this variable. Passed
# in both directions so the renderer never falls back to claude's own default.
#
# Classic (default) is the default renderer: it prints the conversation to the
# normal terminal, so screen's copy mode (ctrl+A esc) can scroll the history.
# Fullscreen instead keeps scrollback inside claude, driven by the mouse wheel,
# but this script disables mouse tracking (see below), which would leave
# fullscreen with no working way to scroll back here.
#
# CLAUDE_CODE_DISABLE_MOUSE=1 stops claude from enabling xterm mouse tracking.
# Without it, moving the mouse over an attached terminal streams mouse-motion
# escape sequences that, through the screen + SSH + Apple Terminal.app chain,
# are not consumed and instead leak into claude's input box as junk text (e.g.
# "66;1M65;2M50M3..."). These fleet sessions are driven by another agent over
# screen, not by a human moving a mouse inside claude, and the intended reader
# scrolls conversation history with screen's own copy mode (ctrl+A esc), which
# this does not affect. The only thing disabled is claude's in-process
# mouse-wheel scrolling, which was already unusable through this chain anyway
# (it is what produced the junk). Scoped to launches from this script rather
# than set globally, so self-launched claude sessions outside screen keep
# normal mouse scrolling.
#
# CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false turns off the grey "ghost text"
# hint in the input box (accepted with Tab; the "Prompt suggestions" toggle in
# /config). A screen hardcopy can't tell this hint from a real typed draft, so
# it misleads the agents that drive these sessions over screen. The interactive
# --prompt-suggestions CLI flag does NOT control this - the env var does, as a
# per-session in-memory override that writes nothing to global settings.json.
if [ "$TUI_MODE" = "fullscreen" ]; then NO_FLICKER=1; else NO_FLICKER=0; fi
screen -dmS "$SCREEN_NAME" env CLAUDE_CODE_FORCE_SESSION_PERSISTENCE=1 \
    CLAUDE_CODE_DISABLE_MOUSE=1 \
    CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false \
    "CLAUDE_CODE_NO_FLICKER=$NO_FLICKER" claude "${CLAUDE_ARGS[@]}"

echo "Launched detached screen: $SCREEN_NAME"
echo "  Working directory:   $WORK_DIR"
echo "  Remote Control name: $RC_DISPLAY_NAME"
echo "  Claude config dir:   $claude_config_dir"
echo "  Model:               ${MODEL_ID:-<account default>}"
echo "  Effort level:        $EFFORT"
echo "  Renderer:            $TUI_MODE"
if [ "$CONTINUE" -eq 1 ]; then
    echo "  Conversation:        continuing the most recent one in this directory"
elif [ -n "$RESUME_VALUE" ]; then
    echo "  Conversation:        resuming $RESUME_VALUE"
fi
if [ "$FORK_SESSION" -eq 1 ]; then
    echo "  Fork:                yes, into a new session id"
fi
if [ -n "$SESSION_ID" ]; then
    echo "  Session id:          $SESSION_ID"
fi
if [ -n "$SETTINGS" ]; then
    echo "  Extra settings:      $SETTINGS"
fi
echo "  Initial prompt:     ${PROMPT:-<none>}"
echo "  Attach with:         screen -r $SCREEN_NAME"
echo "  List screens:        screen -ls"
echo "  Kill session:        screen -S $SCREEN_NAME -X quit"
