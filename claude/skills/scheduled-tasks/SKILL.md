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
  `run_headless_claude.sh`. Call them by full path.
- Any repo can have a `scheduled-tasks/` folder with the tasks of its domain,
  like many have an `agent-skills/` folder. It does not say when or on which
  machine they run.
- A machine picks up such folders by linking them in
  `~/.config/scheduled-tasks/`, and has the two cron entries.

## First decide: queue, or its own cron entry?

Tasks in the queue wait for each other, possibly for hours, and run at most
once a day. Ask: would it matter if this ran hours late, or waited behind
another task? If so, or if it must run more than once a day or at a fixed time,
it does not belong in the queue. Tell the user that it should probably get its
own cron entry (or systemd timer) and why, and set it up that way if they
agree. Existing jobs like that (watchers, pollers, repair scripts, syncs) stay
out of the queue.

A task with its own cron entry can still be part of the daily report: list it
in a `tasks.toml` with `own_cron_entry = true` and have cron call
`run_task.py <task>`. That suits anything that runs up to a few times a day.

## Adding a task

1. Make `scheduled-tasks/<task>/run.sh`, executable, in the repo whose domain
   it belongs to, and a short `README.md` if there is more to say than fits in
   the script. It starts in its own folder, in the user's shell environment
   (PATH, API keys), with these variables:
   - `TASK_REPORT_FILE`: where to write its report (below).
   - `TASK_STATE_DIRECTORY`: a folder that stays between runs, for anything the
     task must remember and for its credentials. Never keep these in the repo.
   - `RUN_HEADLESS_CLAUDE`: the script that launches a Claude agent.

   Plain code:

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail
   used="$(df --output=pcent / | tail -1 | tr -dc 0-9)"
   status=quiet
   [ "$used" -lt 90 ] || status=attention
   printf 'STATUS: %s\nHEADLINE: disk is %s%% full\n' "$status" "$used" \
       > "$TASK_REPORT_FILE"
   ```

   A Claude agent. The script tells it how to write the report, so the prompt
   only describes the work and what deserves `attention`:

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail
   "$RUN_HEADLESS_CLAUDE" --directory "$(git rev-parse --show-toplevel)" <<'PROMPT'
   Check the open issues for ... It needs attention only if ...
   PROMPT
   ```

   Its options (model, effort, retries, extra directories) are listed at the
   top of `run_headless_claude.sh`. The agent runs in auto mode. If a hook
   denies it a push to `main`, push from `run.sh` after it exits.
2. List it in `scheduled-tasks/tasks.toml`. Tasks run in the order listed:

   ```toml
   [[task]]
   name = 'check-disk'         # unique among all repos
   every_days = 1              # 7 for weekly
   # Optional; these are the defaults:
   time_limit_hours = 1        # it is stopped after this
   script = 'check-disk/run.sh'
   own_cron_entry = false      # true keeps it out of the queue
   ```

   A task is due when its last successful run started at least `every_days`
   days ago, so a failed one is tried again the next day, and one missed while
   the machine was off runs as soon as it can.
3. If the folder is new to this machine, link it. The numbers set the order of
   the folders, so put slow tasks in a late one:

   ```bash
   ln -s ~/repos/<org>/<repo>/scheduled-tasks ~/.config/scheduled-tasks/50-<name>
   ```
4. Test it with `run_task.py --test <task>`, which prints the report. `--test`
   keeps the run out of the email and does not count it as the task's run.
   Arguments after the task name go to its script. Then check the order and
   what is due with `run_queue.py --list`.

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

## Setting up a machine

1. Link the wanted folders in `~/.config/scheduled-tasks/`, as above.
2. Have the user create `~/.config/scheduled-tasks/.env.email-configuration`
   from `email-configuration-example.txt`. It holds a password, so do not read
   it.
3. Optional: `~/.config/scheduled-tasks/before-each-task`, an executable that
   runs before every task, for example to repair the network connection.
4. Run `mkdir -p ~/.local/state/scheduled-tasks` and add the cron entries, with
   full paths and the queue well before the email:

   ```
   0 4 * * * <this folder>/run_queue.py >> <home>/.local/state/scheduled-tasks/queue.log 2>&1
   0 9 * * * <this folder>/send_daily_report.py >> <home>/.local/state/scheduled-tasks/daily-report.log 2>&1
   ```

To stop running a repo's tasks here, for example because another machine takes
them over, remove its link.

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
