#!/usr/bin/env python3
"""
Tests for claude/statusline-command.sh.

Run with:
    python3 claude/tests/test_statusline_command.py

Every test runs in each of /bin/bash, the first bash on PATH and zsh, skipping
any that this machine lacks. The tests use made-up home directories and never
touch the real ~/.claude.

Set STATUSLINE_COMMAND to the path of another copy of the script to test that
one instead. The installed script is a symlink to the one in this repository,
so any edit to it takes effect in every running session immediately. Make larger
changes in a copy, and move them over once the tests pass.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = os.environ.get(
    'STATUSLINE_COMMAND',
    str(Path(__file__).resolve().parent.parent / 'statusline-command.sh'))
HOST = subprocess.run(['hostname', '-s'], capture_output=True, text=True,
                      check=True).stdout.strip()


class StatuslineTests:
    """
    The tests themselves. A subclass below runs them for each shell.
    """
    shell = None

    def setUp(self):
        """
        Make a stand-in for this repository, and a home directory linked to it.
        """
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.repo = Path(work.name) / 'repo' / 'claude'
        self.home = Path(work.name) / 'home'
        self.config = self.home / '.claude'
        self.project = self.home / 'project'
        for folder in [self.repo / 'hooks',
                       self.repo / 'skills' / 'linked',
                       self.repo / 'skills' / 'not-linked',
                       self.config / 'hooks',
                       self.config / 'skills',
                       self.project]:
            folder.mkdir(parents=True)
        shutil.copy(SCRIPT, self.repo / 'statusline-command.sh')
        (self.repo / 'settings.json').write_text('{}')
        (self.repo / 'hooks' / 'gate.sh').touch()
        for name in ['statusline-command.sh', 'settings.json',
                     'hooks/gate.sh', 'skills/linked']:
            (self.config / name).symlink_to(self.repo / name)
        self.write_account('claude_max', 'Somebody')

    def write_account(self, organization_type, organization_name,
                      folder=None, indent=2):
        # The history entry has the same key inside a string, as a real one can
        contents = {
            'projects': {'x': {'history': '"organizationType": "claude_team"'}},
            'oauthAccount': {'organizationName': organization_name,
                             'organizationType': organization_type}}
        path = (folder or self.home) / '.claude.json'
        path.write_text(json.dumps(contents, indent=indent))

    def replace_with_file(self, path):
        """
        Put a regular file with the same contents where a symlink was.
        """
        contents = path.read_bytes()
        path.unlink()
        path.write_bytes(contents)

    def check(self, expected, directory='/x', raw_input=None, config=None):
        """
        Run the script and compare its output, without colors, to `expected`.

        `expected` leaves out the time and host, which are checked separately:
        '<Max> ~/project' stands for '<Max> [12:34:56]host:~/project'.
        """
        if raw_input is None:
            raw_input = json.dumps({
                'session_id': 'x',
                'cwd': str(directory),
                'workspace': {'current_dir': str(directory),
                              'project_dir': str(directory)},
            }, ensure_ascii=False, separators=(',', ':'))
        environment = {'HOME': str(self.home), 'PATH': os.environ['PATH']}
        if config is not None:
            environment['CLAUDE_CONFIG_DIR'] = str(config)
        result = subprocess.run(
            [self.shell, str(self.config / 'statusline-command.sh')],
            input=raw_input.encode(), capture_output=True, env=environment,
            timeout=20)
        self.assertEqual(result.stderr.decode(), '')
        output = re.sub(r'\033\[[0-9;]*m', '', result.stdout.decode())
        time_and_host = r'\[\d\d:\d\d:\d\d\]' + re.escape(HOST) + ':'
        self.assertRegex(output, time_and_host)
        self.assertEqual(re.sub(time_and_host, '', output, count=1), expected)

    # Working directory

    def test_directory(self):
        for directory, shown in [(self.project, '~/project'),
                                 (self.home, '~'),
                                 ('/no/such/folder', '/no/such/folder'),
                                 (f'{self.home}-other', f'{self.home}-other'),
                                 (self.home / 'a b é', '~/a b é'),
                                 (self.home / 'a"b\\c', '~/a"b\\c'),
                                 (self.home / '100%s *', '~/100%s *')]:
            with self.subTest(directory=directory):
                self.check(f'<Max> {shown}', directory)

    def test_input_with_only_cwd(self):
        self.check('<Max> /only', raw_input='{"cwd":"/only"}')

    def test_indented_input(self):
        self.check('<Max> /x', raw_input=json.dumps(
            {'workspace': {'current_dir': '/x'}}, indent=2) + '\n')

    # Account label

    def test_organization_accounts(self):
        for organization_type in ['claude_team', 'claude_enterprise']:
            for name in ['scoreTec', 'A "quoted" \\ name']:
                for indent in [2, None]:
                    with self.subTest(type=organization_type, name=name,
                                      indent=indent):
                        self.write_account(organization_type, name,
                                           indent=indent)
                        self.check(f'<{name}> /x')

    def test_same_key_in_another_section(self):
        (self.home / '.claude.json').write_text(json.dumps({
            'other': {'organizationType': 'claude_max'},
            'oauthAccount': {'organizationType': 'claude_team',
                             'organizationName': 'Real'}}, indent=2))
        self.check('<Real> /x')

    def test_logged_out(self):
        (self.home / '.claude.json').write_text('{}')
        self.check('<Max> /x')

    def test_no_account_file(self):
        (self.home / '.claude.json').unlink()
        self.check('<Max> /x')

    # Symlink warnings

    def test_replaced_by_regular_file(self):
        for name in ['hooks/gate.sh', 'settings.json']:
            self.replace_with_file(self.config / name)
        self.check('<Max> /x ⚠ broken symlinks: settings.json hooks/gate.sh')

    def test_missing(self):
        for name in ['hooks/gate.sh', 'settings.json']:
            (self.config / name).unlink()
        self.check('<Max> /x ⚠ broken symlinks: settings.json hooks/gate.sh')

    def test_linked_to_another_copy(self):
        old_settings = self.home / 'old-settings.json'
        old_settings.write_text('{}')
        (self.config / 'settings.json').unlink()
        (self.config / 'settings.json').symlink_to(old_settings)
        self.check('<Max> /x ⚠ broken symlinks: settings.json')

    def test_status_line_script_replaced(self):
        self.replace_with_file(self.config / 'statusline-command.sh')
        self.check('<Max> /x ⚠ broken symlinks: statusline-command.sh')

    def test_repo_without_hooks(self):
        shutil.rmtree(self.repo / 'hooks')
        self.check('<Max> /x')

    def test_skills(self):
        (self.config / 'skills' / 'dead').symlink_to('/no/such/skill')
        (self.config / 'skills' / 'not-linked').mkdir()
        (self.config / 'skills' / 'from-elsewhere').mkdir()
        self.check('<Max> /x ⚠ broken symlinks: skills/dead skills/not-linked')

    def test_project_skills(self):
        skills = self.project / '.claude' / 'skills'
        (skills / 'real-folder').mkdir(parents=True)
        (skills / 'dead').symlink_to('/no/such/skill')
        (skills / 'linked').symlink_to(self.repo / 'skills' / 'linked')
        self.check('<Max> ~/project ⚠ broken symlinks: ./.claude/skills/dead',
                   self.project)

    def test_dead_skill_is_listed_once_in_home(self):
        (self.config / 'skills' / 'dead').symlink_to('/no/such/skill')
        self.check('<Max> ~ ⚠ broken symlinks: skills/dead', self.home)

    def test_separate_config_directory(self):
        """
        As with the claudew alias, whose directory links back to ~/.claude and
        has no status line script or hooks of its own.
        """
        config = self.home / '.claude-work'
        config.mkdir()
        for name in ['settings.json', 'skills']:
            (config / name).symlink_to(Path('..') / '.claude' / name)
        self.write_account('claude_team', 'scoreTec', folder=config)
        self.check('<scoreTec> /x', config=config)

        self.replace_with_file(self.config / 'settings.json')
        self.check('<scoreTec> /x ⚠ broken symlinks: settings.json',
                   config=config)


@unittest.skipUnless(os.path.exists('/bin/bash'), 'there is no /bin/bash')
class TestSystemBash(StatuslineTests, unittest.TestCase):
    shell = '/bin/bash'


@unittest.skipIf(
    os.path.realpath(shutil.which('bash') or '/bin/bash')
    == os.path.realpath('/bin/bash'),
    'the bash on PATH is /bin/bash')
class TestBashOnPath(StatuslineTests, unittest.TestCase):
    shell = shutil.which('bash')


@unittest.skipUnless(shutil.which('zsh'), 'zsh is not installed')
class TestZsh(StatuslineTests, unittest.TestCase):
    shell = shutil.which('zsh')


if __name__ == '__main__':
    unittest.main()
