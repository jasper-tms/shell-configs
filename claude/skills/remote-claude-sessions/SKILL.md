---
name: remote-claude-sessions
description: Launch, verify, and drive Claude Code Remote Control sessions running in detached screens on this machine. Use when the user asks to "start a new session", "spawn a new claude", "launch another remote-control instance", to check on a session, or to send input (chat messages, slash commands, or `!` shell commands) to one.
---

## Launching a new session

Run
`~/.claude/skills/remote-claude-sessions/launch-new-claude-remote-control.sh`
via the Bash tool. The script:

- Auto-numbers the session: screen `claude-N`, RC display name
  `<prefix>-N`, where N is the lowest unused number among existing
  `claude-N` screens (suffixed or not). `<prefix>` is machine-dependent,
  chosen by a `hostname -s` case block in the script (`macbook` on this
  MacBook, `rpi` on the Pi); unrecognized machines fall back to the
  lowercased short hostname.
- Uses `$CLAUDE_WORK_DIR` as the session's working directory, falling back to
  `~/.claude/remote-sessions/`. The directory is created if missing, and
  workspace trust is pre-accepted for it in `~/.claude.json`.
- Picks the account from the working directory, like the `claude` shell
  function does (scoreTec paths use the scoreTec Team seat; the status line
  shows which). Override with `--config-dir <path>`.
- Passes `--permission-mode auto` so the new session starts in Auto Mode.
- Defaults the initial prompt to "Wait for further instructions".

Pass an initial prompt and/or a working directory as positional arguments. The
first or last positional that is an existing directory becomes the working
directory and the other is the prompt, so `. "their prompt"` and
`"their prompt" .` both work. `--dir` and `CLAUDE_WORK_DIR` also set the
working directory.

Jasper's own command is `new-remote-claude` (a thin wrapper in
`shell-configs/shell_scripts/`), which defaults the working directory to the
current folder instead, by setting `CLAUDE_WORK_DIR="$PWD"` when it is unset.
Agents should call the launch script directly so the default stays
`remote-sessions`.

```
new-remote-claude                      # current folder
new-remote-claude ~/repos/scoreTec/tasks "their prompt"
~/.claude/skills/remote-claude-sessions/launch-new-claude-remote-control.sh "their prompt"
CLAUDE_WORK_DIR=/path/to/project ~/.claude/skills/remote-claude-sessions/launch-new-claude-remote-control.sh
```

To continue an earlier conversation instead of starting fresh, pass
`--continue` (`-c`: the most recent conversation in the working directory) or
`--resume <session id or search term>` (`-r`). The default "Wait for further
instructions" prompt is then skipped, so the conversation picks up as it was.
Resuming by session id without `--dir` runs in the directory the conversation
started in (read from its transcript), ahead of `CLAUDE_WORK_DIR`. Use `--dir`
to choose the working directory whose latest conversation to continue (the
script has more options; see `--help`):

```
~/.claude/skills/remote-claude-sessions/launch-new-claude-remote-control.sh -d ~/repos/scoreTec --continue
```

To know a session's id up front (e.g. to `--resume` it later), pass
`--session-id <uuid>` (generate one with `uuidgen`). Combining it with
`--continue`/`--resume` also requires `--fork-session`, which branches the
conversation into the new id. To tag the session, use `--suffix`, which goes
after an underscore in both names (`-s worker` gives screen `claude-N_worker`
and RC display name `rpi-N_worker`). Address such a screen by its full name.

## Required: verify the new session before reporting success

After launching, you MUST confirm the new session is at the main UI (not
stalled on a prompt) before telling the user it's ready. The trust dialog
should be pre-accepted, but verify it didn't appear anyway.

1. Capture and clean the screen in one go (the sleeps matter: `hardcopy` writes
   the file asynchronously, and a fresh session needs a few seconds to render
   its splash then the UI):

   ```
   sleep 6; screen -S claude-N -X hardcopy /tmp/check-N.txt; sleep 1; LC_ALL=C tr -cd '[:print:]\n' < /tmp/check-N.txt | sed '/^[[:space:]]*$/d'
   ```

   Always strip with `LC_ALL=C tr` first — never run `sed`/`grep` on the raw
   hardcopy (its box-drawing bytes throw "illegal byte sequence" on macOS).

2. Look for one of these:
   - **"Remote Control active"** in the footer → session is up. Grab the
     `https://claude.ai/code/session_…` URL and report success to the user with
     screen name, RC display name, working directory, and URL.
   - **"Is this a project you created or one you trust?"** → stalled on trust
     dialog. Accept it (see below), then re-verify.
   - **Empty output, or neither string present** → captured too early (not a
     failure); recapture every few seconds until one of the above appears, up
     to ~30s.

## Accepting a trust dialog if it appears

Option 1 ("Yes, I trust this folder") is pre-selected. Send Enter using `\r`
(carriage return — `\n` does NOT work):

    screen -S claude-N -X stuff $'\r'

Then wait ~3 seconds, recapture the screen, and confirm "Remote Control active"
appears before reporting success.

## Sending a chat message (preferred: SendMessage)

Once a session is up at the main UI, the clean way to send it a **chat message**
is the `SendMessage` tool — not `screen -X stuff`. It has none of the `stuff`
hazards: no 750-byte cap, no paste-detection split-call dance, no `\r` handling,
and multi-line messages are fine. Best of all, the session's reply comes **back
to you automatically** as a `<cross-session-message>` — you don't have to
`hardcopy` the screen to read the response.

