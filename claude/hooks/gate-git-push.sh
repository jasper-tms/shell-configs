#!/usr/bin/env bash
# PreToolUse hook (Bash matcher): decide how `git push` commands are handled.
#
#   - push to a feature branch  ->  allow  (agent pushes on its own, no prompt),
#                                          even inside a compound command
#   - push to main/master/prod  ->  confirm with the user; deny when headless
#   - forced push               ->  confirm with the user; deny when headless
#   - push target unresolvable  ->  confirm with the user; deny when headless
#     (see below for how "confirm with the user" works)
#   - not a git push at all      ->  stay silent, let the normal flow proceed
#
# "Headless" means a launcher exported CLAUDE_HEADLESS=1 (e.g. the tidy-repos
# cron run.sh), or the push command itself is prefixed with CLAUDE_HEADLESS=1
# (an agent that knows nobody may be watching): there is no user to answer an
# "ask", so a would-be ask becomes a hard deny rather than a tool call that
# hangs on an unanswerable prompt.
#
# "Confirm with the user" is a desktop dialog the hook shows itself (macOS,
# Linux with zenity or kdialog, Windows), not Claude Code's own "ask" prompt:
# that prompt waits forever in a local terminal and hangs an unattended agent.
# The dialog is denied after GATE_GIT_PUSH_DIALOG_SECONDS (default 120) without
# an answer. When no dialog can be shown (for example over SSH), the hook falls
# back to Claude Code's own prompt: unattended launchers all set
# CLAUDE_HEADLESS=1 and are denied before reaching this point, so a session
# without it is assumed to have a person who can answer.
#
# A push that names no branch (bare `git push`, `git push <remote>`, or
# `git push <remote> HEAD`) goes wherever the current branch does, so the hook
# asks git itself, in the repo the command runs against (the `cwd` the harness
# passes, or a `git -C <path>`). It follows a `git checkout` or `git switch`
# earlier in the same command. When the answer cannot be known -- detached HEAD,
# an earlier `cd`, not a repo -- the target counts as unresolvable.
#
# Compound feature pushes are allowed because a hook "allow" cannot loosen past
# the settings deny rules or the auto-mode classifier -- both still fire per
# subcommand -- so a dangerous command riding along (rm, mv, git reset --hard,
# ...) is still caught. Verified empirically. Those rules cannot look inside a
# string, so a feature push in `bash -c '...'` or `ssh host '...'` gets silence
# rather than an allow.
#
# This guards against accidents, not evasion. In particular it cannot see a push
# made by a script file or a git alias that the command runs. It does understand
# a script that the same command writes with a here-document, but is usually not
# called for one: the `"if": "Bash(*git*push*)"` filter in settings.json seems to
# ignore here-document text. We accept that gap, because without the filter the
# hook would slow down every Bash command (by about 12 ms).
#
# Claude Code pipes the pending tool call to this script as JSON on stdin, and
# reads a JSON verdict from stdout. Tests: tests/test_gate_git_push.py
set -euo pipefail

input="$(cat)"

# Without jq we cannot read the command; stay silent rather than break pushing.
command -v jq >/dev/null 2>&1 || exit 0

command_string="$(printf '%s' "$input" | jq -r '.tool_input.command // empty' 2>/dev/null || true)"

# Fast path: if the word "push" never appears, this cannot be a git push.
case "$command_string" in *push*) ;; *) exit 0 ;; esac

# The directory the command runs in, for resolving an implicit push target.
CWD="$(printf '%s' "$input" | jq -r '.cwd // empty' 2>/dev/null || true)"
[ -n "$CWD" ] || CWD="$PWD"

# The branch names agents may not push to. Add to this list to protect more.
PROTECTED_BRANCHES="main master prod"

# Emit a decision and exit. $1 = allow|deny|ask, $2 = human-readable reason.
emit() {
    jq -n --arg d "$1" --arg r "$2" \
        '{hookSpecificOutput: {hookEventName: "PreToolUse",
                               permissionDecision: $d,
                               permissionDecisionReason: $r}}'
    exit 0
}

