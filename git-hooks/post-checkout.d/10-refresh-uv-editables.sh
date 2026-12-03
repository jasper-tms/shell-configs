#!/bin/bash
# On a fresh clone (previous HEAD is all zeros), registers the repo in the
# local-packages registry if it's one of your own (jasper-tms/NeLy-EPFL).
# Always refreshes the auto-generated [tool.uv.sources] block.
#
# `git worktree add` also reports an all-zero previous HEAD, but registering a
# worktree would re-point the package's registry entry from the main checkout
# to that worktree, so every other project's editable install would follow
# whichever worktree was created last (and silently break once it's removed).
# A linked worktree's git dir differs from its shared common dir, which is how
# we tell it apart from a genuine clone (see also 20-symlink-skills.sh). The
# worktree's own [tool.uv.sources] block is still refreshed below, so it keeps
# using your local clones of its dependencies.
set -e

repo_root="$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0

if [ "$1" = "0000000000000000000000000000000000000000" ] &&
   [ "$(git rev-parse --git-dir 2>/dev/null)" = "$(git rev-parse --git-common-dir 2>/dev/null)" ]; then
    refresh-uv-editables --fresh-clone "$repo_root" || true
fi

if [ -f "$repo_root/pyproject.toml" ]; then
    refresh-uv-editables "$repo_root/pyproject.toml" || true
fi
