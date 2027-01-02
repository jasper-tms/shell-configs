---
name: test-skill-descriptions
description: How to test whether a skill's `description` line makes agents load the skill in the right situations and not others - trigger/discovery testing only, NOT whether the skill's body instructions produce correct results. Uses a prompts-to-test-description.md fixture scored in fresh `claude -p` processes. Load when writing or sharpening a skill's description line.
---

# Skill: Testing that a skill description triggers correctly

A skill's `description:` line is the sole gate to whether an agent loads the
skill, and it is loaded into _every_ agent's context. It has to trigger in the
situations where the skill is useful and stay quiet everywhere else. This skill
is how you check that empirically instead of guessing: a checked-in set of
prompts and a way to score any description against them.

## The fixture: `prompts-to-test-description.md`

Next to a skill's `SKILL.md`, keep a `prompts-to-test-description.md` file. It
holds nothing but two lists - no preamble or explanation, since only
make-new-skill and sharpen-docs read it and they carry the instructions. List
three prompts under each heading, each annotated with its score:

```markdown
## Should trigger
1. "<prompt>": X/2 Haiku 5.5 and Y/2 Sonnet 5.5

## Should not trigger
1. "<prompt>": X/2 Haiku 5.5 and Y/2 Sonnet 5.5
```

Three rules make the fixture worth trusting:

- **Every prompt must have actually been run with the script below, and be
  recorded with its real scores.** Prompts that merely look plausible turn the
  file into fiction that future agents will trust as ground truth.
- **File each prompt under the heading for what should happen, even if the
  description fails it.** Keep prompts that should trigger but don't (or the
  reverse), and add "(known weak spot: <what goes wrong>)" after the scores, so
  that a future rewrite of the description can target them.
- **The "should not trigger" prompts must be genuine near-misses** - adjacent
  enough that a sloppy description would wrongly catch them. For a skill about
  reading images in Python, "write me a haiku" proves nothing, while "read this
  CSV of pixel intensities into a numpy array" is a real test. Prompts drawn
  from neighboring skills' territory are good candidates.

A passing "should not trigger" prompt is weaker evidence than a passing "should
trigger" one, since an agent can decline to load a skill for reasons unrelated
to the description. Treat the negatives mainly as a regression guard against a
later description getting broadened too far.

## Running the prompts and scoring them

Write each prompt as a pure natural task, worded as a user actually would and
never naming the skill. Put the prompts in the fixture, then run:

```bash
skills="$(dirname "$(readlink -f ~/.agents/skills/make-new-skill)")"
"$skills/test-skill-descriptions/score-description.py" <skill folder> \
    --directory <folder where the skill is available>
```

It runs every prompt in fresh `claude -p` processes, twice each on Haiku and
Sonnet, and prints the scores in the fixture's format. Copy them into the
fixture. Use `--runs 4` when a prompt's score is mixed.

- Do not score descriptions with subagents. Claude Code copies the user's
  latest message into them, which often names the skill or quotes its contents.
- The agents can only load skills and read files. Every other tool is visible
  to them but fails, so prompts can safely ask for real actions.
- `--directory` must be the repo or folder itself for a skill that isn't in
  `~/.agents/skills/`. The script reports an error if the skill isn't available
  there.

## Fixing a description that fails its should-trigger prompts

Change what the description says, not how forcefully it says it. Imperative
intensifiers ("MUST load", "IMPORTANT") have no measurable effect on whether
agents load a skill, so do not add them. Two content changes that do move the
scores:

- **Cover every verb the triggering situations use.** "Load before reading or
  modifying the source" misses agents who are *explaining* the source; adding
  "explaining" catches them.
- **Name the wrong default behavior the skill exists to replace.** An agent
  asked "how does X work internally" answers by inspecting the source unless
  the description says something like "Answer 'how does the engine do X' from
  here, not from code inspection alone."

## When you use this

- **Writing a new description** (make-new-skill): once the description triggers
  correctly, write the prompts you tested with into the fixture so a future
  agent can revalidate.
- **Sharpening an existing description** (sharpen-docs): put the new
  description in place, rerun every prompt in the fixture, confirm every
  "should trigger" still loads the skill and every "should not trigger" stays
  quiet, and update the recorded scores. If the fixture does not exist, either
  build and validate it first or tell the user you shortened the description
  without being able to verify it still triggers correctly.
