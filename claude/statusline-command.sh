#!/usr/bin/env bash
# Claude Code statusLine command — mirrors shell PS1

input=$(cat)
cwd=$(echo "$input" | jq -r '.workspace.current_dir // .cwd')
project_skills_dir="$cwd/.claude/skills"

# Mirror PS1 `\w`: abbreviate $HOME to ~
case "$cwd" in
    "$HOME") cwd="~" ;;
    "$HOME"/*) cwd="~${cwd#$HOME}" ;;
esac

# Which account usage is billed to: "<Max> " for an individual subscription,
# or "<organization name> " for a Team or Enterprise seat. CLAUDE_CONFIG_DIR is
# inherited from the Claude Code process (set by the claudew alias).
if [ -n "$CLAUDE_CONFIG_DIR" ]; then
    claude_config_file="$CLAUDE_CONFIG_DIR/.claude.json"
else
    claude_config_file="$HOME/.claude.json"
fi
organization_type=$(jq -r '.oauthAccount.organizationType // empty' "$claude_config_file" 2>/dev/null)
case "$organization_type" in
    claude_team*|claude_enterprise*)
        account_label="<$(jq -r '.oauthAccount.organizationName' "$claude_config_file")> " ;;
    *)
        account_label="<Max> " ;;
esac

host=$(hostname -s)
time_str=$(date +%H:%M:%S)

# Bold orange for host and cwd, then reset
printf '%s[%s]\033[01;38;5;208m%s\033[00m:\033[01;38;5;208m%s\033[0m' \
    "$account_label" "$time_str" "$host" "$cwd"

# Warn when a symlink made by configure.sh is missing, dead, or replaced by a
# regular file (Claude Code has done that to settings.json), since changes then
# stop flowing between the repo and the config directory. This runs on every
# refresh, so it uses only bash builtins apart from the single readlink.
config_dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
broken_links=()
check_link() {
    if [ ! -L "$config_dir/$1" ] || [ ! -e "$config_dir/$1" ]; then
        broken_links+=("$1")
    fi
}
check_link settings.json
check_link statusline-command.sh

# This script's own link is what tells us where the repo is.
repo_claude_dir=$(readlink "$config_dir/statusline-command.sh")
repo_claude_dir="${repo_claude_dir%/*}"
if [ -d "$repo_claude_dir" ]; then
    for hook in "$repo_claude_dir"/hooks/*.sh; do
        check_link "hooks/${hook##*/}"
    done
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

if [ ${#broken_links[@]} -gt 0 ]; then
    printf ' \033[01;31m⚠ broken symlinks: %s\033[0m' "${broken_links[*]}"
fi
