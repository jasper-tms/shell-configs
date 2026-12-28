#!/usr/bin/env python3
"""
Run one scheduled task now and record what happened, for the daily report.

`run_queue.py` runs every task that is due this way. Call this directly to test
a task, to rerun one, or from the crontab entry of a task that has its own.

Task lists are the entries of `~/.config/scheduled-tasks/` whose names start
with a number, such as `10-website`: links to folders that each hold a
`tasks.toml`. The SKILL.md next to this file describes that file, and what a
task gets from and owes to this script.

Each run gets a folder in `~/.local/state/scheduled-tasks/runs/` holding
`run.json` (start, finish, exit code), `output.log` (everything the task
printed) and `report.txt`, which `send_daily_report.py` reads.
"""
import argparse
import dataclasses
import datetime
import fcntl
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import tomllib

SKILL_DIRECTORY = pathlib.Path(__file__).resolve().parent
CONFIG_DIRECTORY = pathlib.Path(
    os.environ.get('SCHEDULED_TASKS_CONFIG_DIRECTORY',
                   '~/.config/scheduled-tasks')).expanduser()
STATE_DIRECTORY = pathlib.Path(
    os.environ.get('SCHEDULED_TASKS_STATE_DIRECTORY',
                   '~/.local/state/scheduled-tasks')).expanduser()
RUNS_DIRECTORY = STATE_DIRECTORY / 'runs'
BEFORE_EACH_TASK = CONFIG_DIRECTORY / 'before-each-task'
SECONDS_TO_EXIT_AFTER_TERMINATE = 30

# Cron's environment is nearly empty. .bashrc sets up PATH and API keys above
# its interactive guard. It may also define an `exit` function for use inside
# screen, which `exec` leaves behind.
SHELL_WRAPPER = ('task=("$@"); . "$HOME/.bashrc"; '
                 'cd "$(dirname "${task[0]}")" && exec "${task[@]}"')


@dataclasses.dataclass
class Task:
    """
    One `[[task]]` entry of a `tasks.toml`.
    """
    name: str
    script: pathlib.Path
    every_days: int
    time_limit_hours: float
    own_cron_entry: bool


def load_tasks() -> tuple:
    """
    Read every linked task list, in the order their tasks should run.

    Returns
    -------
    (list of Task, list of str)
        The tasks, and a description of each problem found. A list or task
        with a problem is left out, and the others still work.
    """
    tasks = {}
    problems = []
    links = sorted(path for path in CONFIG_DIRECTORY.glob('*')
                   if re.match(r'\d+-', path.name))
    if not links:
        problems.append(f'no task lists are linked in {CONFIG_DIRECTORY}')
    for link in links:
        try:
            folder = link.resolve(strict=True)
            entries = tomllib.loads((folder / 'tasks.toml').read_text())['task']
        except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
            problems.append(f'the task list {link} cannot be read: {error!r}')
            continue
        for entry in entries:
            try:
                name = entry.pop('name')
                task = Task(
                    name=name,
                    script=folder / entry.pop('script', f'{name}/run.sh'),
                    every_days=entry.pop('every_days'),
                    time_limit_hours=entry.pop('time_limit_hours', 1),
                    own_cron_entry=entry.pop('own_cron_entry', False))
                if entry:
                    raise ValueError(f'unknown settings {list(entry)}')
                if not re.fullmatch(r'[A-Za-z0-9._-]+', name):
                    raise ValueError(f'{name!r} is not usable as a file name')
                if type(task.every_days) is not int or task.every_days < 1:
                    raise ValueError('every_days must be a whole number, at least 1')
                if not task.time_limit_hours > 0:
                    raise ValueError('time_limit_hours must be above 0')
                if name in tasks:
                    raise ValueError(f'another list also has a task named {name}')
            except (KeyError, TypeError, ValueError) as error:
                problems.append(f'a task in {link}/tasks.toml is invalid: {error!r}')
                continue
            tasks[name] = task
    return list(tasks.values()), problems


def past_runs() -> list:
    """
    Return the `run.json` contents of every recorded run, oldest first, except
    `--test` runs. Each also gets its folder, as `directory`.
    """
    runs = []
    for path in sorted(RUNS_DIRECTORY.glob('*/run.json')):
        try:
            run = json.loads(path.read_text())
            run['started'] = datetime.datetime.fromisoformat(run['started'])
            run['task']
        except (OSError, ValueError, KeyError, TypeError):
            continue  # The daily report says that it cannot be read.
        if not run.get('test'):
            runs.append(run | {'directory': path.parent})
    return runs


def is_due(task: Task, runs: list, today: datetime.date) -> bool:
    """
    Return whether none of `runs` ran `task` within its last `every_days` days.
    """
    dates = [run['started'].date() for run in runs if run['task'] == task.name]
    return not dates or (today - max(dates)).days >= task.every_days


