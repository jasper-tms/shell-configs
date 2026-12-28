#!/usr/bin/env python3
"""
Email one report covering every scheduled task since the last one.

It covers each run recorded by `run_task.py` that has not been emailed yet, and
each task that should have run by now but did not start. It is sent every day,
even when all is quiet, so a day without it means it is broken. It is configured
in `~/.config/scheduled-tasks/.env.email-configuration`, described in
`templates/email-configuration.txt`.

A task's report file looks like this:

    STATUS: attention
    HEADLINE: 2 repositories could not be pulled

    The report itself, in plain text.

The status is 'quiet' (only the headline is emailed), 'report' (worth reading)
or 'attention' (the user must do something). 'ok' means the same as 'report'. A
run is BROKEN if it exited with an error, was killed, never started, or wrote
no report.

`~/.config/scheduled-tasks/expected-reports.toml` can make a report that is
known and accepted quiet; SKILL.md describes it.
"""
import argparse
import dataclasses
import datetime
import email.message
import email.utils
import fcntl
import json
import os
import pathlib
import shlex
import shutil
import smtplib
import socket
import ssl
import sys
import time
import tomllib

import run_queue
import run_task

EMAIL_CONFIGURATION_PATH = run_task.CONFIG_DIRECTORY / '.env.email-configuration'
EXPECTED_REPORTS_PATH = run_task.CONFIG_DIRECTORY / 'expected-reports.toml'
LAST_REPORT_PATH = run_task.STATE_DIRECTORY / 'last_daily_report.json'
# From most to least urgent, which is also their order in the email.
LEVELS = ['BROKEN', 'ATTENTION', 'REPORT', 'QUIET']
LEVEL_OF_STATUS = {'quiet': 'QUIET', 'report': 'REPORT', 'ok': 'REPORT',
                   'attention': 'ATTENTION'}
KEEP_RUNS_FOR = datetime.timedelta(days=90)
SEND_ATTEMPTS = 12
SECONDS_BETWEEN_SEND_ATTEMPTS = 300
OUTPUT_TAIL_LINES = 30


@dataclasses.dataclass
class Entry:
    """
    One task run (or missing run) as it appears in the email.
    """
    level: str
    task: str
    headline: str
    body: str = ''


def parse_report(text: str) -> tuple:
    """
    Split a report file into its level, headline and body.
    """
    lines = text.strip().splitlines()
    level = None
    headline = ''
    if lines and lines[0].upper().startswith('STATUS:'):
        level = LEVEL_OF_STATUS.get(lines.pop(0).split(':', 1)[1].strip().lower())
    if lines and lines[0].upper().startswith('HEADLINE:'):
        headline = lines.pop(0).split(':', 1)[1].strip()
    body = '\n'.join(lines).strip()
    if level is None:
        return ('ATTENTION', headline or 'its report has no valid STATUS line',
                text.strip())
    return level, headline or (body.splitlines() or ['(no headline)'])[0], body


def entry_for_run(run_directory: pathlib.Path) -> tuple:
    """
    Describe one run.

    Returns
    -------
    (Entry, bool)
        The bool says whether the run is over. A run that is still going is
        mentioned now and reported in full once it is over.
    """
    run = json.loads((run_directory / 'run.json').read_text())
    started = datetime.datetime.fromisoformat(run['started'])
    report_path = run_directory / 'report.txt'
    report = report_path.read_text(errors='replace') if report_path.exists() else ''

    if 'exit_code' not in run:
        with open(run_directory / 'lock') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return (Entry('ATTENTION', run['task'],
                              f'still running since {started:%a %H:%M}; its '
                              f'report will be in the next email',
                              f'Follow it with: tail -f {run_directory}/output.log'),
                        False)
        # It may have finished between reading run.json and taking the lock.
        run = json.loads((run_directory / 'run.json').read_text())

    if 'exit_code' not in run:
        problem = f'was killed before finishing (started {started:%a %H:%M})'
    elif 'stopped_after_hours' in run:
        problem = (f"was stopped at its time limit of {run['stopped_after_hours']} "
                   f'hour(s) (started {started:%a %H:%M})')
    elif run['exit_code'] != 0:
        problem = f"failed with exit code {run['exit_code']}"
    elif not report.strip():
        problem = 'finished but wrote no report'
    else:
        level, headline, body = parse_report(report)
        return Entry(level, run['task'], headline, body), True

    parts = []
    if report.strip():
        parts.append(f'Its report:\n\n{report.strip()}')
    output = (run_directory / 'output.log').read_text(errors='replace') \
        if (run_directory / 'output.log').exists() else ''
    tail = '\n'.join(output.splitlines()[-OUTPUT_TAIL_LINES:])
    parts.append(f'The end of {run_directory}/output.log:\n\n'
                 + (tail or '(it printed nothing)'))
    return Entry('BROKEN', run['task'], problem, '\n\n'.join(parts)), True


