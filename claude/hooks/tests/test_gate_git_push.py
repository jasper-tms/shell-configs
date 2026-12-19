#!/usr/bin/env python3
"""
Tests for claude/hooks/gate-git-push.sh.

Run with:
    python3 claude/hooks/tests/test_gate_git_push.py

The hook only reads the text of a command and never runs it, so nothing is ever
pushed. No confirmation dialog opens either: the command tables run with
CLAUDE_HEADLESS=1, and the dialog tests put a stand-in `osascript` on PATH.

Set GATE_GIT_PUSH_HOOK to the path of another copy of the hook to test that one
instead. The installed hook is a symlink to the one in this repository, so any
edit to it takes effect in every running session immediately. Make larger
changes in a copy, and move them over once the tests pass.
"""
import concurrent.futures
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = os.environ.get(
    'GATE_GIT_PUSH_HOOK',
    str(Path(__file__).resolve().parent.parent / 'gate-git-push.sh'))

# Each table maps a verdict to its cases, and each case is
# (repository the command runs in, command). The verdicts are:
#   confirm  the user must confirm the push (denied when headless)
#   allow    the hook vouches for the push
#   silent   the hook has no opinion, so the normal permission flow decides
# The repositories are created in setUpModule(), named for their branch.

PLAIN_PUSHES = {
    'confirm': [
        ('on_feature', 'git push origin main'),
        ('on_feature', 'git push origin master'),
        ('on_feature', 'git push origin prod'),
        ('on_feature', 'git push -u origin main'),
        ('on_feature', 'git push origin HEAD:main'),
        ('on_feature', 'git push origin feature:main'),
        ('on_feature', 'git push origin HEAD:refs/heads/main'),
        ('on_feature', 'git push origin refs/heads/main'),
        ('on_feature', 'git push origin :main'),
        ('on_feature', 'git push origin --delete main'),
        ('on_feature', 'git push origin feature main'),
        ('on_feature', 'git push -- origin main'),
        ('on_feature', 'git push origin main # with a comment'),
        ('on_main', 'git push'),
        ('on_main', 'git push origin'),
        ('on_main', 'git push -q'),
        ('on_feature_tracking_main', 'git push'),
        ('on_detached_head', 'git push'),
        ('not_a_repository', 'git push'),
    ],
    'allow': [
        ('on_feature', 'git push'),
        ('on_feature', 'git push origin'),
        ('on_feature', 'git push origin feature'),
        ('on_feature', 'git push -u origin feature'),
        ('on_feature', 'git push origin dev 2>&1'),
        ('on_feature', 'git push origin --delete other-feature'),
        ('on_feature', 'git push origin v1.0'),
        ('on_main', 'git push origin feature'),
        ('on_main', 'git push origin main:feature'),
        ('on_feature', 'git push origin main-page'),
        ('on_feature', 'git push origin feature/main'),
        ('on_feature', 'git push origin HEAD:refs/heads/feature/main'),
    ],
}

PUSHING_HEAD = {
    'confirm': [
        ('on_main', 'git push origin HEAD'),
        ('on_main', 'git push -u origin HEAD'),
        ('on_main', 'git push origin @'),
        ('on_detached_head', 'git push origin HEAD'),
        ('on_main', 'git push -u origin "$(git branch --show-current)"'),
        ('on_main', 'git push origin $(git rev-parse --abbrev-ref HEAD)'),
        ('on_feature', 'git push origin "$(git -C /tmp branch --show-current)"'),
    ],
    'allow': [
        ('on_feature', 'git push origin HEAD'),
        ('on_feature', 'git push -u origin HEAD'),
        ('on_feature', 'git push -u origin "$(git branch --show-current)"'),
        ('on_feature', 'git push origin $(git rev-parse --abbrev-ref HEAD)'),
        # Unlike a bare push, this ignores the upstream branch.
        ('on_feature_tracking_main', 'git push origin HEAD'),
    ],
}

