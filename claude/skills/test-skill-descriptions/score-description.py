#!/usr/bin/env python3
"""
Score how reliably a skill's description makes agents load the skill.

Runs every prompt in a `prompts-to-test-description.md` file in fresh
`claude -p` processes and prints each prompt's score in that file's format.
"""

import argparse
import concurrent.futures
import json
import pathlib
import re
import subprocess
import sys
import threading

# Git status is hidden because it names the files of a skill being written.
# Tools that could act stay visible, for realism, but calls to them fail.
SETTINGS = {
    'includeGitInstructions': False,
    'hooks': {'PreToolUse': [{
        'matcher': '^(?!(Skill|Read|ToolSearch)$).*',
        'hooks': [{
            'type': 'command',
            'command': "echo 'This tool is unavailable right now.' >&2; exit 2",
        }],
    }]},
}


def run_prompt(prompt: str, skill: str, model: str, directory: pathlib.Path,
               timeout: float) -> dict:
    """
    Run one prompt in a fresh process, stopping once the skill is loaded.

    Returns
    -------
    dict
        'loaded' is True or False, or None if the run failed, in which case
        'error' says why. 'model' is the exact model that answered.
    """
    process = subprocess.Popen(
        ['claude', '-p', prompt, '--model', model, '--no-session-persistence',
         '--settings', json.dumps(SETTINGS),
         '--output-format', 'stream-json', '--verbose'],
        cwd=directory, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True)
    timer = threading.Timer(timeout, process.kill)
    timer.start()
    outcome = {'loaded': None, 'model': model,
               'error': 'stopped or timed out before finishing'}
    try:
        for line in process.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get('subtype') == 'init' and skill not in event['skills']:
                outcome['error'] = f'{skill} is not available in {directory}'
                break
            if event.get('type') == 'assistant':
                outcome['model'] = event['message']['model']
                if any(block['type'] == 'tool_use' and block['name'] == 'Skill'
                       and block['input'].get('skill') == skill
                       for block in event['message']['content']):
                    outcome['loaded'] = True
                    break
            if event.get('type') == 'result':
                if event.get('is_error'):
                    outcome['error'] = str(event.get('result'))
                else:
                    outcome['loaded'] = False
                break
    finally:
        timer.cancel()
        process.terminate()
        process.stdout.close()
        process.wait()
    return outcome


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('skill_folder', type=pathlib.Path,
                        help='folder holding SKILL.md and '
                             'prompts-to-test-description.md')
    parser.add_argument('--directory', type=pathlib.Path,
                        default=pathlib.Path.cwd(),
                        help='folder to start the agents in (default: here)')
    parser.add_argument('--models', nargs='+', default=['haiku', 'sonnet'])
    parser.add_argument('--runs', type=int, default=2,
                        help='runs of each prompt on each model (default: 2)')
    parser.add_argument('--timeout', type=float, default=120,
                        help='seconds allowed for each run (default: 120)')
    args = parser.parse_args()

    skill = re.search(r'^name: *(\S+)',
                      (args.skill_folder / 'SKILL.md').read_text(),
                      re.MULTILINE)[1]
    fixture = (args.skill_folder / 'prompts-to-test-description.md').read_text()
    prompts = []
    for section in re.split(r'^## ', fixture, flags=re.MULTILINE)[1:]:
        heading, _, body = section.partition('\n')
        for item in re.split(r'^\d+\. ', body, flags=re.MULTILINE)[1:]:
            match = re.match(r'"(.*)"', item, re.DOTALL)
            if match is None:
                sys.exit(f'Prompt is not in double quotes: {item}')
            prompts.append((heading.strip(), ' '.join(match[1].split())))
    if not prompts:
        sys.exit('Found no prompts to run')

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
        runs = {(prompt, model): [
                    executor.submit(run_prompt, prompt, skill, model,
                                    args.directory, args.timeout)
                    for _ in range(args.runs)]
                for _, prompt in prompts for model in args.models}

    errors = set()
    previous_heading = None
    for heading, prompt in prompts:
        if heading != previous_heading:
            print(f'\n## {heading}')
            number = 0
            previous_heading = heading
        number += 1
        scores = []
        for model in args.models:
            outcomes = [future.result() for future in runs[prompt, model]]
            finished = [o for o in outcomes if o['loaded'] is not None]
            errors.update(o['error'] for o in outcomes if o['loaded'] is None)
            if not finished:
                scores.append(f'every run failed on {model}')
                continue
            name = re.sub(r'^claude-(\w+)-(\d+)-(\d+).*', r'\1 \2.\3',
                          finished[0]['model']).capitalize()
            loaded = sum(o['loaded'] for o in finished)
            scores.append(f'{loaded}/{len(finished)} {name}')
        print(f'{number}. "{prompt}": {" and ".join(scores)}')
    if errors:
        sys.exit('\nSome runs failed and are not counted: '
                 + '; '.join(sorted(errors)))


if __name__ == '__main__':
    main()