# The parser: reads a shell command and prints one line for each branch that a
# `git push` in it would push to. It splits the command into words the way a
# shell does, so quotes, redirections, comments, here-documents, `$(...)` and
# control flow are understood rather than pattern-matched.
#
# Each line has these fields, separated by the \037 character:
#   1. trusted: 1 when the push is an ordinary command that the hook may vouch
#      for, 0 when it is inside a string or the arguments of another program
#   2. forced: 1 or 0
#   3. destination: protected | feature | unresolved, or, when it depends on the
#      current branch: head (`git push origin HEAD`) | implicit (`git push`)
#   4. headless: 1 when prefixed with CLAUDE_HEADLESS=1
#   5. directory known: 0 when the push runs somewhere we cannot predict
#   6. the path given to `git -C`, if any
#   7. earlier branch switch: empty | new | existing | unknown
#   8. the branch switched to
#   9. switch certain: 0 when the push would still run if the switch failed
#  10. tracking: 1 when the new branch may have an upstream we do not know
#
# It must run on the awk of macOS and on mawk (Raspberry Pi OS), so it uses no
# extensions. State is in global arrays indexed by `depth`, the nesting level of
# command substitutions. Extra function parameters are local variables.
read -r -d '' PARSER <<'END_OF_PARSER' || true
BEGIN {
    protected_count = split(protected_branches, protected_names, " ")
    # Stand-ins, inside a word, for text only known when the command runs. The
    # second kind is unquoted, so it may even turn into several words.
    EXPANSION = "\001"
    SPLITTING = "\002"
}

{ command_text = command_text (NR > 1 ? "\n" : "") $0 }

END {
    queue_script(command_text, 1, 0, 0)
    for (script = 1; script <= script_count; script++) {
        size = split(script_text[script], characters, "")
        position = 1
        depth = heredoc_count = unbalanced = switch_certain = 0
        written_count = 0
        start_line()
        if (script_remote[script]) directory_unknown = 1
        parse_commands("", script_trusted[script], script_headless[script])
        # Misread or invalid: do not let a push through on that account.
        if (unbalanced && script_text[script] ~ /git[^\n;|&]*[ \t]push/)
            report("unresolved", 0, 0, script_headless[script], "", 0)
    }
}

# Parse this text too, once the current script is finished.
function queue_script(text, trusted, headless, remote) {
    script_text[++script_count] = text
    script_trusted[script_count] = trusted
    script_headless[script_count] = headless
    script_remote[script_count] = remote
}

function start_line() { line_shell = line_headless = line_remote = 0 }

# ---- Splitting into words and commands ----

# Parse commands from `position` up to the terminator: ")" or "`" for a command
# substitution, "" for the end of the text.
function parse_commands(terminator, trusted, headless,    character, next_character, parentheses) {
    depth++
    depth_trusted[depth] = trusted
    depth_headless[depth] = headless
    word_count[depth] = 0
    role[depth] = here_string[depth] = output_file[depth] = ""
    start_word()
    parentheses = 0
    while (position <= size) {
        character = characters[position]
        next_character = position < size ? characters[position + 1] : ""
        if (character == "\\") {
            if (next_character != "\n") { add(next_character); quoted[depth] = 1 }
            position += 2
        } else if (character == "'") {
            position++
            read_single_quoted(0)
        } else if (character == "$" && next_character == "'") {
            position += 2
            read_single_quoted(1)
        } else if (character == "\"") {
            position++
            read_double_quoted()
        } else if (character == "$" && next_character == "\"") {
            position++
        } else if (character == "$") {
            read_expansion(SPLITTING)
        } else if (character == "`") {
            position++
            if (terminator == "`") { finish_command(""); depth--; return }
            parse_commands("`", trusted, headless)
            add(SPLITTING)
        } else if (character == "#" && !has_word[depth]) {
            while (position <= size && characters[position] != "\n") position++
        } else if (character == " " || character == "\t") {
            finish_word()
            position++
        } else if (character == "\n") {
            finish_command(character)
            position++
            read_heredocs()
            start_line()
        } else if (character == "<" || character == ">") {
            read_redirection(character, next_character)
        } else if (character == "&" && next_character == ">") {
            finish_word()
            position++
            read_redirection(">", characters[position + 1])
        } else if (character == "&" && next_character == "&") {
            finish_command("&&")
            position += 2
        } else if (character == "&" || character == ";" || character == "|") {
            finish_command(character)
            position++
        } else if (character == "(" && next_character == "(" && !has_word[depth] && !word_count[depth]) {
            skip_arithmetic()
        } else if (character == "(") {
            finish_command(character)
            parentheses++
            position++
        } else if (character == ")") {
            finish_command(character)
            position++
            if (terminator == ")" && parentheses == 0) { depth--; return }
            if (parentheses > 0) parentheses--
        } else if (character == "*" || character == "?" || character == "[" || (character == "{" && next_character !~ /^[ \t\n]?$/)) {
            add(SPLITTING)
            position++
        } else {
            add(character)
            position++
        }
    }
    finish_command("")
    if (terminator != "") unbalanced = 1
    depth--
}