REDIRECTIONS = {
    'confirm': [
        ('on_main', 'git push origin 2>&1'),
        ('on_main', 'git push origin 2>&1 | tail -2'),
        ('on_main', 'git push origin > /tmp/log'),
        ('on_main', 'git push origin &> /tmp/log'),
        ('on_main', 'git push origin >/tmp/log 2>/dev/null'),
        ('on_feature', 'git push origin main>/dev/null'),
        ('on_feature', 'git push 2>&1 origin main'),
        ('on_feature', '2>/dev/null git push origin main'),
    ],
    'allow': [
        ('on_feature', 'git push origin 2>&1 | tail -2'),
        ('on_feature', 'git push -u origin feature 2>&1 | tail -2'),
        ('on_feature', 'git push origin feature > main'),
    ],
}

QUOTING = {
    'confirm': [
        ('on_feature', 'git push origin "main"'),
        ('on_feature', "git push origin 'main'"),
        ('on_feature', 'git push origin "HEAD:main"'),
        ('on_feature', 'git push origin HEAD:"main"'),
        ('on_feature', 'git push origin ma\\in'),
        ('on_feature', "git push origin $'main'"),
        ('on_feature', '"git" push origin main'),
        ('on_feature', '\\git push origin main'),
        ('on_feature', 'git "push" origin main'),
        ('on_feature', 'git push \\\n  origin main'),
        ('on_feature', 'git \\\n  push origin main'),
    ],
    'allow': [
        ('on_feature', 'git push origin "feature"'),
        ('on_feature', 'git push \\\n  -u origin \\\n  feature'),
    ],
}

VARIABLES = {
    'confirm': [
        ('on_feature', 'git push origin $branch'),
        ('on_feature', 'git push origin "$branch"'),
        ('on_feature', 'git push origin "${branch}"'),
        ('on_feature', 'git push origin "$(cat branch_name)"'),
        ('on_feature', 'git push origin `cat branch_name`'),
        ('on_feature', 'git push origin HEAD:$branch'),
        ('on_feature', 'git push origin $commit:main'),
        ('on_feature', 'git push origin m$rest'),
        ('on_feature', 'git push origin refs/$rest'),
        ('on_feature', 'git push $arguments'),
        ('on_feature', 'git push $options origin feature'),
        ('on_feature', 'git push origin {main,feature}'),
        ('on_feature', "git push origin 'refs/heads/*'"),
        ('on_feature', 'for b in main dev; do git push origin $b; done'),
    ],
    'allow': [
        # No value of the variable can turn these into a protected branch.
        ('on_feature', 'git push -u origin "issue-$number"'),
        ('on_feature', 'git push origin $commit:feature'),
        ('on_feature', 'git push "$remote" feature'),
        ('on_feature', "git push origin 'refs/heads/feature/*'"),
    ],
}

PUSH_OPTIONS = {
    'confirm': [
        ('on_main', 'git push -o ci.skip origin'),
        ('on_main', 'git push --push-option ci.skip origin'),
        ('on_feature', 'git push --all origin'),
        ('on_feature', 'git push --branches origin'),
        ('on_feature', 'git push --mirror origin'),
        ('on_feature', 'git push origin :'),
    ],
    'allow': [
        ('on_feature', 'git push -o ci.skip origin'),
        ('on_feature', 'git push -o ci.skip origin feature'),
        ('on_feature', 'git push -qu origin feature'),
        # The f belongs to the argument of -o, so this is not a forced push.
        ('on_feature', 'git push -of origin feature'),
    ],
}

FORCED_PUSHES = {
    'confirm': [
        ('on_feature', 'git push --force origin feature'),
        ('on_feature', 'git push -f'),
        ('on_feature', 'git push --force-with-lease'),
        ('on_feature', 'git push --force-with-lease=feature origin feature'),
        ('on_feature', 'git push origin feature --force'),
        ('on_feature', 'git push -fu origin feature'),
        ('on_feature', 'git push -uf origin feature'),
        ('on_feature', 'git push origin +feature'),
        ('on_feature', 'git push origin +HEAD:feature'),
        ('on_feature', 'if true; then git push --force origin main; fi'),
    ],
}

