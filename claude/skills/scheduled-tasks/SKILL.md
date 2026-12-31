---
name: scheduled-tasks
description: Load before adding, changing, running, rescheduling or debugging anything that should run by itself on a schedule (cron, nightly, hourly, weekly), whether a Claude agent or plain code, and for anything about the daily report email - a task marked BROKEN or DID NOT RUN, an email that never arrived, or a task that should notify the user.
---

# Skill: Scheduled tasks and the daily report email

Once a day, one cron entry starts a queue that runs every task that is due, one
after the other. Another sends one email covering all of them. There are three
separate parts:

- The code that runs a queue, whatever the tasks and the machine, is next to
  this SKILL.md: `run_queue.py`, `run_task.py`, `send_daily_report.py` and
  `run_headless_claude.sh`. Call them by full path. `templates/` has a file to
  copy for everything that you or the user must write.
- A task is a folder with a script and a `task.toml`, which holds the task's
  own defaults, such as how often it runs. It lives in the repo whose domain it
  belongs to, usually in its `scheduled-tasks/` folder. That folder has nothing
  about the tasks outside their own folders.
- A machine runs the tasks that are linked, one by one, in
  `~/.config/scheduled-tasks/`, like skills in `~/.agents/skills/`. There,
  every folder is a task, and every file is the machine's own configuration.
  Its `config.toml` can set the order of the tasks and override their defaults.
  Its crontab has the two cron entries.

## First decide: queue, or its own cron entry?

Tasks in the queue wait for each other, possibly for hours, and run at most
once a day. Ask: would it matter if this ran hours late, or waited behind
another task? If so, or if it must run more than once a day or at a fixed time,
it does not belong in the queue. Tell the user that it should probably get its
own cron entry (or systemd timer) and why, and set it up that way if they
agree. Existing jobs like that (watchers, pollers, repair scripts, syncs) stay
out of the queue.

A task with its own cron entry can still be part of the daily report: link it
like any other, set `exclude_from_queue = true` for it in the machine's
`config.toml`, and have cron call `run_task.py <task>`. The queue then leaves
it alone, but the email has its report and says if it did not run. That suits
anything that runs up to a few times a day.

## Adding a task

1. Make `scheduled-tasks/<task>/run.sh`, executable, in the repo whose domain
   it belongs to, and a short `README.md` if there is more to say than fits in
   the script. It starts in its own folder, in the user's shell environment
   (PATH, API keys), with these variables:
   - `TASK_REPORT_FILE`: where to write its report (below).
   - `TASK_STATE_DIRECTORY`: a folder that stays between runs, for anything the
     task must remember.
   - `RUN_HEADLESS_CLAUDE`: the script that launches a Claude agent.
   - The keys and settings that it asks for in its `task.toml` (below).

   Start from a copy of a template in `templates/`:
   - `run-code.sh`: plain code.
   - `run-claude-agent.sh`: a Claude agent. `RUN_HEADLESS_CLAUDE` tells it how
     to write the report, so the prompt only describes the work and what
     deserves `attention`.

   The options for an agent (model, effort, retries, extra directories) are
   listed at the top of `run_headless_claude.sh`. The agent runs in auto mode.
   If a hook denies it a push to `main`, push from `run.sh` after it exits.
2. Put a copy of `templates/task.toml` next to the script and set how often the
   task runs by default.

   A task is due when its last successful run started at least `every_days`
   days ago, so a failed one is tried again the next day, and one missed while
   the machine was off runs as soon as it can.
3. If it needs keys, or settings that differ between machines, declare them
   (next section).
4. Link it on each machine that should run it. The name of the link is the name
   of the task:

   ```bash
   ln -s ~/repos/<org>/<repo>/scheduled-tasks/<task> ~/.config/scheduled-tasks/
   ```

   If it matters when it runs, or this machine should run it more or less often
   than its default, change `config.toml` (below).
5. Test it with `run_task.py --test <task>`, which prints the report. `--test`
   keeps the run out of the email and does not count it as the task's run.
   Arguments after the task name go to its script. Then check the order and
   what is due with `run_queue.py --list`.

## Keys and settings that a task needs

A task never has keys, or details of the machine it runs on, in its repo.
Instead, its `task.toml` names each environment variable that must be set, with
instructions that let a user or agent get the value from scratch: the exact web
page, what to click and which permissions to give.