function start_word() { word[depth] = ""; has_word[depth] = quoted[depth] = 0 }

function add(text) { word[depth] = word[depth] text; has_word[depth] = 1 }

function finish_word(    text, kind) {
    if (!has_word[depth]) return
    text = word[depth]
    kind = role[depth]
    role[depth] = ""
    if (kind == "heredoc") {
        heredoc_delimiter[++heredoc_count] = text
        heredoc_literal[heredoc_count] = quoted[depth]
        heredoc_indented[heredoc_count] = indented
        heredoc_file[heredoc_count] = ""
    } else if (kind == "here string") {
        here_string[depth] = text
    } else if (kind == "output file") {
        output_file[depth] = text
    } else if (kind == "") {
        words[depth, ++word_count[depth]] = text
    }
    start_word()
}

function finish_command(separator) {
    finish_word()
    role[depth] = ""
    if (word_count[depth] > 0) {
        analyze_command()
        # Only `&&` stops a later push when the branch switch fails.
        if (separator != "&&" && depth <= switch_depth) switch_certain = 0
    }
    word_count[depth] = 0
    here_string[depth] = output_file[depth] = ""
}

# $'...' has escapes, whose value we do not work out; '...' has none.
function read_single_quoted(has_escapes) {
    add("")
    quoted[depth] = 1
    while (position <= size && characters[position] != "'") {
        if (has_escapes && characters[position] == "\\") { add(EXPANSION); position++ }
        else add(characters[position])
        position++
    }
    if (position > size) unbalanced = 1
    position++
}