GIT_OPTIONS = {
    'confirm': [
        ('on_feature', 'git -C ../on_main push'),
        ('on_feature', 'git -C "../on_main" push'),
        ('on_feature', "git -C '../on main with spaces' push"),
        ('on_feature', 'git -C "$repository" push'),
        ('on_feature', 'git -c user.name=x push origin main'),
        ('on_feature', 'git --no-pager push origin main'),
        ('on_feature', 'git --git-dir=../on_main/.git push'),
        ('on_feature', 'GIT_DIR=../on_main/.git git push'),
        ('on_feature', '/usr/bin/git push origin main'),
    ],
    'allow': [
        ('on_main', 'git -C ../on_feature push'),
        ('on_main', 'git -C "../on_feature" push'),
        ('on_main', 'git -c user.name=x push origin feature'),
        ('on_main', 'git --git-dir=../on_feature/.git push origin feature'),
    ],
}

POSITIONS_IN_A_COMMAND = {
    'confirm': [
        ('on_feature', 'cd /tmp && git push origin main'),
        ('on_feature', 'true; git push origin main'),
        ('on_feature', 'true || git push origin main'),
        ('on_feature', 'if true; then git push origin main 2>&1 | tail -2; fi'),
        ('on_feature', 'if true; then\n  git push origin main\nfi'),
        ('on_feature', 'if true; then :; else git push origin main; fi'),
        ('on_feature', 'if git push origin main; then echo done; fi'),
        ('on_feature', 'for x in 1 2; do git push origin main; done'),
        ('on_feature', 'until git push origin main; do sleep 5; done'),
        ('on_feature', '! git push origin main'),
        ('on_feature', 'time git push origin main'),
        ('on_feature', 'command git push origin main'),
        ('on_feature', 'sleep 1 & git push origin main'),
        ('on_feature', 'sleep 1 &git push origin main &'),
        ('on_feature', '(git push origin main)'),
        ('on_feature', '{ git push origin main; }'),
        ('on_feature', 'publish() { git push origin main; }; publish'),
        ('on_feature', 'case x in x) git push origin main;; esac'),
        ('on_feature', 'FOO=bar git push origin main'),
        ('on_feature', 'env FOO=bar git push origin main'),
        ('on_feature', 'x=$(git push origin main)'),
        ('on_feature', 'echo "$(git push origin main 2>&1)"'),
        ('on_feature', 'echo `git push origin main`'),
        ('on_feature', 'cat <(git push origin main)'),
        ('on_feature', 'echo $((1 << 2)); git push origin main'),
        ('on_feature', 'echo it is ${x#a}; git push origin main'),
        ('on_feature', 'git push origin feature && git push origin main'),
        ('on_feature', 'timeout 60 git push origin main'),
        ('on_feature', 'timeout -k 5 60 git push origin main'),
        ('on_feature', 'nohup git push origin main &'),
        ('on_feature', 'sudo -u someone git push origin main'),
        ('on_feature', 'echo main | xargs git push origin'),
        # The destination directory cannot be predicted.
        ('on_feature', 'cd ../on_main && git push'),
        ('on_feature', 'cd ../on_main && git push origin HEAD'),
    ],
    'allow': [
        ('on_feature', 'git add . && git commit -m "x" && git push'),
        ('on_feature', 'cd /tmp && git push origin feature'),
        ('on_feature', 'if true; then git push origin feature; fi'),
        ('on_feature', 'timeout 60 git push origin feature'),
        ('on_feature', 'output=$(git push origin feature 2>&1)'),
    ],
    # Not at the start of a command, so the hook does not vouch for them.
    'silent': [
        ('on_feature', 'sudo -u someone git push origin feature'),
    ],
}

# Writes a script that pushes, without running it.
SCRIPT = "cat > /tmp/a.sh <<'EOF'\n#!/bin/bash\nset -e\n{push}\nEOF\n"

