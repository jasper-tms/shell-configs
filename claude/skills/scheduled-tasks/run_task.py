#!/usr/bin/env python3
"""
Run one scheduled task now and record what happened, for the daily report.

`run_queue.py` runs every task that is due this way. Call this directly to test
a task, to rerun one, or from the crontab entry of a task that has its own.

Every folder in `~/.config/scheduled-tasks/`, normally a link into a repo, is a
task, named after the folder. Its `task.toml` holds its defaults, which this
machine's `config.toml` can override. The SKILL.md next to this file describes
both, and what a task gets from and owes to this script.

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
CONFIG_PATH = CONFIG_DIRECTORY / 'config.toml'
BEFORE_EACH_TASK = CONFIG_DIRECTORY / 'before-each-task'
SECONDS_TO_EXIT_AFTER_TERMINATE = 30

# Cron's environment is nearly empty. .bashrc sets up PATH and API keys above
# its interactive guard. It may also define an `exit` function for use inside
# screen, which `exec` leaves behind and `builtin` avoids.
# Arguments: the task's environment file, a file to list missing variables in,
# the names of the variables that the task needs, its script, its arguments.
SHELL_WRAPPER = '''
task_environment_file="$1" task_missing_file="$2" task_variables="$3"
shift 3
task=("$@")
. "$HOME/.bashrc"
if [ -e "$task_environment_file" ]; then
    set -a
    . "$task_environment_file"
    set +a
fi
for task_variable in $task_variables; do
    if [ -z "${!task_variable}" ]; then
        echo "$task_variable is not set"
        echo "$task_variable" >> "$task_missing_file"
    fi
done
[ ! -e "$task_missing_file" ] || builtin exit 1
cd "$(dirname "${task[0]}")" && exec "${task[@]}"
'''


@dataclasses.dataclass
class Task:
    """
    One linked task, with this machine's overrides applied.
    """
    name: str
    script: pathlib.Path
    every_days: int
    time_limit_hours: float
    exclude_from_queue: bool
    # The variables it needs, each with instructions for getting its value
    environment: dict

    @property
    def environment_file(self) -> pathlib.Path:
        """
        This machine's values for `environment`.
        """
        return CONFIG_DIRECTORY / f'.env.{self.name}'


def load_config() -> tuple:
    """
    Read this machine's `config.toml`, which is optional.

    Returns
    -------
    (dict, list of str)
        The valid settings, with every key present, and a description of each
        problem found. A setting with a problem is left out.
    """
    config = {'order': [], 'tasks': {}, 'expected_reports': []}
    if not CONFIG_PATH.exists() and not CONFIG_PATH.is_symlink():
        return config, []
    try:
        settings = tomllib.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError) as error:
        return config, [f'{CONFIG_PATH} cannot be read, so none of it is used: '
                        f'{error!r}']
    problems = []
    for key, value in settings.items():
        if key not in config:
            problems.append(f'{CONFIG_PATH}: unknown setting {key!r}')
        elif type(value) is not type(config[key]):
            problems.append(f'{CONFIG_PATH}: {key!r} has the wrong type')
        else:
            config[key] = value

    if not all(isinstance(name, str) for name in config['order']):
        problems.append(f"{CONFIG_PATH}: 'order' must be a list of task names")
        config['order'] = []
    repeated = {name for name in config['order'] if config['order'].count(name) > 1}
    if repeated:
        problems.append(f"{CONFIG_PATH}: 'order' repeats {', '.join(sorted(repeated))}")

    valid_reports = []
    for expected in config['expected_reports']:
        texts = expected.get('texts') if isinstance(expected, dict) else None
        if (texts and isinstance(texts, list)
                and set(expected) == {'task', 'reason', 'texts'}
                and all(isinstance(text, str) and text.strip()
                        for text in [expected['task'], expected['reason'], *texts])):
            valid_reports.append(expected)
        else:
            problems.append(f"{CONFIG_PATH}: an entry of 'expected_reports' needs a "
                            f'`task`, a `reason` and a list of `texts`: {expected}')
    config['expected_reports'] = valid_reports
    return config, problems


def load_tasks() -> tuple:
    """
    Read every linked task, in the order they should run.

    Returns
    -------
    (list of Task, list of str)
        The tasks, and a description of each problem found, including those in
        `config.toml`. A task with a problem is left out, and the others still
        work.
    """
    config, problems = load_config()
    tasks = {}
    # A broken link may have been a task, so it is reported.
    folders = sorted(path for path in CONFIG_DIRECTORY.glob('[!.]*')
                     if path.is_dir() or not path.exists())
    if not folders:
        problems.append(f'no tasks are linked in {CONFIG_DIRECTORY}')
    for link in folders:
        name = link.name
        try:
            folder = link.resolve(strict=True)
            settings = tomllib.loads((folder / 'task.toml').read_text())
            unknown = set(settings) - {'every_days', 'time_limit_hours', 'script',
                                       'environment'}
            if unknown:
                raise ValueError(f'unknown settings in task.toml: {sorted(unknown)}')
            overrides = config['tasks'].get(name, {})
            unknown = set(overrides) - {'every_days', 'time_limit_hours',
                                        'exclude_from_queue'}
            if unknown:
                raise ValueError(f'unknown settings in config.toml: {sorted(unknown)}')
            settings |= overrides
            task = Task(name=name,
                        script=folder / settings.get('script', 'run.sh'),
                        every_days=settings['every_days'],
                        time_limit_hours=settings.get('time_limit_hours', 1),
                        exclude_from_queue=settings.get('exclude_from_queue', False),
                        environment=settings.get('environment', {}))
            if not re.fullmatch(r'[A-Za-z0-9._-]+', name):
                raise ValueError('its name may only have letters, digits, ".", "_" '
                                 'and "-"')
            if type(task.every_days) is not int or task.every_days < 1:
                raise ValueError('every_days must be a whole number, at least 1')
            if type(task.time_limit_hours) not in (int, float) \
                    or not task.time_limit_hours > 0:
                raise ValueError('time_limit_hours must be a number above 0')
            if type(task.exclude_from_queue) is not bool:
                raise ValueError('exclude_from_queue must be true or false')
            if type(task.environment) is not dict or not all(
                    re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', variable)
                    and isinstance(instructions, str) and instructions.strip()
                    for variable, instructions in task.environment.items()):
                raise ValueError('environment must give instructions for getting the '
                                 'value of each variable')
            if not task.script.is_file():
                raise ValueError(f'{task.script} does not exist')
        except (OSError, KeyError, TypeError, ValueError) as error:
            problems.append(f'the task {link} cannot be used: {error!r}')
            continue
        tasks[name] = task

    linked = {link.name for link in folders}
    for setting, names in {
            'order': [name for name in config['order'] if name != '*'],
            'tasks': config['tasks'],
            'expected_reports': [expected['task'] for expected
                                 in config['expected_reports']]}.items():
        for name in dict.fromkeys(names):
            if name not in linked:
                problems.append(f'{CONFIG_PATH}: {setting!r} names {name}, which is '
                                f'not linked in {CONFIG_DIRECTORY}')

    order = config['order'] if '*' in config['order'] else [*config['order'], '*']
    unlisted = [name for name in tasks if name not in order]
    names = [name for entry in order
             for name in (unlisted if entry == '*' else [entry])]
    return [tasks[name] for name in dict.fromkeys(names) if name in tasks], problems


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
    report_path = run_directory / 'report.txt'
    missing_variables_path = run_directory / 'missing_variables.txt'
    task_state_directory = STATE_DIRECTORY / 'tasks' / task.name
    task_state_directory.mkdir(parents=True, exist_ok=True)

    environment = os.environ | {
        'HOME': str(pathlib.Path.home()),
        'PATH': f'{pathlib.Path.home()}/.local/bin:'
                + os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin'),
        'TASK_REPORT_FILE': str(report_path),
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
            ['bash', '-c', SHELL_WRAPPER, 'run_task', str(task.environment_file),
             str(missing_variables_path), ' '.join(task.environment),
             str(task.script), *arguments],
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

        if missing_variables_path.exists():
            missing = missing_variables_path.read_text().split()
            report_path.write_text('\n\n'.join([
                'STATUS: attention\n'
                f"HEADLINE: it did not start, because {', '.join(missing)} "
                f"{'is' if len(missing) == 1 else 'are'} not set",
                f'Set this in {task.environment_file}, one line per variable, like '
                "export NAME='value'. How to get the values:",
                *(f'{variable}:\n{task.environment[variable].strip()}'
                  for variable in missing)]) + '\n')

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
    parser.add_argument('task', help='name of a linked task')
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
