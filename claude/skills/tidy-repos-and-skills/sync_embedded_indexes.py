#!/usr/bin/env python3
"""
Refresh the skill indexes embedded in the `project-*` skills of a skills folder.

A `project-*` skill can hold copies of the skill indexes of its project's repos,
so that agents outside those repos can see their skills. A copy starts with a
line like

    # Skill index for `<repo>/<skills folder>/`

This pulls the repo that SKILLS_DIR belongs to and each such project repo (which
must be cloned next to it), rebuilds the indexes from the projects' skills, and
commits and pushes the `project-*` skills whose copy was out of date. Nothing in
the project repos is changed.

A problem with one project needs attention but does not stop the others.
Problems with the skills folder's own repo make the run fail.

Usage
-----
From the script of a scheduled task (see the scheduled-tasks skill), which sets
the `TASK_REPORT_FILE` that the report is written to:

    sync_embedded_indexes.py SKILLS_DIR             pull, update, commit, push
    sync_embedded_indexes.py SKILLS_DIR --dry-run   only report what is out of
                                                    date
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys

import build_index

EMBEDDED_INDEX = re.compile(
    r'^# Skill index for `(?P<repo>[^/`]+)/(?P<folder>[^`]+)/`\n'
    r'Each line below .*\n'
    r'(?:- .*(?:\n|\Z))*',
    re.MULTILINE)


def git(repo: pathlib.Path, *arguments: str) -> str:
    """
    Run a git command in `repo` and return its output, or raise if it fails.
    """
    return subprocess.run(['git', '-C', str(repo), *arguments], check=True,
                          text=True, stdout=subprocess.PIPE).stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('skills_dir', type=pathlib.Path)
    parser.add_argument('--dry-run', action='store_true',
                        help='only report what is out of date')
    options = parser.parse_args()
    skills_dir = options.skills_dir.resolve()
    home_repo = pathlib.Path(git(skills_dir, 'rev-parse', '--show-toplevel'))

    if not options.dry_run:
        git(home_repo, 'pull', '--ff-only')
        # The push below must not take along somebody's unpushed work.
        if git(home_repo, 'rev-list', '@{upstream}..HEAD'):
            sys.exit(f'{home_repo} has unpushed commits')

    updated = []
    problems = []
    for skill in sorted(skills_dir.glob('project-*/SKILL.md')):
        name = skill.parent.name
        old_text = skill.read_text(encoding='utf-8')
        new_text = old_text
        for embedded in EMBEDDED_INDEX.finditer(old_text):
            project = home_repo.parent / embedded['repo']
            project_skills = project / embedded['folder']
            if not (project / '.git').exists():
                problems.append(f'{name}: {project} is not cloned')
                continue
            if not options.dry_run:
                try:
                    git(project, 'pull', '--ff-only')
                except subprocess.CalledProcessError:
                    problems.append(f'{name}: {project} could not be pulled '
                                    '(see output.log)')
                    continue
            # An empty index would mean that the skills moved, not that the
            # project has none.
            if not any(project_skills.glob('*/SKILL.md')):
                problems.append(f'{name}: no skills in {project_skills}')
                continue
            new_text = new_text.replace(
                embedded[0], build_index.build_index(project_skills))
        if new_text == old_text:
            continue
        if git(home_repo, 'status', '--porcelain', '--', str(skill)):
            problems.append(f'{name}: out of date, but not updated because it '
                            'has uncommitted changes')
            continue
        updated.append(name)
        if not options.dry_run:
            skill.write_text(new_text, encoding='utf-8')

    if updated and not options.dry_run:
        git(home_repo, 'commit', '-m', 'Refresh skill indexes in project skills',
            '--', *[str(skills_dir / name / 'SKILL.md') for name in updated])
        git(home_repo, 'push')

    if problems:
        status = 'attention'
        headline = f'{len(problems)} problem(s) with project skill indexes'
    elif updated:
        status = 'report'
        headline = (('Would update ' if options.dry_run else 'Updated ')
                    + ', '.join(updated))
    else:
        status = 'quiet'
        headline = 'All project skill indexes are up to date'
    details = problems + [
        f'{name}: {"out of date" if options.dry_run else "updated"}'
        for name in updated]
    pathlib.Path(os.environ['TASK_REPORT_FILE']).write_text(
        '\n'.join([f'STATUS: {status}', f'HEADLINE: {headline}', '', *details])
        + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