COMMANDS_INSIDE_STRINGS = {
    'confirm': [
        ('on_feature', "bash -c 'git push origin main'"),
        ('on_feature', 'bash -lc "cd /tmp && git push origin main"'),
        ('on_feature', "timeout 60 bash -c 'git push origin main'"),
        ('on_feature', 'eval "git push origin main"'),
        ('on_feature', "ssh rpi 'cd repository && git push origin main'"),
        ('on_feature', "ssh rpi 'cd repository && git push'"),
        ('on_feature', 'ssh rpi git push origin main'),
        ('on_feature', "bash <<'EOF'\ngit push origin main\nEOF"),
        ('on_feature', "ssh rpi bash <<'EOF'\ngit push origin main\nEOF"),
        ('on_feature', 'bash <<< "git push origin main"'),
        ('on_feature', 'cat <<EOF\n$(git push origin main)\nEOF'),
        ('on_feature', "bash -c \"$(cat <<'EOF'\ngit push origin main\nEOF\n)\""),
        ('on_feature', "bash -c 'bash -c \"git push origin main\"'"),
        # The command writes a script and then runs it.
        ('on_feature', SCRIPT.format(push='git push origin main')
                       + 'bash /tmp/a.sh'),
        ('on_feature', SCRIPT.format(push='git push origin main')
                       + 'chmod +x /tmp/a.sh && cd /tmp && ./a.sh'),
        ('on_feature', SCRIPT.format(push='git push origin main')
                       + 'source /tmp/a.sh'),
        ('on_main', SCRIPT.format(push='git push 2>&1 | tail -1')
                    + 'timeout 60 bash /tmp/a.sh; ls'),
        ('on_feature', 'cat <<EOF > "$f"\ngit push origin main\nEOF\nbash $f'),
        ('on_feature', "tee a.sh <<'EOF'\ngit push origin main\nEOF\n./a.sh"),
    ],
    # The other rules cannot see inside the string, so do not vouch for it.
    'silent': [
        ('on_feature', SCRIPT.format(push='git push origin feature')
                       + 'bash /tmp/a.sh'),
        ('on_feature', "bash -c 'git push origin feature'"),
        ('on_feature', "ssh rpi 'cd repository && git push origin feature'"),
    ],
}

SWITCHING_BRANCH_FIRST = {
    'confirm': [
        ('on_feature', 'git checkout main && git merge feature && git push'),
        ('on_feature', 'git switch main && git push origin HEAD'),
        ('on_feature', 'git checkout -q main\ngit push'),
        ('on_feature', 'git checkout - && git push'),
        ('on_feature', 'git checkout "$branch" && git push'),
        ('on_feature', 'git branch -M main && git push'),
        ('on_feature', 'gh pr checkout 12 && git push'),
        ('on_feature', 'gh pr merge 12 -d && git push'),
        # If the switch fails, the push still runs, on main.
        ('on_main', 'git checkout feature; git push'),
        ('on_main', 'git checkout feature | tail -1 && git push'),
        ('on_main', 'git switch -c new; git push -u origin HEAD'),
        ('on_main', '(git checkout feature); git push'),
        ('on_feature', 'git checkout main; git checkout feature; git push'),
        # These restore files rather than switching.
        ('on_main', 'git checkout -- feature && git push'),
        ('on_main', 'git checkout feature file.txt && git push'),
        ('on_main', 'git checkout . && git push'),
        # The new branch may track main.
        ('on_feature', 'git checkout -b new origin/main && git push'),
    ],
    'allow': [
        ('on_main', 'git checkout feature && git push'),
        ('on_main', 'git switch feature &&\n  git push origin HEAD'),
        ('on_main', 'git switch -c new && git push -u origin HEAD'),
        ('on_main', 'git checkout -b new && git commit -m x '
                    '&& git push -u origin HEAD'),
        ('on_main', "git checkout -b new && git commit -m \"$(cat <<'EOF'\n"
                    "It's one\n\ntwo\nEOF\n)\" && git push -u origin HEAD"),
        ('on_feature', 'git checkout other-feature; git push'),
        ('on_feature', 'git checkout -- main && git push'),
        ('on_feature', 'git checkout main && git push origin feature'),
        # The switch happens after the push.
        ('on_feature', 'git push && git checkout main'),
    ],
}