function read_double_quoted(    character, next_character) {
    add("")
    quoted[depth] = 1
    while (position <= size) {
        character = characters[position]
        if (character == "\"") { position++; return }
        if (character == "\\") {
            next_character = position < size ? characters[position + 1] : ""
            if (next_character != "\n") add(next_character ~ /^[$`"\\]$/ ? next_character : character next_character)
            position += 2
        } else if (character == "$") {
            read_expansion(EXPANSION)
        } else if (character == "`") {
            position++
            parse_commands("`", depth_trusted[depth], depth_headless[depth])
            add(EXPANSION)
        } else {
            add(character)
            position++
        }
    }
    unbalanced = 1
}

# $name, ${...}, $(...) or $((...)), starting at the dollar sign.
function read_expansion(marker,    character, braces, start) {
    start = position
    character = position < size ? characters[position + 1] : ""
    if (character == "(" && position + 2 <= size && characters[position + 2] == "(") {
        position++
        skip_arithmetic()
    } else if (character == "(") {
        position += 2
        parse_commands(")", depth_trusted[depth], depth_headless[depth])
        # Asking git for the current branch is the same as saying HEAD.
        if (substr(script_text[script], start, position - start) ~ /^\$\( *git (branch --show-current|rev-parse --abbrev-ref HEAD|symbolic-ref --short HEAD) *\)$/)
            marker = "HEAD"
    } else if (character == "{") {
        position += 2
        for (braces = 1; position <= size && braces > 0; position++) {
            character = characters[position]
            if (character == "\\") position++
            else if (character == "{") braces++
            else if (character == "}") braces--
        }
        if (braces > 0) unbalanced = 1
        # "${array[@]}" is several words even when quoted.
        if (characters[position - 2] == "]" && characters[position - 3] == "@") marker = SPLITTING
    } else if (character ~ /^[A-Za-z_]$/) {
        position += 2
        while (position <= size && characters[position] ~ /^[A-Za-z0-9_]$/) position++
    } else if (character ~ /^[0-9@*#?$!-]$/) {
        position += 2
        if (character == "@") marker = SPLITTING
    } else {
        position++
        marker = "$"
    }
    add(marker)
}

function skip_arithmetic(    parentheses) {
    parentheses = 0
    do {
        if (characters[position] == "(") parentheses++
        if (characters[position] == ")") parentheses--
        position++
    } while (position <= size && parentheses > 0)
    if (parentheses > 0) unbalanced = 1
}

function read_redirection(character, next_character) {
    # The 2 of `2>` is not an argument.
    if (has_word[depth] && !quoted[depth] && word[depth] ~ /^[0-9]+$/) start_word()
    else finish_word()
    if (next_character == "(") {
        position += 2
        parse_commands(")", depth_trusted[depth], depth_headless[depth])
        add(SPLITTING)
    } else if (character == "<" && next_character == "<") {
        position += 2
        role[depth] = "heredoc"
        indented = 0
        if (position <= size && characters[position] == "<") { role[depth] = "here string"; position++ }
        else if (position <= size && characters[position] == "-") { indented = 1; position++ }
    } else {
        position++
        if (next_character == ">" || next_character == "&" || next_character == "|") position++
        role[depth] = character == ">" ? "output file" : "input file"
    }
}

# Called at the start of a line: read past the bodies of the here-documents that
# the previous line announced.
function read_heredocs(    count, i, line, body, start, end, after, literal, file) {
    count = heredoc_count
    heredoc_count = 0
    for (i = 1; i <= count; i++) {
        start = end = position
        literal = heredoc_literal[i]
        file = heredoc_file[i]
        while (position <= size) {
            end = position
            line = ""
            while (position <= size && characters[position] != "\n") line = line characters[position++]
            position++
            if (heredoc_indented[i]) sub(/^\t+/, "", line)
            if (line == heredoc_delimiter[i]) break
            end = position
        }
        body = substr(script_text[script], start, end - start)
        # A later command may run what this one writes to a file or, inside
        # $(...), hands to it as an argument.
        if (file == "" && depth > 1) file = EXPANSION
        if (file != "" && body ~ /push/) {
            written_file[++written_count] = file
            written_text[written_count] = body
        }
        if (line_shell) {
            queue_script(body, 0, line_headless, line_remote)
        } else if (!literal) {
            # Only text, except that the shell still runs its substitutions.
            after = position
            position = start
            while (position < end && position <= size) {
                if (characters[position] == "\\") position += 2
                else if (characters[position] == "$") read_expansion(EXPANSION)
                else if (characters[position] == "`") {
                    position++
                    parse_commands("`", depth_trusted[depth], depth_headless[depth])
                } else position++
            }
            position = after
            start_word()
        }
    }
}

# ---- Understanding one command ----

function base_name(path) { sub(/^.*\//, "", path); return path }

# If an earlier here-document wrote the file at `path`, parse its text too.
function run_written_file(path, headless, remote,    i) {
    path = base_name(path)
    gsub(SPLITTING, EXPANSION, path)
    for (i = 1; i <= written_count; i++)
        if (written_file[i] == path) queue_script(written_text[i], 0, headless, remote)
}

function has_expansion(text) { return index(text, EXPANSION) || index(text, SPLITTING) }

function analyze_command(    count, i, text, name, headless, relocated, remote, extra, shell, found_git) {
    count = word_count[depth]
    headless = depth_headless[depth]
    for (i = 1; i <= heredoc_count; i++) {
        if (heredoc_file[i] != "") continue
        text = output_file[depth]
        if (text == "" && words[depth, 1] == "tee") text = words[depth, count]
        text = base_name(text)
        gsub(SPLITTING, EXPANSION, text)
        heredoc_file[i] = text
    }
    relocated = remote = extra = shell = found_git = 0

    # Skip what can stand in front of a command without changing what it does.
    for (i = 1; i <= count; i++) {
        text = words[depth, i]
        if (text == "CLAUDE_HEADLESS=1") headless = 1
        else if (text ~ /^GIT_(DIR|WORK_TREE|COMMON_DIR|NAMESPACE)=/) relocated = 1
        else if (text ~ /^[A-Za-z_][A-Za-z0-9_]*=/) continue
        else if (text ~ /^(then|else|elif|do|if|while|until|time|command|builtin|exec|nohup|env)$/) continue
        else if (text == "!" || text == "{") continue
        else if (text == "timeout" && i < count && words[depth, i + 1] ~ /^[0-9.]+[smhd]?$/) i++
        else break
    }
    if (i > count) return

    name = base_name(text)
    if (name == "git") { analyze_git(i, depth_trusted[depth], headless, relocated, 0); return }
    if (name == "cd" || name == "pushd" || name == "popd") { directory_unknown = 1; return }
    if (name == "echo" || name == "printf") return
    if (name == "gh") { analyze_gh(i); return }

    # Another program. It may run a git command given as its arguments (sudo,
    # xargs, ssh), or a whole script given as one argument (bash -c, ssh, eval).
    run_written_file(text, headless, 0)
    if (name == "." || name == "source") shell = 1
    for (; i <= count; i++) {
        name = base_name(words[depth, i])
        if (shell && words[depth, i] ~ /push/ && words[depth, i] ~ /[ \t\n]/)
            queue_script(words[depth, i], 0, headless, remote)
        if (shell) run_written_file(words[depth, i], headless, remote)
        if (name ~ /^(sh|bash|zsh|dash|ksh|eval|ssh)$/) shell = 1
        if (name ~ /^(ssh|docker|podman|kubectl)$/) remote = 1
        if (name == "xargs") extra = 1
        if (name == "git" && !found_git) {
            found_git = 1
            analyze_git(i, 0, headless, relocated || remote, extra)
        }
    }
    if (shell) {
        line_shell = 1
        line_headless = headless
        line_remote = remote
        if (here_string[depth] != "") queue_script(here_string[depth], 0, headless, remote)
    }
}

# These change the current branch to one we cannot tell.
function analyze_gh(i,    subcommand) {
    if (i + 2 > word_count[depth] || words[depth, i + 1] != "pr") return
    subcommand = words[depth, i + 2]
    if (subcommand == "checkout") note_switch("unknown", "", 0, "")
    if (subcommand != "merge") return
    for (i += 3; i <= word_count[depth]; i++)
        if (words[depth, i] == "-d" || words[depth, i] == "--delete-branch")
            note_switch("unknown", "", 0, "")
}

# The command whose word number `i` is git.
function analyze_git(i, trusted, headless, relocated, extra,    count, text, path, known) {
    count = word_count[depth]
    path = ""
    for (i++; i <= count; i++) {
        text = words[depth, i]
        if (text == "-C") {
            if (path != "") relocated = 1
            path = words[depth, ++i]
        } else if (text ~ /^--(git-dir|work-tree|namespace)(=|$)/) {
            relocated = 1
            if (text !~ /=/) i++
        } else if (text == "-c" || text == "--super-prefix" || text == "--config-env") i++
        else if (text !~ /^-/) break
    }
    if (i > count) return
    if (text == "checkout" || text == "switch") analyze_switch(i, path)
    if (text == "branch") analyze_rename(i, path)
    if (text != "push") return

    known = !relocated && (path ~ /^[\/~]/ || !directory_unknown)
    if (has_expansion(path) || path ~ /[\n\037]/) { known = 0; path = "" }
    analyze_push(i, trusted, headless, extra, path, known)
}

function analyze_push(i, trusted, headless, extra, path, known,    count, text, letter_index, letter, name_index, forced, unclear, only_names, names, name_count, kind) {
    count = word_count[depth]
    forced = only_names = name_count = 0
    unclear = extra
    for (i++; i <= count; i++) {
        text = words[depth, i]
        if (only_names || text !~ /^-./) names[++name_count] = text
        else if (text == "--") only_names = 1
        else if (text ~ /^--force(-with-lease|-if-includes)?(=|$)/) forced = 1
        else if (text ~ /^--(all|branches|mirror)$/) unclear = 1
        else if (text ~ /^--(push-option|repo|receive-pack|exec)$/) i++
        else if (text !~ /^--/) {
            for (letter_index = 2; letter_index <= length(text); letter_index++) {
                letter = substr(text, letter_index, 1)
                if (letter == "f") forced = 1
                if (letter == "o") { if (letter_index == length(text)) i++; break }
            }
        }
    }

    # The first name is the remote, unless it is a variable that may hold
    # options or branches too.
    if (name_count > 0 && (index(names[1], SPLITTING) == 1 || (name_count == 1 && has_expansion(names[1])))) unclear = 1
    if (unclear) report("unresolved", trusted, forced, headless, path, known)
    else if (name_count < 2) report("implicit", trusted, forced, headless, path, known)

    for (name_index = 2; name_index <= name_count; name_index++) {
        text = names[name_index]
        if (sub(/^\+/, "", text)) forced = 1
        if (text == "HEAD" || text == "@") kind = "head"
        else {
            sub(/^.*:/, "", text)
            kind = classify(text)
        }
        report(kind, trusted, forced, headless, path, known)
    }
}

# Is this destination branch protected? If part of it is a variable or wildcard,
# go by whether the text before that could begin a protected name.
function classify(destination,    i, character) {
    if ("refs/heads/" != destination) sub(/^(refs\/)?heads\//, "", destination)
    for (i = 1; i <= length(destination); i++) {
        character = substr(destination, i, 1)
        if (character != EXPANSION && character != SPLITTING && character != "*") continue
        destination = substr(destination, 1, i - 1)
        if (index("refs/heads/", destination) == 1) return "unresolved"
        for (i = 1; i <= protected_count; i++)
            if (index(protected_names[i], destination) == 1) return "unresolved"
        return "feature"
    }
    if (destination == "" || destination == "HEAD") return "unresolved"
    for (i = 1; i <= protected_count; i++)
        if (destination == protected_names[i]) return "protected"
    return "feature"
}

# git checkout / git switch
function analyze_switch(i, path,    count, text, creating, created, names, name_count) {
    count = word_count[depth]
    creating = name_count = 0
    for (i++; i <= count; i++) {
        text = words[depth, i]
        if (text == "--") { if (!creating) return; break }
        if (text ~ /^-[A-Za-z]*[bBcC]$/ || text ~ /^--(create|force-create|orphan)$/) {
            creating = 1
            created = words[depth, ++i]
        } else if (text ~ /^(-|-d|-t|--detach|--track|--track=.*)$/) {
            if (!creating) { note_switch("unknown", "", 0, path); return }
            name_count++
        } else if (text !~ /^-/) names[++name_count] = text
    }
    if (creating) note_switch("new", created, name_count > 0, path)
    # With more names, the rest are files to restore and the branch stays.
    else if (name_count == 1) note_switch("existing", names[1], 0, path)
}

# git branch -m
function analyze_rename(i, path,    count, text, renaming, names, name_count) {
    count = word_count[depth]
    renaming = name_count = 0
    for (i++; i <= count; i++) {
        text = words[depth, i]
        if (text ~ /^(-m|-M|--move)$/) renaming = 1
        else if (text !~ /^-/) names[++name_count] = text
    }
    if (!renaming) return
    if (name_count == 1) note_switch("new", names[1], 1, path)
    else note_switch("unknown", "", 0, path)
}

function note_switch(kind, branch, tracking, path) {
    if (kind != "unknown" && classify(branch) == "unresolved") kind = "unknown"
    gsub(/[\001\002\037\n]/, "?", branch)
    switch_kind = kind
    switch_branch = branch
    switch_tracking = tracking
    switch_path = path
    switch_depth = depth
    switch_certain = 1
    switch_count++
}

function report(destination, trusted, forced, headless, path, known,    kind, certain) {
    certain = switch_certain && depth >= switch_depth
    kind = switch_kind
    # The switch was in another repository, or failing would leave us on the
    # branch of yet another switch.
    if (kind != "" && (switch_path != path || (!certain && switch_count > 1))) kind = "unknown"
    printf "%d\037%d\037%s\037%d\037%d\037%s\037%s\037%s\037%d\037%d\n", trusted, forced, destination, headless, known, path, kind, switch_branch, certain, switch_tracking
}
END_OF_PARSER

# Exact match against the protected branch names.
branch_is_protected() {
    case " $PROTECTED_BRANCHES " in *" $1 "*) return 0 ;; *) return 1 ;; esac
}

# Where would a push of the current branch go? Prints protected | feature |
# unresolved. Arguments: fields 3 and 5 to 10 of the parser's output.
current_branch_destination() {
    local kind="$1" directory_known="$2" path="$3" switch="$4" new_branch="$5" certain="$6" tracking="$7"
    local directory="$CWD" old_branch="" branch upstream

    # The shell expands ~ before git sees it, so the hook must too.
    case "$path" in
        "")    ;;
        /*)    directory="$path" ;;
        "~")   directory="$HOME" ;;
        "~/"*) directory="$HOME/${path#"~/"}" ;;
        *)     directory="$CWD/$path" ;;
    esac

    [ "$switch" != "unknown" ] || { echo unresolved; return; }
    if [ -n "$switch" ] && branch_is_protected "$new_branch"; then echo protected; return; fi

    # The branch we are on now matters unless we will surely have left it. An
    # existing name may be a file to restore rather than a branch.
    local leaving=0
    if [ "$certain" = "1" ]; then
        case "$switch" in
            new) leaving=1 ;;
            existing)
                if [ "$directory_known" = "1" ] \
                    && { git -C "$directory" show-ref --verify --quiet "refs/heads/$new_branch" \
                        || git -C "$directory" show-ref --verify --quiet "refs/remotes/origin/$new_branch"; } 2>/dev/null; then
                    leaving=1
                fi ;;
        esac
    fi
    if [ "$leaving" = "0" ]; then
        [ "$directory_known" = "1" ] || { echo unresolved; return; }
        old_branch="$(git -C "$directory" symbolic-ref --short --quiet HEAD 2>/dev/null || true)"
        [ -n "$old_branch" ] || { echo unresolved; return; }
        if branch_is_protected "$old_branch"; then echo protected; return; fi
    fi

    # `git push origin HEAD` goes to the branch of the same name, but a bare
    # `git push` may go to the upstream branch instead.
    if [ "$kind" = "implicit" ]; then
        if [ -n "$switch" ] && [ "$tracking" = "1" ]; then echo unresolved; return; fi
        for branch in "$old_branch" "$new_branch"; do
            [ -n "$branch" ] && [ "$directory_known" = "1" ] || continue
            upstream="$(git -C "$directory" rev-parse --abbrev-ref "$branch@{upstream}" 2>/dev/null || true)"
            if branch_is_protected "${upstream#*/}"; then echo protected; return; fi
        done
    fi
    echo feature
}

any_push=0 any_protected=0 any_forced=0 any_unresolved=0 any_headless=0 any_untrusted=0
if ! pushes="$(printf '%s\n' "$command_string" | LC_ALL=C tr -d '\001\002' \
        | LC_ALL=C awk -v protected_branches="$PROTECTED_BRANCHES" "$PARSER" 2>/dev/null)"; then
    # The parser itself broke; never take that for "no push here".
    any_push=1 any_unresolved=1 pushes=""
fi
while IFS=$'\037' read -r trusted forced destination headless directory_known path switch new_branch certain tracking; do
    [ -n "$destination" ] || continue
    any_push=1
    case "$destination" in head | implicit)
        destination="$(current_branch_destination "$destination" "$directory_known" \
            "$path" "$switch" "$new_branch" "$certain" "$tracking")" ;;
    esac
    [ "$destination" = "protected" ] && any_protected=1
    [ "$destination" = "unresolved" ] && any_unresolved=1
    [ "$forced" = "1" ] && any_forced=1
    [ "$headless" = "1" ] && any_headless=1
    [ "$trusted" = "1" ] || any_untrusted=1
done <<< "$pushes"

# No git push anywhere -> stay silent, let the normal flow proceed.
[ "$any_push" = "1" ] || exit 0

# How long the confirmation dialog waits for an answer before the push is denied.
DIALOG_SECONDS="${GATE_GIT_PUSH_DIALOG_SECONDS:-120}"

# Ask the user to confirm a push in a desktop dialog that gives up on its own
# after DIALOG_SECONDS. Claude Code's own "ask" prompt waits forever in a local
# terminal, which hangs an unattended agent; this dialog owns its own timeout.
# Its "Defer" button hands the decision back to Claude Code's own prompt, for
# when the user would rather answer there (that prompt then waits indefinitely).
# $1 = question. Prints allow | deny | defer | timeout | unavailable.
confirm_in_dialog() {
    local title="Claude Code: confirm git push"
    local message
    message="$(printf '%s\n\nRepository: %s\n\nCommand:\n%s\n\nDenied automatically after %s seconds without an answer.' \
        "$1" "$CWD" "$(printf '%s' "$command_string" | cut -c1-400)" "$DIALOG_SECONDS")"
    local result="" status=0

    case "$(uname -s)" in
        Darwin)
            command -v osascript >/dev/null 2>&1 || { echo unavailable; return; }
            result="$(osascript - "$message" "$title" "$DIALOG_SECONDS" 2>/dev/null <<'APPLESCRIPT'
on run arguments
    set answer to display dialog (item 1 of arguments) with title (item 2 of arguments) buttons {"Deny", "Defer", "Allow"} default button "Deny" with icon caution giving up after ((item 3 of arguments) as integer)
    if gave up of answer then return "timeout"
    if button returned of answer is "Allow" then return "allow"
    if button returned of answer is "Defer" then return "defer"
    return "deny"
end run
APPLESCRIPT
            )" || result=unavailable
            ;;
        MINGW* | MSYS* | CYGWIN*)
            windows_popup "$message" "$title"; return ;;
        *)
            # Windows Subsystem for Linux: use the Windows dialog.
            if grep -qi microsoft /proc/version 2>/dev/null && command -v powershell.exe >/dev/null 2>&1; then
                windows_popup "$message" "$title"; return
            fi
            # Other Linux and BSD: needs a graphical session.
            [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || { echo unavailable; return; }
            if command -v zenity >/dev/null 2>&1; then
                # An extra button prints its label and exits 1, like Deny does.
                local clicked
                clicked="$(zenity --question --no-markup --title="$title" --text="$message" \
                    --ok-label=Allow --cancel-label=Deny --extra-button=Defer --default-cancel \
                    --timeout="$DIALOG_SECONDS" 2>/dev/null)" || status=$?
                case "$status:$clicked" in
                    0:*) result=allow ;; 1:Defer) result=defer ;; 1:*) result=deny ;;
                    5:*) result=timeout ;; *) result=unavailable ;;
                esac
            elif command -v kdialog >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
                timeout "$DIALOG_SECONDS" kdialog --title "$title" --warningyesnocancel "$message" \
                    --yes-label Allow --no-label Deny --cancel-label Defer >/dev/null 2>&1 || status=$?
                case "$status" in 0) result=allow ;; 1) result=deny ;; 2) result=defer ;; 124) result=timeout ;; *) result=unavailable ;; esac
            else
                result=unavailable
            fi
            ;;
    esac
    case "$result" in allow | deny | defer | timeout) echo "$result" ;; *) echo unavailable ;; esac
}