1. Find the target with the `ListAgents` tool. A live launcher session appears
   as a peer addressed by its **RC display name** (e.g. `rpi-3`), shown as
   `interactive` and either `idle` or `busy`. The RC name matches the screen
   name: `rpi-3` ⇄ screen `claude-3`, `rpi-4_worker` ⇄ screen
   `claude-4_worker`.

2. Send it:

   ```
   SendMessage({to: "rpi-3", message: "your message, any length, multi-line ok"})
   ```

   The bare name resolves as long as one *live* peer has it. `ListAgents` may
   also list stale **offline** rows with the same name (old Remote Control
   sessions) — ignore those; only append a ` [ref]` from the listing if an error
   says the name is ambiguous.

3. The message arrives at the peer as `Message from @<your-session>: …`. A
   launcher session runs in Auto Mode, so it processes and acts on the message
   automatically at its next tool round. Its reply is delivered to you as
   `<cross-session-message from-name="rpi-3" …>`; to reply back, `SendMessage`
   with `to` set to that `from-name` (or copy the `from=` address).

**Limits — when to fall back to `screen -X stuff` below instead:**

- **Slash commands do NOT execute via SendMessage** (tested). A message like
  `/compact` arrives as ordinary prompt text, not typed into the input box, so
  the peer reads it rather than running it. Send slash commands with `stuff`.
- **`!` shell-mode commands** need real terminal input — SendMessage can't do
  them; use `stuff`.
- **Offline or pre-UI sessions** aren't messageable peers (a session stalled on
  the trust dialog isn't up yet). Reach those only via `screen`.

## Sending other input via `screen -X stuff` (slash commands, shell mode, fallback)

Use `screen -X stuff` for slash commands, `!` shell-mode commands, and any
session not reachable as a live peer (see limits above). `\r` is Enter (`\n`
does NOT work); embed text as `$'some text\r'`. Short input — a slash command
like `/compact`, or a one-line chat message — submits fine as a single atomic
`stuff` call with a trailing `\r`.

**A long chat message does NOT submit as one atomic call.** The burst of
characters trips Claude Code's paste detection, and a `\r` glued onto the end
of that same write is absorbed as a literal newline — the text lands in the
input box but never submits. For any long/multi-line message, send the text and
the Enter as **two separate `stuff` calls** with a short pause between, so the
Enter arrives as a distinct keypress:

```
screen -S claude-N -X stuff 'your long message here'
sleep 1
screen -S claude-N -X stuff $'\r'
```

This is the same split-call shape the `!` shell-mode workaround below uses
(which additionally needs the leading `!` sent separately).

**Keep each `stuff` payload under 750 bytes.** Past that screen silently
discards the *whole* string — nothing reaches the input box, and `stuff` still
exits 0, so the symptom above (text lands but never submits) does not apply. The
cap is screen's compile-time `MAXSTR`, so you cannot raise it, and another build
may set it lower.

For a longer message, split it into under-750-byte chunks, capturing the screen
after each to confirm it landed, then send the Enter as its own call:

```
screen -S claude-N -X stuff 'chunk 1 ...'
screen -S claude-N -X stuff 'chunk 2 ...'
screen -S claude-N -X stuff $'\r'
```

Check the input box is empty first: chunks append to whatever is staged there,
and the Enter submits the lot as one message.

`screen -X stuff` expands `$VAR` references (from screen's own environment)
before injecting the bytes: `stuff '$HOME'` sends the value of `HOME` (e.g.
`/home/user`). Escape any literal `$` you want to send with a backslash: `stuff
'\$HOME'` sends the literal characters `$HOME`.

### Sending a literal `!shell-command` (real shell mode, not a chat message)

Claude Code's input box has a `!`-prefix shell mode: typing a bare `!` when the
box is empty switches the box into shell mode (visible as a `! for shell mode`
hint), and a command submitted from that mode runs directly in the visible
terminal, with its raw output printed inline — not routed through the agent's
own Bash tool call.

Sending it as one string (`stuff $'!some-command\r'`) does **not** reliably
trigger this mode; it usually lands as an ordinary chat message that happens to
start with `!`. Send the `!`, the command text, and the Enter as **three
separate `stuff` calls**, pausing between each so the UI can switch modes:

```
screen -S claude-N -X stuff '!'
sleep 1
screen -S claude-N -X stuff 'your command here'
sleep 1
screen -S claude-N -X stuff $'\r'
```

Verify by capturing the screen: a genuine shell-mode run echoes the command as
`! your command here` followed by its raw output.

## Listing the fleet

Two complementary views:

- `ListAgents` (tool) shows which sessions are **live and messageable** right
  now, by RC display name, with `idle`/`busy` state — this is what you need
  before a `SendMessage`. It also lists stale offline rows; ignore those.
- `screen -ls | grep -E '\.claude-[0-9]+'` lists the **local screens**
  (including ones not reachable as peers, e.g. still on the trust dialog).

There might be other screens on the machine which _would_ be shown by a plain
`screen -ls` command, but you may _only_ interact with screens named
`claude-N` or `claude-N_<suffix>` (or `claude-boss`, which drives the fleet
rather than belonging to it). Screens suffixed
`_github-<owner>-<repository>#<issue>` are unattended issue agents started by
the autonomous-issue-agents orchestrator; leave them alone unless the user
asks about them.

## Custom requests

If the user asks you to launch a new remote claude with some settings that the
launch script doesn't easily let you control, you may run your own hand-written
launch command, but be sure to copy the logic (e.g. which variables get set) in
the launch script in every way, except for the ways that the user has
requested.