NOT_A_PUSH = {
    'silent': [
        ('on_main', 'git status'),
        ('on_main', 'git stash push -m "work"'),
        ('on_main', 'git log --grep push'),
        ('on_main', 'echo git push origin main'),
        ('on_main', 'echo "run git push origin main"'),
        ('on_main', 'grep -rn "git push" .'),
        ('on_main', "command grep -rnE 'git push|push.*main' ."),
        ('on_main', 'git commit -m "explain why git push origin main asks"'),
        ('on_main', 'git commit -m "explain; git push origin main asks"'),
        ('on_main', "git commit -m 'one\ngit push origin main\nthree'"),
        ('on_main', "cat <<'EOF'\ngit push origin main\nEOF"),
        ('on_main', 'cat <<EOF\ngit push origin main\nEOF'),
        ('on_main', "git commit -F - <<'EOF'\nIt's a fix\n\n"
                    "git push origin main\nEOF"),
        ('on_main', "git commit -m \"$(cat <<'EOF'\nIt's; git push\n"
                    "EOF\n)\""),
        ('on_main', 'cat <<-EOF\n\tgit push origin main\n\tEOF'),
        ('on_main', SCRIPT.format(push='git push origin main')),
        ('on_main', SCRIPT.format(push='git push origin main')
                    + 'chmod +x /tmp/a.sh; bash /tmp/other.sh; ls /tmp/a.sh'),
        ('on_main', '# git push origin main'),
        ('on_main', 'ls # then git push origin main'),
        ('on_main', 'cat ~/.claude/hooks/gate-git-push.sh'),
        ('on_main', "node -e 'git.messages.push(1)'"),
    ],
    'confirm': [
        # The command after the document is still seen.
        ('on_feature', "cat <<'EOF'\nIt's text\nEOF\ngit push origin main"),
    ],
}

HEADLESS_PREFIX = {
    'allow': [
        ('on_feature', 'CLAUDE_HEADLESS=1 git push -u origin feature'),
        ('on_feature', 'CLAUDE_HEADLESS=1 git push origin --delete feature'),
    ],
    'confirm': [
        ('on_feature', 'CLAUDE_HEADLESS=1 git push origin main'),
    ],
}


def setUpModule():
    """
    Create the repositories that the cases run in.
    """
    global folder, environment
    temporary_folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temporary_folder.cleanup)
    folder = Path(temporary_folder.name).resolve()

    # Keep the user's git configuration and hooks out of the tests.
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith(('GIT_', 'CLAUDE_HEADLESS',
                                           'GATE_GIT_PUSH_'))}
    environment.update(GIT_CONFIG_GLOBAL='/dev/null',
                       GIT_CONFIG_NOSYSTEM='1',
                       GIT_CEILING_DIRECTORIES=str(folder))

    def git(repository, *arguments):
        subprocess.run(['git', '-C', str(folder / repository), *arguments],
                       check=True, capture_output=True, env=environment)

    for repository, branch in [('on_main', 'main'),
                               ('on main with spaces', 'main'),
                               ('on_feature', 'feature'),
                               ('on_feature_tracking_main', 'feature'),
                               ('on_detached_head', 'main')]:
        (folder / repository).mkdir()
        git(repository, 'init', '-b', branch)
        git(repository, '-c', 'user.name=test', '-c',
            'user.email=test@example.invalid', 'commit', '--allow-empty',
            '-m', 'first')
        for other_branch in {'main', 'feature', 'other-feature'} - {branch}:
            git(repository, 'branch', other_branch)
    git('on_detached_head', 'checkout', '--detach')
    git('on_feature_tracking_main', 'remote', 'add', 'origin', '/nowhere')
    git('on_feature_tracking_main', 'update-ref',
        'refs/remotes/origin/main', 'HEAD')
    git('on_feature_tracking_main', 'branch', '--set-upstream-to',
        'origin/main')
    (folder / 'not_a_repository').mkdir()


def run_hook(repository, command, **extra_environment):
    """
    Return the hook's (decision, reason), or ('silent', '').
    """
    result = subprocess.run(
        [HOOK], capture_output=True, text=True, timeout=60,
        input=json.dumps({'tool_input': {'command': command},
                          'cwd': str(folder / repository)}),
        env={**environment, **extra_environment})
    if result.returncode != 0 or result.stderr:
        return f'exit status {result.returncode}', result.stderr
    if not result.stdout:
        return 'silent', ''
    output = json.loads(result.stdout)['hookSpecificOutput']
    return output['permissionDecision'], output['permissionDecisionReason']


