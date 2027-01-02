---
name: make-new-skill
description: Load when the user wants to make or edit a skill, asks about the skills format, or at the end of any work where important decisions or discoveries have been made that would be useful to document for future reference.
---

# Skill: Workflow for creating a new skill

Deployed skills are symlinked into Claude's auto-discovered
`<dir>/.claude/skills/` folders, but the real file almost always lives
elsewhere: in a repo's or organization's `agent-skills/` folder for
project-specific skills, or in
`~/repos/jasper-tms/shell-configs/claude/skills/` for general purpose skills.
(Note the folder naming convention: repos and orgs use `agent-skills/`, while
the shell-configs directory and the global home folder are both named
`skills`.)

The global home folder is the agent-agnostic `~/.agents/skills/`, and
`~/.claude/skills` is a symlink to it. Individual repos and orgs still use
`.claude/skills`.

## When to act

Create a skill in two situations:
1. The user asks you to make a new skill.
2. Decisions or discoveries have been made in the current conversation that 1)
   took a reasonable amount of exploring or discussing to arrive at, 2) are
   durable (long-lasting), and 3) would be useful for future agents to know
   about. Any time these conditions are fulfilled, suggest making a new skill
   and wait for the user to explicitly approve or deny. The user ignoring the
   suggestion likely means deny, but remind them about possible skills you
   suggest creating before wrapping up conversations.

## Plan

Before creating a new skill, you must do two things:
1. Decide on the appropriate location for the skill files to live (do this
   yourself if it's clear, otherwise ask the user where they want it):
   - Repo-related or organization-related information? Use
     `~/repos/<org>/<repo>/agent-skills/` or `~/repos/<org>/agent-skills/`,
     respectively.
   - General purpose, machine-independent information? Use
     `~/repos/jasper-tms/shell-configs/claude/skills/`.
   - Machine-specific information? If the user has a repo for that machine's
     (or that type of machine's) configuration, use its `agent-skills/` folder
     and symlink the skill into `~/.agents/skills/`. Look at where existing
     symlinks in `~/.agents/skills/` point to find such a repo. If there isn't
     one, put the skill in `~/.agents/skills/` directly.
2. Check whether an existing skill already covers the topic by searching
   `~/.agents/skills/` and any `agent-skills` folders in relevant repos and org
   folders. If one or more exist, talk with the user about whether to extend an
   existing skill instead of creating a new one.

Additionally, if the user has explicitly asked you to stick to the Agent Skills
Specification, or has asked about the skills format in general, read [our copy
of the spec file](references/agent-skills-specification.md). Otherwise,
continue without reading that file, but keep it in mind in case a good reason
to know the official spec arises.

## Execute

Load the sharpen-docs skill before writing the new skill: its guidance on
crafting the `description` (short, triggers reliably, does NOT list the skill's
sections) applies to every new skill.

1. By default, just write a SKILL.md file. However, if the skill would benefit
   from example scripts, reference docs, or other supporting assets that should
   NOT be added into context by default every time the skill is used but
   instead would only be useful in some cases, add those as separate files in
   the skill's own directory or a subdirectory, and describe in the new
   SKILL.md file when the agent should choose to load or use each supporting
   file. Information (scripts, docs, other text assets) that SHOULD be added
   into context by default every time the skill is used should go directly into
   SKILL.md.
2. Despite being called a "description", that field exists solely to tell an
   agent when to load the skill, not to describe the skill: think of it as
   being named "trigger conditions" instead. Write it as one line listing the
   situations when the skill should be loaded ("Load when..."). Never waste
   words describing the contents of the skill. Reread it after writing and
   delete every word that doesn't help an agent decide when to load it.
3. Hard-wrap the SKILL.md body after 79 characters (a global pre-commit hook
   enforces this by running `rewrap-markdown`). Strongly prefer bulleted lists
   to tables. Do not use double asterisks to bold for emphasis
   mid-sentence, instead only use to emphasize the starting phrase or sentence
   of a new section, and even then, rarely.
4. Symlink to a Claude-auto-loading folder:
   - After you make a skill in `jasper-tms/shell-configs`, symlink it into
     `~/.agents/skills/` so it becomes visible to _all_ future agents.
   - After you make an org or repo skill, make sure that
     `~/repos/<org>{/<repo>}/.claude/skills -> ../agent-skills` already exists
     and create it if it doesn't, so that the new skill becomes visible to all
     future agents _working in that org or repo_ (which will auto-discover that
     folder).
   - After you make a machine-specific skill in a machine configuration repo,
     symlink it into `~/.agents/skills/`. If you instead made it directly in
     `~/.agents/skills/`, nothing more needs to be done.

## Test and iterate

Test and iterate on both the skill's discovery and its content:
1. **Discovery (does the `description` trigger the skill?)** — Follow the
   `test-skill-descriptions` skill (see below), which runs natural prompts in
   fresh `claude -p` processes. Do not use subagents for this: Claude Code
   copies the user's latest message into them, which gives the skill away. If
   the skill doesn't load when it should, sharpen the `description` (add the
   words a user would actually use, the symptoms, the tool names) without
   getting too verbose, then retest.
2. **Content (does the loaded skill actually work?)** — Give a subagent, using
   the simplest available model (for Claude, that's currently Haiku), a natural
   task and the path of the `SKILL.md` to read first. Verify that its output is
   correct, its thinking was clear and logical, and the skill gave it
   everything it needed to reach the answer/solution quickly without getting
   confused or having to figure things out itself. Check that what it got right
   came from the skill and not from the copied user message.

If there was any suboptimality in the agents' behavior, refine the skill
file(s) to be more helpful and idiot-proof, then test the updated skill with
new agents. Iterate until satisfied.

### Record the discovery tests in `prompts-to-test-description.md`

Once the description is triggering correctly, write the prompts you tested with
into a `prompts-to-test-description.md` file next to `SKILL.md`. This is ground
truth that lets a future agent rewrite the `description` (see the sharpen-docs
skill) and check whether the rewrite still triggers in the right situations and
stays quiet in the wrong ones.

The procedure for the fixture's format, the rules for choosing good prompts,
and how to run and score them lives in a companion skill,
`test-skill-descriptions`. Read its `SKILL.md` directly (not using the Skill
tool) using:

```bash
cat "$(dirname "$(readlink -f ~/.agents/skills/make-new-skill)")/test-skill-descriptions/SKILL.md"
```

## Finalize

If the machine's skill lookup table `~/.agents/skills/_SKILL_LISTING.md`
exists, update it whenever you add, rename, move or remove a skill. Skills go
under the heading for the folder where their files really live. If the file (or
the file it is a symlink to) is tracked by git, commit and push it yourself
right away:

- You have the user's permission to do this, so do not ask or write a commit
  script.
- Commit the whole file, including lines that other agents left uncommitted,
  but no other files. In the repo that holds the real file, run:
  `git commit -m "<message>" -- <file> && git push`

For everything else, write a git commit script that adds and commits the new
skill file(s), including `prompts-to-test-description.md`. (Note that `.claude`
is typically globally gitignored, so the symlinks that help `claude`
auto-detect the skill do not need to be addressed in git operations.)