# Windows (Git Bash, MSYS, Cygwin, or Windows Subsystem for Linux): a
# WScript.Shell popup, which has a built-in timeout. The text travels in
# environment variables to avoid quoting problems (WSLENV forwards them from WSL).
windows_popup() {  # $1 = message, $2 = title
    command -v powershell.exe >/dev/null 2>&1 || { echo unavailable; return; }
    local result
    # Popup type 3 = Yes/No/Cancel buttons (its labels can't be changed),
    # 48 = warning icon, 256 = "No" is the default. It returns 6 for Yes, 7 for
    # No, 2 for Cancel, -1 when it times out.
    result="$(GATE_MESSAGE="$1" GATE_TITLE="$2" GATE_SECONDS="$DIALOG_SECONDS" \
        WSLENV="${WSLENV:+$WSLENV:}GATE_MESSAGE:GATE_TITLE:GATE_SECONDS" \
        powershell.exe -NoProfile -NonInteractive -Command '
            $answer = (New-Object -ComObject WScript.Shell).Popup(
                $env:GATE_MESSAGE + "`n`nYes = allow, No = deny, Cancel = defer.",
                [int]$env:GATE_SECONDS, $env:GATE_TITLE, 3 + 48 + 256)
            switch ($answer) { 6 { "allow" } 7 { "deny" } 2 { "defer" } -1 { "timeout" } default { "deny" } }' \
        2>/dev/null | tr -d '\r')" || result=unavailable
    case "$result" in allow | deny | defer | timeout) echo "$result" ;; *) echo unavailable ;; esac
}

