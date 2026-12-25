#!/usr/bin/env bash
# Claude Code statusLine command — mirrors shell PS1
#
# This runs on every refresh, so it avoids starting programs where the shell can
# do the work itself. It must keep working in bash 3.2 (macOS), newer bash
# (Linux) and zsh. After editing, run claude/tests/test_statusline_command.py.

# Make zsh leave a pattern that matches no files as it is, like bash does.
[ -n "$ZSH_VERSION" ] && setopt no_nomatch

# Set $json_string to the value of key $2 in the JSON text $1, without starting
# jq. Fails, so that the caller can fall back to jq, unless the key appears
# exactly once and its value is a string without backslash escapes.
find_json_string() {
    local key="\"$2\":" rest
    rest="${1#*"$key"}"
    [ "$rest" != "$1" ] || return 1
    case "$rest" in *"$key"*) return 1 ;; esac
    rest="${rest# }"
    case "$rest" in '"'*'"'*) rest="${rest#?}" ;; *) return 1 ;; esac
    json_string="${rest%%\"*}"
    case "$json_string" in *\\*) return 1 ;; esac
}

# Which account usage is billed to: "<Max> " for an individual subscription,
# or "<organization name> " for a Team or Enterprise seat. CLAUDE_CONFIG_DIR is
# inherited from the Claude Code process (set by the claudew alias).
if [ -n "$CLAUDE_CONFIG_DIR" ]; then
    claude_config_file="$CLAUDE_CONFIG_DIR/.claude.json"
else
    claude_config_file="$HOME/.claude.json"
fi
# This file can be a megabyte, which takes jq a while to parse, so search it for
# the lines we need. Start that now and collect the result further down, so that
# it runs while the rest of the script does.
exec 3< <(LC_ALL=C grep '^    "organization[TN]' "$claude_config_file" 2>/dev/null)

IFS= read -r -d '' input
if find_json_string "$input" current_dir; then
    cwd="$json_string"
else
    cwd=$(printf '%s' "$input" | jq -r '.workspace.current_dir // .cwd')
fi
project_skills_dir="$cwd/.claude/skills"

# Mirror PS1 `\w`: abbreviate $HOME to ~
case "$cwd" in
    "$HOME") cwd="~" ;;
    "$HOME"/*) cwd="~${cwd#"$HOME"}" ;;
esac

host="${HOSTNAME:-${HOST:-$(hostname -s)}}"
host="${host%%.*}"
# Only bash 4.2 and newer can format the time without starting `date`.
printf -v time_str '%(%H:%M:%S)T' -1 2>/dev/null || time_str=$(date +%H:%M:%S)

# settings.json refers to this script and the hooks by their path in
# $HOME/.claude, even when CLAUDE_CONFIG_DIR points somewhere else. This
# script's link there tells us where the repo is.
config_dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
repo_claude_dir=$(readlink "$HOME/.claude/statusline-command.sh")
repo_claude_dir="${repo_claude_dir%/*}"

# Collect the symlinks made by configure.sh that are missing, dead, or replaced
# by a regular file (which has happened to settings.json), since changes then
# stop flowing between the repo and the config directory.
broken_links=()
if [ -d "$repo_claude_dir" ]; then
    # `-ef` means "is the same file", however many links it takes to get there.
    [ "$config_dir/settings.json" -ef "$repo_claude_dir/settings.json" ] \
        || broken_links+=("settings.json")
    for hook in "$repo_claude_dir"/hooks/*.sh; do
        [ -e "$hook" ] || continue
        [ "$HOME/.claude/hooks/${hook##*/}" -ef "$hook" ] \
            || broken_links+=("hooks/${hook##*/}")
    done
else
    broken_links+=("statusline-command.sh")
    [ -L "$config_dir/settings.json" ] || broken_links+=("settings.json")
fi

# Linking each skill is optional, so an absent one is fine. Report only dead
# links, and skills from this repo that are present but are not links.
for skill in "$config_dir"/skills/*; do
    if [ -L "$skill" ]; then
        [ -e "$skill" ] || broken_links+=("skills/${skill##*/}")
    elif [ -d "$repo_claude_dir" ] && [ -e "$skill" ] \
            && [ -e "$repo_claude_dir/skills/${skill##*/}" ]; then
        broken_links+=("skills/${skill##*/}")
    fi
done

# Also report dead links in the current directory's own skills folder, unless
# that is the folder just checked (as it is when working in $HOME).
if [ ! "$project_skills_dir" -ef "$config_dir/skills" ]; then
    for skill in "$project_skills_dir"/*; do
        if [ -L "$skill" ] && [ ! -e "$skill" ]; then
            broken_links+=("./.claude/skills/${skill##*/}")
        fi
    done
fi

# Collect the account search started above.
IFS= read -r -d '' account_lines <&3
exec 3<&-
if find_json_string "$account_lines" organizationType; then
    organization_type="$json_string"
else
    organization_type=$(jq -r '.oauthAccount.organizationType // empty' "$claude_config_file" 2>/dev/null)
fi
case "$organization_type" in
    claude_team*|claude_enterprise*)
        if find_json_string "$account_lines" organizationName; then
            organization_name="$json_string"
        else
            organization_name=$(jq -r '.oauthAccount.organizationName' "$claude_config_file")
        fi
        account_label="<$organization_name> " ;;
    *)
        account_label="<Max> " ;;
esac

# Bold orange for host and cwd, then reset
printf '%s[%s]\033[01;38;5;208m%s\033[00m:\033[01;38;5;208m%s\033[0m' \
    "$account_label" "$time_str" "$host" "$cwd"
if [ ${#broken_links[@]} -gt 0 ]; then
    printf ' \033[01;31m⚠ broken symlinks: %s\033[0m' "${broken_links[*]}"
fi