def succeeded(run: dict) -> bool:
    """
    Return whether a run from `past_runs()` exited normally and wrote a report.
    """
    report_path = run['directory'] / 'report.txt'
    return (run.get('exit_code') == 0 and report_path.exists()
            and bool(report_path.read_text(errors='replace').strip()))


def write_json(path: pathlib.Path, data: dict) -> None:
    """
    Write `data` to `path` atomically.
    """
    temporary_path = path.with_suffix('.temporary')
    temporary_path.write_text(json.dumps(data, indent=2) + '\n')
    temporary_path.replace(path)


def run_task(task: Task, arguments: list = (), test: bool = False) -> pathlib.Path:
    """
    Run `task` to its end, or to its time limit, and return the run's folder.
    """
    started = datetime.datetime.now()
    run_directory = RUNS_DIRECTORY / f'{started:%Y-%m-%d_%H%M%S}_{task.name}'
    run_directory.mkdir(parents=True)
    if test:
        (run_directory / 'reported').touch()
    task_state_directory = STATE_DIRECTORY / 'tasks' / task.name
    task_state_directory.mkdir(parents=True, exist_ok=True)

    environment = os.environ | {
        'HOME': str(pathlib.Path.home()),
        'PATH': f'{pathlib.Path.home()}/.local/bin:'
                + os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin'),
        'TASK_REPORT_FILE': str(run_directory / 'report.txt'),
        'TASK_STATE_DIRECTORY': str(task_state_directory),
        'RUN_HEADLESS_CLAUDE': str(SKILL_DIRECTORY / 'run_headless_claude.sh'),
    }
    # `systemctl --user` needs these.
    user_runtime_directory = pathlib.Path(f'/run/user/{os.getuid()}')
    if user_runtime_directory.exists():
        environment |= {
            'XDG_RUNTIME_DIR': str(user_runtime_directory),
            'DBUS_SESSION_BUS_ADDRESS': f'unix:path={user_runtime_directory}/bus'}

    # The lock is held until this process ends or the run is over, so the daily
    # report can tell a task that is still running from one that was killed.
    # The task writes straight to the log, not through a pipe, because a daemon
    # it leaves behind (screen, git's credential cache) would hold a pipe open
    # and this process would never see the end of it.
    with open(run_directory / 'lock', 'w') as lock, \
            open(run_directory / 'output.log', 'a') as log:
        fcntl.flock(lock, fcntl.LOCK_EX)
        run = {'task': task.name, 'started': started.isoformat(timespec='seconds'),
               'test': test}
        write_json(run_directory / 'run.json', run)
        if BEFORE_EACH_TASK.exists():
            try:
                subprocess.run([BEFORE_EACH_TASK], stdin=subprocess.DEVNULL,
                               stdout=log, stderr=log, env=environment, timeout=60)
            except (OSError, subprocess.TimeoutExpired) as error:
                print(f'{BEFORE_EACH_TASK} failed: {error}', file=log, flush=True)

        # In its own session, so that everything it started can be stopped.
        process = subprocess.Popen(
            ['bash', '-c', SHELL_WRAPPER, 'run_task', str(task.script), *arguments],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            env=environment, start_new_session=True)
        try:
            process.wait(timeout=task.time_limit_hours * 3600)
        except BaseException as error:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=SECONDS_TO_EXIT_AFTER_TERMINATE)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            if not isinstance(error, subprocess.TimeoutExpired):
                raise
            run['stopped_after_hours'] = task.time_limit_hours

        run['finished'] = datetime.datetime.now().isoformat(timespec='seconds')
        run['exit_code'] = process.returncode
        write_json(run_directory / 'run.json', run)
    return run_directory


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--test', action='store_true',
                        help='keep this run out of the daily report, and do not '
                             'count it as having run the task')
    parser.add_argument('task', help='name of a task in one of the linked lists')
    parser.add_argument('arguments', nargs=argparse.REMAINDER,
                        help="passed on to the task's script")
    options = parser.parse_args()

    tasks, problems = load_tasks()
    for problem in problems:
        print(f'WARNING: {problem}', file=sys.stderr)
    matches = [task for task in tasks if task.name == options.task]
    if not matches:
        sys.exit(f'There is no task named {options.task}. The tasks are: '
                 + ', '.join(task.name for task in tasks))
    run_directory = run_task(matches[0], options.arguments, options.test)
    exit_code = json.loads((run_directory / 'run.json').read_text())['exit_code']
    print(f'Output: {run_directory}/output.log\nExit code: {exit_code}')
    report_path = run_directory / 'report.txt'
    print(report_path.read_text(errors='replace') if report_path.exists()
          else 'The task wrote no report.')
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
