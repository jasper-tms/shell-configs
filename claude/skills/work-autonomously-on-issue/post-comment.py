#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""
Post a comment on a GitHub issue on behalf of the autonomous issue workflow,
then hand the issue off by swapping its workflow labels.

The header and footer are added here, never by the caller, so every post
from the workflow looks the same and carries the hidden session ID marker
that later resumes rely on. Finally, the orchestrator's claim comment for
this session (if any) is deleted.

Agents save a snapshot of the issue thread when they start working, and
check it before reporting. With `--snapshot`, if the thread changed since
(new, edited, or deleted comments, or an edited title or body), nothing is
posted: the changes are printed and the script exits with code 3. Without a
message file, `--snapshot` only runs that check. Comments carrying this
session's own `claude-session-id` marker (from --session-id, or else
$AUTONOMOUS_ISSUE_SESSION_ID) don't count as changes, since they are the
workflow's own posts and not news from a human.

Every `gh` call is retried a few times (RETRY_DELAYS_SECONDS, or not at
all with --no-retry) to ride out brief GitHub outages. Before every attempt
to post, including the first, the script looks for the same comment
already on the issue (a lost response, or an earlier run that failed after
GitHub stored it), and never posts while that check fails, so a comment is
never posted twice. The one cost: posting exactly the same text twice for
the same session is not possible. If the comment was posted but swapping the labels or deleting the
claim still failed, the script exits with code 4 (after printing the
comment's URL): the comment must not be posted again, and
`--hand-off-only` can retry the rest later. A hand-off retried that way
leaves the `claude` label in place, since a human may have added it in the
meantime to ask for more work. Messages too long for a GitHub comment are
shortened. Any other failure exits with
code 1, with gh's error message on standard error, and means nothing was
posted.

Inside a session launched by the autonomous-issue-agents orchestrator (where
$AUTONOMOUS_ISSUE_SESSION_ID is set) the script refuses to post: there the
agent writes its message into its report folder, and the orchestrator posts
it after pushing what the report asks for.

Usage:
    post-comment.py <issue-url> --save-snapshot <snapshot-file>
    post-comment.py <issue-url> --snapshot <snapshot-file>
    post-comment.py <issue-url> <message-file> --session-id <uuid>
        [--snapshot <snapshot-file>] [--author agent|orchestrator]
        [--final-label <label>|none|keep]
    post-comment.py <issue-url> --hand-off-only --session-id <uuid>
        [--final-label <label>|none|keep]

Add --no-retry to skip the retries, for a caller that retries itself.

`--final-label none` removes every workflow label, for the final comment on
a closed issue. `--final-label keep` leaves the labels as they are, for a
notice that hands nothing off. The device name comes from $AUTONOMOUS_ISSUE_DEVICE_NAME,
which an orchestrator may set, falling back to the lowercased hostname.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

WORKFLOW_LABELS = ['claude', 'claude-working', 'ready-for-review',
                   'claude-failed']
HEADERS = {
    'agent': 'A claude agent running on `{device}` worked on this for you and '
             'says:',
    'orchestrator': 'The claude orchestrator running on `{device}` says:',
}
THREAD_CHANGED_EXIT_CODE = 3
POSTED_BUT_HAND_OFF_FAILED_EXIT_CODE = 4
RETRY_DELAYS_SECONDS = [10, 30, 60]
# A `gh` call taking longer than this counts as failed.
GH_TIMEOUT_SECONDS = 120
# GitHub refuses comments over 65,536 characters; this leaves room for the
# header, footer and shortening note.
MAX_MESSAGE_CHARACTERS = 60000


class GhFailed(Exception):
    """A `gh` command failed; `str(error)` holds the command and its error."""


def gh(*args: str, input: str | None = None, retry: bool = True) -> str:
    """
    Run a `gh` command and return its standard output. Failures are retried
    after each of RETRY_DELAYS_SECONDS (unless `retry` is false), then
    raise GhFailed.
    """
    delays = RETRY_DELAYS_SECONDS if retry else []
    for delay in [*delays, None]:
        try:
            result = subprocess.run(['gh', *args], input=input,
                                    capture_output=True, text=True,
                                    timeout=GH_TIMEOUT_SECONDS)
            if result.returncode == 0:
                return result.stdout
            problem = result.stderr.strip()
        except subprocess.TimeoutExpired:
            problem = f'no answer after {GH_TIMEOUT_SECONDS} seconds'
        error = f'`gh {" ".join(args)}` failed: {problem}'
        if delay is None:
            raise GhFailed(error)
        print(f'{error}\nRetrying in {delay} seconds.', file=sys.stderr)
        time.sleep(delay)


def find_posted_comment(repository: str, number: str, body: str) -> str | None:
    """Return the URL of a comment on the issue whose text is `body`."""
    comment_lines = gh(
        'api', f'repos/{repository}/issues/{number}/comments', '--paginate',
        '--jq', '.[] | {body, html_url} | @json', retry=False).splitlines()
    for comment in map(json.loads, comment_lines):
        if comment['body'].strip() == body.strip():
            return comment['html_url']
    return None


def post_comment(repository: str, number: str, body: str) -> str:
    """
    Post `body` as a comment and return its URL, or the URL of the same
    comment if it is already on the issue. Retried like `gh()`. Never posts
    while it cannot tell whether the comment is already there.
    """
    for delay in [*RETRY_DELAYS_SECONDS, None]:
        try:
            url = find_posted_comment(repository, number, body)
            if url:
                return url
            return gh('issue', 'comment', number, '--repo', repository,
                      '--body-file', '-', input=body, retry=False).strip()
        except GhFailed as error:
            if delay is None:
                raise
            print(f'{error}\nRetrying in {delay} seconds.', file=sys.stderr)
            time.sleep(delay)


def hand_off(repository: str, number: str, final_label: str,
             session_id: str, keep_trigger_label: bool = False) -> None:
    """
    Swap the workflow labels for `final_label` (see the usage notes above),
    and delete the claim comment the orchestrator posted for this session
    when it started (see `claim_issue()` in the orchestrator's poll.py).
    With `keep_trigger_label`, a `claude` label stays.
    """
    if final_label != 'keep':
        label_arguments = []
        for label in WORKFLOW_LABELS:
            if label == 'claude' and keep_trigger_label:
                continue
            if label != final_label:
                label_arguments += ['--remove-label', label]
        if final_label != 'none':
            label_arguments += ['--add-label', final_label]
        gh('issue', 'edit', number, '--repo', repository, *label_arguments)

    claim_marker = f'<!-- claude-claim: {session_id} -->'
    claim_ids = gh('api', f'repos/{repository}/issues/{number}/comments',
                   '--paginate', '--jq',
                   f'.[] | select(.body | contains("{claim_marker}")) '
                   f'| .id').split()
    for claim_id in claim_ids:
        gh('api', '--method', 'DELETE',
           f'repos/{repository}/issues/comments/{claim_id}')


def fetch_thread(repository: str, number: str) -> dict:
    """
    Return the issue's title, body, and comments keyed by comment ID. Claim
    comments are left out, since orchestrators add and remove them.
    """
    issue = json.loads(gh('api', f'repos/{repository}/issues/{number}'))
    comment_lines = gh(
        'api', f'repos/{repository}/issues/{number}/comments', '--paginate',
        '--jq', '.[] | select(.body | contains("<!-- claude-claim: ") | not)'
                ' | {id, user: .user.login, author_association, updated_at,'
                ' body} | @json').splitlines()
    comments = {str(comment['id']): comment
                for comment in map(json.loads, comment_lines)}
    return {'title': issue['title'], 'body': issue['body'] or '',
            'comments': comments}


def describe_changes(old: dict, new: dict,
                     session_id: str | None) -> list[str]:
    """
    Describe how the thread changed from `old` to `new`, ignoring comments
    that carry the `claude-session-id` marker of `session_id`.
    """
    if session_id:
        marker = f'<!-- claude-session-id: {session_id} -->'
        old, new = ({**thread, 'comments': {
            comment_id: comment
            for comment_id, comment in thread['comments'].items()
            if marker not in comment['body']}} for thread in (old, new))
    changes = []
    for field in ['title', 'body']:
        if old[field] != new[field]:
            changes.append(f'The issue {field} was edited. It now reads:\n'
                           f'{new[field]}')
    for comment_id, comment in new['comments'].items():
        previous = old['comments'].get(comment_id)
        if previous is None:
            kind = 'New comment'
        elif previous['updated_at'] != comment['updated_at']:
            kind = 'Edited comment'
        else:
            continue
        changes.append(f'{kind} {comment_id} by {comment["user"]} '
                       f'({comment["author_association"]}):\n'
                       f'{comment["body"]}')
    for comment_id, comment in old['comments'].items():
        if comment_id not in new['comments']:
            changes.append(f'Comment {comment_id} by {comment["user"]} was '
                           'deleted.')
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('issue_url')
    parser.add_argument('message_file', type=Path, nargs='?')
    parser.add_argument('--save-snapshot', type=Path)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--author', choices=HEADERS, default='agent')
    parser.add_argument('--final-label', default='ready-for-review',
                        choices=[*WORKFLOW_LABELS, 'none', 'keep'])
    parser.add_argument('--session-id')
    parser.add_argument('--hand-off-only', action='store_true')
    parser.add_argument('--no-retry', action='store_true')
    arguments = parser.parse_args()

    match = re.fullmatch(r'https://github\.com/([^/]+/[^/]+)/issues/(\d+)/?',
                         arguments.issue_url)
    if not match:
        sys.exit(f'Not a GitHub issue URL: {arguments.issue_url}')
    repository, number = match.groups()
    if arguments.no_retry:
        RETRY_DELAYS_SECONDS.clear()

    if arguments.hand_off_only:
        if os.environ.get('AUTONOMOUS_ISSUE_SESSION_ID'):
            sys.exit('Workflow sessions do not hand off: the orchestrator '
                     'does')
        if arguments.message_file or not arguments.session_id:
            parser.error('--hand-off-only needs --session-id and no message '
                         'file')
        try:
            hand_off(repository, number, arguments.final_label,
                     arguments.session_id, keep_trigger_label=True)
        except GhFailed as error:
            sys.exit(f'Handing off failed: {error}')
        return

    if arguments.save_snapshot:
        arguments.save_snapshot.write_text(
            json.dumps(fetch_thread(repository, number), indent=2) + '\n')
        print(f'Saved a snapshot of the issue thread to '
              f'{arguments.save_snapshot}')
        return

    if arguments.message_file is None and not arguments.snapshot:
        parser.error('a message file is required unless --save-snapshot or '
                     '--snapshot is given')
    if arguments.message_file is not None:
        if os.environ.get('AUTONOMOUS_ISSUE_SESSION_ID'):
            sys.exit('Workflow sessions do not post: write your report into '
                     '$AUTONOMOUS_ISSUE_REPORT_DIR and the orchestrator '
                     'posts it after you exit')
        if not arguments.session_id:
            parser.error('--session-id is required to post')
    if arguments.snapshot:
        changes = describe_changes(
            json.loads(arguments.snapshot.read_text()),
            fetch_thread(repository, number),
            arguments.session_id
            or os.environ.get('AUTONOMOUS_ISSUE_SESSION_ID'))
        if changes:
            print('Nothing was posted: the issue thread changed since the '
                  'snapshot was saved.\n')
            print('\n\n'.join(changes))
            print('\nIf any of this affects the task, save a fresh snapshot '
                  'and address it. Otherwise just save a fresh snapshot.')
            sys.exit(THREAD_CHANGED_EXIT_CODE)
        if arguments.message_file is None:
            print('The issue thread has not changed since the snapshot was '
                  'saved.')
            return

    device = (os.environ.get('AUTONOMOUS_ISSUE_DEVICE_NAME')
              or socket.gethostname().split('.')[0].lower())
    message = arguments.message_file.read_text().strip()
    if len(message) > MAX_MESSAGE_CHARACTERS:
        message = (message[:MAX_MESSAGE_CHARACTERS].rstrip()
                   + '\n\n*(Shortened: too long for a GitHub comment.)*')
    # The blank line before `---` keeps Markdown from turning the header
    # into a heading instead of drawing a horizontal rule.
    body = (f'{HEADERS[arguments.author].format(device=device)}\n\n'
            f'---\n'
            f'{message}\n\n'
            f'<!-- claude-session-id: {arguments.session_id} -->\n'
            f'<!-- Written by Claude as part of the autonomous issue '
            f'workflow, posted without human review -->\n')
    try:
        comment_url = post_comment(repository, number, body)
    except GhFailed as error:
        sys.exit(f'Nothing was posted: {error}')
    print(comment_url)
    try:
        hand_off(repository, number, arguments.final_label,
                 arguments.session_id)
    except GhFailed as error:
        print(f'The comment was posted, but handing off failed: {error}',
              file=sys.stderr)
        sys.exit(POSTED_BUT_HAND_OFF_FAILED_EXIT_CODE)

if __name__ == '__main__':
    main()