def quiet_expected(entries: list) -> list:
    """
    Make the reports that `EXPECTED_REPORTS_PATH` expects quiet.

    An expected report contains every one of its `texts`, word for word. A
    BROKEN run is never made quiet.

    Returns
    -------
    list of Entry
        One BROKEN entry if the file cannot be used, otherwise empty.
    """
    if not EXPECTED_REPORTS_PATH.exists():
        return []
    try:
        expected_reports = [
            (expected['task'], expected['reason'], expected['texts'])
            for expected in tomllib.loads(EXPECTED_REPORTS_PATH.read_text())['expected']]
        for _, _, texts in expected_reports:
            if not (isinstance(texts, list) and texts
                    and all(isinstance(text, str) and text.strip() for text in texts)):
                raise ValueError('`texts` must be a list of non-empty strings')
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [Entry('BROKEN', 'daily-report',
                      f'{EXPECTED_REPORTS_PATH} cannot be used, so it silenced '
                      'nothing', repr(error))]
    for entry in entries:
        for task, reason, texts in expected_reports:
            if (entry.task == task and entry.level in ('ATTENTION', 'REPORT')
                    and all(text.strip() in f'{entry.headline}\n{entry.body}'
                            for text in texts)):
                entry.level = 'QUIET'
                entry.headline += f' (expected: {reason})'
                break
    return []


def missing_run_entries(now: datetime.datetime) -> list:
    """
    Describe the tasks that are due but have not started, and the task lists
    that cannot be read.
    """
    tasks, problems = run_task.load_tasks()
    entries = [Entry('BROKEN', 'task lists', problem) for problem in problems]
    runs = run_task.past_runs()

    # Tasks still waiting in a running queue are not missing.
    waiting = []
    if run_queue.QUEUE_LOCK_PATH.exists():
        with open(run_queue.QUEUE_LOCK_PATH) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                queue = json.loads(run_queue.QUEUE_PATH.read_text())
                queue_started = datetime.datetime.fromisoformat(queue['started'])
                started = {run['task'] for run in runs
                           if run['started'] >= queue_started}
                waiting = [name for name in queue['planned'] if name not in started]
    if waiting:
        entries.append(Entry(
            'ATTENTION', 'queue', f'still running, with {len(waiting)} task(s) '
            'waiting; their reports will be in the next email', '\n'.join(waiting)))

    for task in tasks:
        if task.name in waiting or not run_task.is_due(task, runs, now.date()):
            continue
        last = max((run['started'] for run in runs if run['task'] == task.name),
                   default=None)
        since = f'last started {last:%a %d %b %H:%M}' if last else 'never started'
        cause = (f'it has its own crontab entry, which must run it at least every '
                 f'{task.every_days} day(s)' if task.own_cron_entry else
                 f'the crontab must call run_queue.py at least once a day; '
                 f'its log is {run_task.STATE_DIRECTORY}/queue.log')
        entries.append(Entry(
            'BROKEN', task.name,
            f'DID NOT RUN (due every {task.every_days} day(s), {since})',
            f'Was the machine off? Otherwise check `systemctl status cron` and '
            f'`crontab -l`: {cause}.'))
    return entries


def compose(entries: list, start: datetime.datetime,
            end: datetime.datetime) -> tuple:
    """
    Return the email's subject and body.
    """
    entries = sorted(entries, key=lambda entry: LEVELS.index(entry.level))
    by_level = {level: [entry for entry in entries if entry.level == level]
                for level in LEVELS}
    summary = []
    if by_level['BROKEN']:
        tasks = ', '.join(dict.fromkeys(entry.task for entry in by_level['BROKEN']))
        summary.append(f"{len(by_level['BROKEN'])} BROKEN ({tasks})")
    if by_level['ATTENTION']:
        count = len(by_level['ATTENTION'])
        summary.append(f"{count} {'needs' if count == 1 else 'need'} attention")
    if not summary:
        summary.append('all fine')
    subject = f"{socket.gethostname()} daily report {end:%a %d %b}: {', '.join(summary)}"

    blocks = ['\n'.join(
        f"{'!!! ' if entry.level == 'BROKEN' else ''}{entry.level}: "
        f'{entry.task}: {entry.headline}' for entry in entries)
        or 'No tasks ran.']
    for entry in entries:
        if entry.level != 'QUIET' and entry.body:
            blocks.append(f"{'=' * 30}\n{entry.level}: {entry.task}\n"
                          f"{entry.headline}\n{'=' * 30}\n\n{entry.body}")
    blocks.append(f'--\nCovers {start:%a %d %b %H:%M} to {end:%a %d %b %H:%M}. '
                  f'Full output of every run: {run_task.RUNS_DIRECTORY}\n'
                  f'Sent by {socket.gethostname()}:{pathlib.Path(__file__).resolve()}')
    return subject, '\n\n'.join(blocks) + '\n'