# Pushes that need a human's confirmation. Headless runs (a launcher exports
# CLAUDE_HEADLESS=1, e.g. the tidy-repos cron run.sh, or a push is prefixed with
# CLAUDE_HEADLESS=1) are denied outright. Otherwise the user is asked in a
# desktop dialog; no answer within DIALOG_SECONDS means deny. When no dialog can
# be shown at all (for example over SSH), or the user clicks "Defer", the
# decision falls back to Claude Code's own prompt, which waits as long as it
# takes -- fine here, because unattended runs are headless and were denied above.
ask_or_deny() {  # $1 = question (shown to the user), $2 = headless deny reason (shown to the agent)
    if [ "${CLAUDE_HEADLESS:-}" = "1" ] || [ "$any_headless" = "1" ]; then emit deny "$2"; fi
    case "$(confirm_in_dialog "$1")" in
        allow)   emit allow "The user approved this push in the confirmation dialog." ;;
        defer)   emit ask "$1" ;;
        deny)    emit deny "The user declined this push in the confirmation dialog. Do not retry it." ;;
        timeout) emit deny "Nobody answered the push confirmation dialog within $DIALOG_SECONDS seconds, so the push was blocked. Do not retry it; tell the user it still needs pushing." ;;
        *)       emit ask "$1" ;;
    esac
}

# Push to main/master/prod, in any refspec form, compound or not.
[ "$any_protected" = "1" ] && ask_or_deny \
    "Push to a protected branch (main/master/prod); confirm this is intended." \
    "Pushing to main/master/prod is blocked in headless runs; skip it, and if it needs pushing, ask the user to do it."

# Forced push (history overwrite) and unresolvable-target pushes: not
# auto-allowed either -- confirm with the user, or block when headless.
[ "$any_forced" = "1" ] && ask_or_deny \
    "Force push; confirm before overwriting history." \
    "Force push (history overwrite) is blocked in headless runs; skip it, and ask the user if it is needed."
[ "$any_unresolved" = "1" ] && ask_or_deny \
    "Could not determine the push target branch; confirm it is not main/master/prod." \
    "Could not determine the push target branch; blocked in headless runs to avoid an unconfirmed push to main/master/prod. If it is a feature branch, name it: git push origin <branch>."

# Only feature branches, but somewhere the other permission rules cannot see.
[ "$any_untrusted" = "0" ] || exit 0

emit allow "Push to a feature branch."
