#!/usr/bin/env python3
"""
Build an INDEX.md advertising the skills in an agent-skills folder.

A skill folder is not always auto-discovered from wherever an agent is
working, so each such folder carries an INDEX.md that lists its skills'
names and one-line descriptions. Another skill can point agents at that
INDEX.md so they can pick the right SKILL.md to open.

Usage
-----
    build_index.py [SKILLS_DIR]

SKILLS_DIR defaults to the current directory. Every immediate subdirectory
that contains a SKILL.md is indexed. The INDEX.md is (over)written in
SKILLS_DIR and looks exactly like this, and nothing more:

    # Skill index for `<repo-relative-folder>/`
    Each line below lists a single skill as `- <skill-name>: <skill-description>`. Each skill can be found alongside this INDEX.md file at `<skill-name>/SKILL.md`
    - <skill-1-name>: <description>
    - <skill-2-name>: <description>

The `<repo-relative-folder>` is the folder's path from its git repository
root, prefixed with the repo's own directory name (e.g.
`shell-configs/claude/skills`). That form is stable across every clone of
the repo, so the committed INDEX.md stays correct on other machines. If the
folder is not inside a git repository, its bare directory name is used.

Several repos hold a copy of this script. The original is
`claude/skills/tidy-repos-and-skills/build_index.py` in the
`jasper-tms/shell-configs` repo: make changes there, then copy the file over
the others so that they all stay identical.
"""
import subprocess
import sys
from pathlib import Path


def read_frontmatter(skill_md: Path) -> dict:
    """
    Return the YAML frontmatter of a SKILL.md as a flat dict of strings.

    Only the leading `---` fenced block is read, and only simple
    `key: value` lines. A value that wraps onto following indented lines
    (no `key:` of its own) is joined back into one space-separated string,
    so an accidentally hard-wrapped description still comes out whole.
    """
    lines = skill_md.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    current_key: str | None = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        stripped = line.strip()
        # A "key: value" line starts a new field; anything else continues
        # the value of the field above it.
        if current_key is not None and (not stripped or line[0] in " \t") \
                and ":" not in stripped.split(" ", 1)[0]:
            fields[current_key] = (fields[current_key] + " " + stripped).strip()
            continue
        if ":" in stripped:
            key, _, value = stripped.partition(":")
            key = key.strip()
            value = value.strip()
            if (value.startswith('"') and value.endswith('"')) or \
                    (value.startswith("'") and value.endswith("'")):
                value = value[1:-1]
            fields[key] = value
            current_key = key
        else:
            current_key = None
    return fields


def repo_relative_folder(skills_dir: Path) -> str:
    """
    Return skills_dir's path from its git repo root, prefixed with the
    repo's own directory name (e.g. `shell-configs/claude/skills`).

    This form is identical in every clone of the repo regardless of where
    the clone lives, so it stays correct in the committed INDEX.md. In a
    git worktree, the repo's name is taken from the main clone's folder,
    not the worktree's. If skills_dir is not inside a git repository, its
    bare name is returned.
    """
    skills_dir = skills_dir.resolve()
    try:
        top, common_dir = subprocess.run(
            ["git", "-C", str(skills_dir), "rev-parse",
             "--path-format=absolute", "--show-toplevel", "--git-common-dir"],
            capture_output=True, text=True, check=True,
        ).stdout.split("\n")[:2]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return skills_dir.name
    repo_root = Path(top)
    # The common git folder is `<main clone>/.git` for the main clone and
    # all of its worktrees. Otherwise (a submodule, for example), fall back
    # to the checkout's own folder name.
    common_dir = Path(common_dir)
    repo_name = (common_dir.parent.name if common_dir.name == ".git"
                 else repo_root.name)
    relative = skills_dir.relative_to(repo_root)
    # `repo_name / relative` unless skills_dir *is* the repo root, in which
    # case relative is "." and we want just the repo name.
    if str(relative) == ".":
        return repo_name
    return f"{repo_name}/{relative.as_posix()}"


def git_ignored_names(skills_dir: Path, names: list[str]) -> set[str]:
    """
    Return the subset of `names` (immediate children of skills_dir) that git
    ignores, so the index advertises exactly the committed skills.

    This lets a skill be symlinked into the folder for local use and hidden
    from git via `.git/info/exclude` (or any .gitignore) without ever
    appearing in the committed INDEX.md. If skills_dir is not in a git
    repository, nothing is treated as ignored.
    """
    if not names:
        return set()
    try:
        result = subprocess.run(
            ["git", "-C", str(skills_dir), "check-ignore", "--stdin"],
            input="\n".join(names), capture_output=True, text=True,
        )
    except FileNotFoundError:
        return set()
    # check-ignore exits 0 when some paths are ignored, 1 when none are, and
    # 128 on error (e.g. not a git repo); only 0 and 1 carry a valid answer.
    if result.returncode not in (0, 1):
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def build_index(skills_dir: Path) -> str:
    """Return the full text of the INDEX.md for skills_dir."""
    folder = repo_relative_folder(skills_dir)
    children = sorted(skills_dir.iterdir(), key=lambda p: p.name)
    ignored = git_ignored_names(skills_dir, [c.name for c in children])

    # A skill symlinked in from another repo that is not cloned on this
    # machine is a dangling symlink. That says nothing about whether the
    # skill still exists, so keep its line from the current INDEX.md rather
    # than dropping it.
    existing_descriptions = {}
    index_path = skills_dir / "INDEX.md"
    if index_path.is_file():
        for line in index_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("- ") and ": " in line:
                name, _, description = line[2:].partition(": ")
                existing_descriptions[name] = description

    entries = []
    for child in children:
        if child.name in ignored:
            continue
        if child.is_symlink() and not child.exists():
            if child.name in existing_descriptions:
                print(f"note: {child} is a dangling symlink (its repo is "
                      "probably not cloned here); kept its existing line",
                      file=sys.stderr)
                entries.append((child.name, existing_descriptions[child.name]))
            else:
                print(f"warning: {child} is a dangling symlink with no "
                      "existing INDEX.md line to keep; left it out",
                      file=sys.stderr)
            continue
        skill_md = child / "SKILL.md"
        if not (child.is_dir() and skill_md.is_file()):
            continue
        fields = read_frontmatter(skill_md)
        name = fields.get("name", "").strip()
        if not name:
            print(f"warning: {skill_md} has no name", file=sys.stderr)
            name = child.name
        description = fields.get("description", "").strip()
        if not description:
            print(f"warning: {skill_md} has no description", file=sys.stderr)
        entries.append((name, description))

    header = f"# Skill index for `{folder}/`"
    path_line = (
        "Each line below lists a single skill as "
        "`- <skill-name>: <skill-description>`. Each skill can be found "
        "alongside this INDEX.md file at `<skill-name>/SKILL.md`"
    )
    bullets = [f"- {name}: {description}"
               for name, description in entries]
    return "\n".join([header, path_line, *bullets]) + "\n"


def main() -> None:
    skills_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    if not skills_dir.is_dir():
        sys.exit(f"not a directory: {skills_dir}")
    index_path = skills_dir / "INDEX.md"
    index_path.write_text(build_index(skills_dir), encoding="utf-8")
    print(f"wrote {index_path}")


if __name__ == "__main__":
    main()
