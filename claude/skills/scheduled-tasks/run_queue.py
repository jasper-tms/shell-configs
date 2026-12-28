#!/usr/bin/env python3
"""
Run every scheduled task that is due, one after the other.

This machine's crontab calls this once a day. The tasks are the folders
linked in `~/.config/scheduled-tasks/` (see the SKILL.md next to this file). A
task is due when its last successful run was at least `every_days` days ago, so
a failed one is tried again the next time.
"""
import argparse
import datetime
import fcntl
import json
import sys
import traceback

import run_task

QUEUE_PATH = run_task.STATE_DIRECTORY / 'queue.json'
QUEUE_LOCK_PATH = run_task.STATE_DIRECTORY / 'queue.lock'


def log(message: str) -> None:
    print(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {message}', flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--list', action='store_true',
                        help='show every task and whether it is due, and run nothing')
    options = parser.parse_args()

    tasks, problems = run_task.load_tasks()
    for problem in problems:
        log(f'WARNING: {problem}')
    successes = list(filter(run_task.succeeded, run_task.past_runs()))
    today = datetime.date.today()
    if options.list:
        for task in tasks:
            state = ('excluded from the queue' if task.exclude_from_queue else
                     'due' if run_task.is_due(task, successes, today) else 'not due')
            print(f'{task.name}: every {task.every_days} day(s), at most '
                  f'{task.time_limit_hours} hour(s), {state} ({task.script})')
        return

    run_task.STATE_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with open(QUEUE_LOCK_PATH, 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('The queue is already running.')
        planned = [task for task in tasks if not task.exclude_from_queue
                   and run_task.is_due(task, successes, today)]
        run_task.write_json(QUEUE_PATH, {
            'started': datetime.datetime.now().isoformat(timespec='seconds'),
            'planned': [task.name for task in planned]})
        log(f'starting {len(planned)} task(s)')
        for task in planned:
            log(f'running {task.name}')
            try:
                run_directory = run_task.run_task(task)
                run = json.loads((run_directory / 'run.json').read_text())
                log(f"{task.name} ended with exit code {run['exit_code']}")
            except Exception:  # One task must never keep the others from running.
                log(f'could not run {task.name}:\n{traceback.format_exc()}')
        log('done')


if __name__ == '__main__':
    main()