def send_email(subject: str, body: str) -> None:
    """
    Send a plain-text email, using the configuration in `os.environ`.
    """
    message = email.message.EmailMessage()
    message['From'] = os.environ['SENDER_EMAIL']
    message['To'] = os.environ['RECIPIENT_EMAIL']
    message['Date'] = email.utils.formatdate(localtime=True)
    message['Subject'] = subject
    message.set_content(body)
    with smtplib.SMTP_SSL(os.environ.get('SMTP_HOST', 'smtp.gmail.com'),
                          int(os.environ.get('SMTP_PORT', '465')), timeout=60,
                          context=ssl.create_default_context()) as smtp:
        # Google displays app passwords with spaces that are not part of them.
        smtp.login(os.environ['SENDER_EMAIL'],
                   os.environ['SENDER_APP_PASSWORD'].replace(' ', ''))
        smtp.send_message(message)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--preview', action='store_true',
                        help='print the email instead of sending it, and leave '
                             'its reports for the real one')
    options = parser.parse_args()
    if not options.preview:
        if not EMAIL_CONFIGURATION_PATH.exists():
            sys.exit(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} no email sent: '
                     f'{EMAIL_CONFIGURATION_PATH} does not exist')
        settings = shlex.split(EMAIL_CONFIGURATION_PATH.read_text(), comments=True)
        os.environ.update(setting.split('=', 1) for setting in settings)

    end = datetime.datetime.now().replace(second=0, microsecond=0)
    entries = []
    finished = []
    run_directories = sorted(path.parent for path in
                             run_task.RUNS_DIRECTORY.glob('*/run.json'))
    for run_directory in run_directories:
        if (run_directory / 'reported').exists():
            continue
        try:
            entry, is_over = entry_for_run(run_directory)
        except (OSError, ValueError, KeyError) as error:
            entry, is_over = Entry('BROKEN', run_directory.name,
                                   f'its record cannot be read: {error}'), True
        entries.append(entry)
        if is_over:
            finished.append(run_directory)

    if LAST_REPORT_PATH.exists():
        start = datetime.datetime.fromisoformat(
            json.loads(LAST_REPORT_PATH.read_text())['covered_until'])
    elif run_directories:
        # The first report ever: nothing before the first run was expected.
        start = datetime.datetime.strptime(run_directories[0].name[:15],
                                           '%Y-%m-%d_%H%M')
    else:
        start = end
    try:
        entries += missing_run_entries(end)
    except (OSError, ValueError, KeyError) as error:
        entries.append(Entry('BROKEN', 'daily-report', 'could not check for missed '
                             'runs', repr(error)))

    entries += quiet_expected(entries)
    subject, body = compose(entries, start, end)
    if options.preview:
        print(f'Subject: {subject}\n\n{body}')
        return

    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            send_email(subject, body)
            break
        except (OSError, smtplib.SMTPException) as error:
            print(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} attempt {attempt} '
                  f'of {SEND_ATTEMPTS} failed: {error}', flush=True)
            if attempt == SEND_ATTEMPTS:
                sys.exit('gave up; these reports will be in the next email')
            time.sleep(SECONDS_BETWEEN_SEND_ATTEMPTS)
    print(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} sent "{subject}"')

    run_task.write_json(LAST_REPORT_PATH, {'covered_until': end.isoformat()})
    for run_directory in finished:
        (run_directory / 'reported').touch()
    # Each task's last success is what tells the queue when it is due again.
    last_successes = {run['task']: run['directory'] for run in run_task.past_runs()
                      if run_task.succeeded(run)}
    for run_directory in run_directories:
        started = datetime.datetime.strptime(run_directory.name[:10], '%Y-%m-%d')
        if run_directory in last_successes.values():
            continue
        if (run_directory / 'reported').exists() and end - started > KEEP_RUNS_FOR:
            shutil.rmtree(run_directory)


if __name__ == '__main__':
    main()
