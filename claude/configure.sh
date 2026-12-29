#!/bin/bash
# One-time configuration steps to get the files in this folder
# to be seen and used by Claude Code. Run this file as a script
# or run the commands yourself.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd -P)"

# Where Claude reads its config from: $CLAUDE_CONFIG_DIR (Claude's own variable)
# if set, else the home Claude runs under. That home is $CLAUDE_HOME on machines
# that launch Claude with an overridden HOME (see runpod-config/pods/pod_init.sh),
# and plain $HOME everywhere else.
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-${CLAUDE_HOME:-$HOME}/.claude}"

# Make sure the config dir exists before we try to symlink into it.
mkdir -p "$CLAUDE_DIR"
echo "Configuring Claude in $CLAUDE_DIR"

# Symlink settings.json
ln -snvf "$SCRIPT_DIR/settings.json" "$CLAUDE_DIR/settings.json"

# Symlink statusline-command.sh
ln -snvf "$SCRIPT_DIR/statusline-command.sh" "$CLAUDE_DIR/statusline-command.sh"

# Symlink hook scripts. settings.json references these by their installed path
# ($HOME/.claude/hooks/...), so they must live under $CLAUDE_DIR to be found.
mkdir -p "$CLAUDE_DIR/hooks"
for hook in "$SCRIPT_DIR"/hooks/*.sh; do
    ln -snvf "$hook" "$CLAUDE_DIR/hooks/$(basename "$hook")"
done

# Ensure the global CLAUDE.md references this repo's CLAUDE.md as its first line.
GLOBAL_CLAUDE_MD="$CLAUDE_DIR/CLAUDE.md"
REF_LINE="@$SCRIPT_DIR/CLAUDE.md"
if [ ! -f "$GLOBAL_CLAUDE_MD" ]; then
    echo "$REF_LINE" > "$GLOBAL_CLAUDE_MD"
    echo "created $GLOBAL_CLAUDE_MD with reference to $SCRIPT_DIR/CLAUDE.md"
elif ! grep -Fxq "$REF_LINE" "$GLOBAL_CLAUDE_MD"; then
    printf '%s\n%s' "$REF_LINE" "$(cat "$GLOBAL_CLAUDE_MD")" > "$GLOBAL_CLAUDE_MD"
    echo "prepended reference to $SCRIPT_DIR/CLAUDE.md in $GLOBAL_CLAUDE_MD"
fi

# Keep the global skills in the agent-agnostic ~/.agents/skills, and make Claude's
# own skills folder a symlink to it. An existing real folder is moved over, but
# only if there is nothing at the destination yet. (Skipped when
# $CLAUDE_CONFIG_DIR is set, since that config may be one of several.)
if [ -z "$CLAUDE_CONFIG_DIR" ] && [ ! -L "$CLAUDE_DIR/skills" ]; then
    AGENTS_DIR="${CLAUDE_HOME:-$HOME}/.agents"
    if [ -e "$CLAUDE_DIR/skills" ] && [ -e "$AGENTS_DIR/skills" ]; then
        echo "WARNING: $CLAUDE_DIR/skills and $AGENTS_DIR/skills both exist;" \
             "merge them by hand, then symlink the first to the second" >&2
    else
        mkdir -p "$AGENTS_DIR"
        if [ -e "$CLAUDE_DIR/skills" ]; then
            mv "$CLAUDE_DIR/skills" "$AGENTS_DIR/skills"
        else
            mkdir -p "$AGENTS_DIR/skills"
        fi
        ln -snvf ../.agents/skills "$CLAUDE_DIR/skills"
    fi
fi

# Offer to link this repo's skills into the global skills folder. Some
# skills here are only relevant on some machines (work vs personal), so this
# prompts for which ones to install rather than linking them all. Passing
# $SCRIPT_DIR keeps the search to this repo's claude/skills folder. (Called by
# path since shell_scripts/ may not be on PATH yet on a freshly set up machine.)
"$SCRIPT_DIR/../shell_scripts/symlink-skills" "$SCRIPT_DIR"

# Claude rewrites settings.json when a session changes the model or effort.
# Making it read-only stops that but also breaks the slash commands that save a
# setting -- /tui then fails instead of switching -- so reset it by hand.
#chmod -w "$SCRIPT_DIR" "$SCRIPT_DIR/settings.json"