```toml
[environment]
SLACK_USER_TOKEN = '''
https://api.slack.com/apps > your app > OAuth & Permissions > User OAuth Token.
Needs the user scopes chat:write and im:history.
'''
```

Each machine sets the values in `~/.config/scheduled-tasks/.env.<task>`, one
file per task, readable only by the user (`chmod 600`):

```bash
export SLACK_USER_TOKEN='xoxp-...'
```

- Only that task gets the variables in its file. They override those from the
  shell environment.
- If a declared variable is not set, the task does not start, and the daily
  email shows its instructions.
- The user fills in the file. Do not read it.
- A key that is a file, such as a Google service account's, stays a file, also
  in `~/.config/scheduled-tasks/`. Its variable holds the path.
- A Claude agent that the task launches inherits its variables. Remove those
  that the agent does not need from its environment.

## The report

```
STATUS: attention
HEADLINE: 2 repositories could not be pulled

The report itself, in plain text without hard-wrapped lines.
```

- `quiet`: nothing worth reading. Only the headline is emailed.
- `report`: worth reading, nothing for the user to do.
- `attention`: the user must do or decide something. Use it sparingly, or they
  will learn to ignore it.

Write a report on every run, including uneventful ones. A run is BROKEN in the
email if it exited with an error, was stopped or killed, or wrote no report. So
let a failing task fail: do not catch errors just to exit 0. A task that
remembers something (like "last entry seen") must update it only after writing
the report.

## This machine's settings: config.toml

`~/.config/scheduled-tasks/config.toml` is optional, and so is everything in
it. `templates/config.toml` shows the format:

- `order`: the tasks in the order in which they run, one per line. `'*'` stands
  for all tasks that are not listed, in alphabetical order. Without it, they
  come last. Put slow tasks after it, so that a new task does not wait for
  them.
- `[tasks.<task>]`: overrides `every_days` or `time_limit_hours`, or sets
  `exclude_from_queue`.
- `[[expected_reports]]`: known failures (below).

A mistake in it, or the name of a task that is not linked, is reported in the
email as `BROKEN: configuration`, and the rest still works.

## Silencing a known failure

When a task keeps reporting something the user has accepted for now, do not
weaken the task. Add an `[[expected_reports]]` entry to `config.toml`.

While the headline and body contain all the `texts` word for word, that report
is `quiet`: the email has only its headline, with the reason. Anything else is
reported as usual, so include text that changes when something new goes wrong,
such as the number of failures. Remove the entry once the failure is over.

## Setting up a machine

1. Link the wanted tasks in `~/.config/scheduled-tasks/`, as above, and add a
   `config.toml` if needed.
2. Have the user create `~/.config/scheduled-tasks/.env.email-configuration`
   from `templates/email-configuration.txt`. It holds a password, so do not
   read it. The same goes for the `.env.<task>` file of each task whose
   `task.toml` has an `[environment]`.
3. Optional: `~/.config/scheduled-tasks/before-each-task`, an executable that
   runs before every task, for example to repair the network connection
   (`templates/before-each-task`).
4. Run `mkdir -p ~/.local/state/scheduled-tasks` and add the cron entries in
   `templates/crontab.txt`, with full paths and the queue well before the
   email.

To stop running a task here, for example because another machine takes it over,
remove its link, its name in `config.toml` and its `.env.<task>` file.

## Looking into a run

- Each run has a folder in `~/.local/state/scheduled-tasks/runs/`, named by
  start time and task, with `output.log`, `report.txt` and `run.json`. They are
  kept for 90 days. `queue.log`, two levels up, says what the queue did.
- `send_daily_report.py --preview` prints the email as it would be sent now,
  without sending it. Before the day's queue has run, it lists the tasks that
  are due as DID NOT RUN.
- To rerun a task for real, run `run_task.py <task>`. Its report goes into the
  next email.
- What is still running or waiting when the email is sent is mentioned in it,
  and reported in the next one.
- DID NOT RUN means that a task was due but nothing started it: the machine was
  off, the cron entry is missing or runs too rarely, or the queue died.

## When no email arrives

The email is sent even when nothing happened, so no email means that the
machine or the emailer is broken. Read
`~/.local/state/scheduled-tasks/daily-report.log`. A failed send is retried for
an hour, and unsent reports go into the next email. If the log says it was
sent, check that `SENDER_EMAIL` is not the mailbox where the recipient address
ends up, forwarding included: Gmail silently drops such messages.