class TestVerdicts(unittest.TestCase):
    def check(self, table):
        cases = [(verdict, repository, command)
                 for verdict, pairs in table.items()
                 for repository, command in pairs]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = pool.map(
                lambda case: run_hook(*case[1:], CLAUDE_HEADLESS='1'), cases)
            for (verdict, repository, command), (decision, reason) in zip(
                    cases, results):
                with self.subTest(repository=repository, command=command):
                    self.assertEqual(
                        'confirm' if decision == 'deny' else decision,
                        verdict, reason)

    def test_plain_pushes(self):
        self.check(PLAIN_PUSHES)

    def test_pushing_head(self):
        self.check(PUSHING_HEAD)

    def test_redirections(self):
        self.check(REDIRECTIONS)

    def test_quoting(self):
        self.check(QUOTING)

    def test_variables(self):
        self.check(VARIABLES)

    def test_push_options(self):
        self.check(PUSH_OPTIONS)

    def test_forced_pushes(self):
        self.check(FORCED_PUSHES)

    def test_git_options(self):
        self.check(GIT_OPTIONS)

    def test_positions_in_a_command(self):
        self.check(POSITIONS_IN_A_COMMAND)

    def test_commands_inside_strings(self):
        self.check(COMMANDS_INSIDE_STRINGS)

    def test_switching_branch_first(self):
        self.check(SWITCHING_BRANCH_FIRST)

    def test_not_a_push(self):
        self.check(NOT_A_PUSH)

    def test_headless_prefix(self):
        self.check(HEADLESS_PREFIX)

    def test_long_commands(self):
        document = ("cat > notes.txt <<'EOF'\n" + "It's some text.\n" * 10000
                    + 'EOF\n')
        for command in [document + 'git push origin main',
                        'git push origin main\n' + document]:
            with self.subTest(start=command[:20]):
                self.assertEqual(
                    run_hook('on_feature', command, CLAUDE_HEADLESS='1')[0],
                    'deny')


class TestConfirmation(unittest.TestCase):
    """
    What happens when the session is not headless.
    """

    def setUp(self):
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.stand_ins = Path(temporary_folder.name)
        self.write_stand_in('uname', 'echo Darwin')

    def write_stand_in(self, name, body):
        path = self.stand_ins / name
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o755)

    def run_with_dialog(self, dialog_body, command='git push origin main'):
        """
        Run the hook with a stand-in for the dialog, recording its use.
        """
        self.write_stand_in(
            'osascript', f'touch "{self.stand_ins}/shown"\n{dialog_body}')
        decision, _ = run_hook(
            'on_feature', command,
            PATH=f'{self.stand_ins}:{environment["PATH"]}')
        return decision, (self.stand_ins / 'shown').exists()

    def test_answers(self):
        for dialog_body, expected in [('echo allow', 'allow'),
                                      ('echo deny', 'deny'),
                                      ('echo timeout', 'deny'),
                                      ('echo defer', 'ask'),
                                      ('exit 1', 'ask')]:
            with self.subTest(dialog=dialog_body):
                self.assertEqual(self.run_with_dialog(dialog_body),
                                 (expected, True))

    def test_feature_push_shows_no_dialog(self):
        self.assertEqual(
            self.run_with_dialog('echo deny', 'git push origin feature'),
            ('allow', False))

    def test_headless_prefix_shows_no_dialog(self):
        for command in ['CLAUDE_HEADLESS=1 git push origin main',
                        'true && CLAUDE_HEADLESS=1 git push origin main',
                        'CLAUDE_HEADLESS=1 timeout 60 git push origin main',
                        "CLAUDE_HEADLESS=1 bash -c 'git push origin main'"]:
            with self.subTest(command=command):
                self.assertEqual(self.run_with_dialog('echo allow', command),
                                 ('deny', False))


if __name__ == '__main__':
    unittest.main()
