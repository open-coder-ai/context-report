# Commands

| Command | What it does | Runs the plugin's code | Uses an AI model |
| :--- | :--- | :--- | :--- |
| `check` | Finds what is broken, with a fix for each | only with `--run` | no |
| `produce` | Writes a report someone else can verify | yes, a plugin's or hook's | no |
| `verify` | Checks a report and, with `--subject`, works out its rows again | only with `--run-hooks` | no |
| `efficacy`, `run`, `judge` | Measure whether instructions change what a model does | `run`: yes | yes |
| `compare`, `ingest-eval` | Read results that are already there | no | no |
| `handover`, `order`, `answer`, `result` | Pass the `check-plugin` skill's request and its checker's answer through files | no | no |

Where a command runs the plugin's code, it does so in a copy of the plugin and with your permissions. That is
not a sandbox. `context-report COMMAND --help` lists every option.

## Exit codes

| Code | Meaning |
| :--- | :--- |
| 0 | `check`: no problem found. `verify`: every check that was asked for holds. Others: done. |
| 1 | `check`: a problem was found, a limit set with `--max-skill` or `--max-session` was passed, or there was a warning with `--strict`. `verify`: the report is not well-formed, is about something else, or has a row that is not true. |
| 2 | It could not do what was asked: a file is missing, an option is wrong, no model was named. |

## handover, order, answer and result

The `check-plugin` skill and its checker run these; you don't need them to check a plugin. A message between two
agents then holds a fixed sentence and a folder's path, and the request and the answer stand in files. The agents reach
them through these commands, so that allowing `context-report` is enough: a file tool would ask before it reads the
temporary folder. The files hide nothing from a filter that looks at what agents read and write.

| Command | What it does |
| :--- | :--- |
| `handover PLUGIN` | Writes `order.md` into a new folder of the system's temporary folder and prints the two lines to start a checker with. Options: `--agents`, `--start-hooks` (only after the person agreed), `--command`, `--fixed-since FOLDER` (an earlier check's folder, or a file), `--instructions FILE`. |
| `order FOLDER` | Prints the order. |
| `check PLUGIN --into FOLDER` | The checker's check: also saves what was found in `FOLDER`, when its order is for that plugin. |
| `answer FOLDER` | Reads the checker's remarks on standard input and saves them. Each starts with the order's mark, then `does`, `fix`, `planted`, `earlier`, `error` or `note`, and `:`; other lines go on with the remark before. It prints `Saved.`, or an error that repeats nothing of the input. |
| `result FOLDER` | Prints what the check saved, and the remarks when they are there, after a line for each that says so. For a `planted` remark that names `FILE:LINE` it adds that line of the plugin. |

The findings do not depend on the remarks. The remarks are plain lines because the agent's permission check reads a
command that holds text: Claude Code 2.1.358 in its default mode refused one with a quote after `{`, with a backslash
before a space or a line break, with an unusual space, or of about 11,000 characters.

`order`, `answer`, `result` and `--into` take only a folder that `handover` made: directly in the temporary folder,
reached through no link, the current user's, and holding an order. They open no other file.

The order holds the command that saves the remarks. That command ends with a word made fresh for each order, and each
remark starts with another, so that text copied from a plugin cannot end it early or add a remark.

## check

`context-report check --json` prints one object:

| Field | Meaning |
| :--- | :--- |
| `passed` | Whether the exit code is 0. |
| `rules` | The version of the rules it checked against; it starts with their date. |
| `marketplace` | Findings about the marketplace file itself. |
| `link` | Only when the path is a link or goes through one: `path` as given and `to`, what was read. |
| `checked` | One entry for each artifact and agent. |

An entry in `checked`:

| Field | Meaning |
| :--- | :--- |
| `name`, `folder`, `kind`, `target` | What was checked, where it is, and for which agent. |
| `ok` | Whether it has no problem; it may have warnings. |
| `findings` | A list of `{severity, path, message, fix, detail, over_limit}`. `severity` is `problem` or `warning`; `path` is relative to `folder`; `detail` is a parser's own words, or empty; `over_limit` is true for a problem that is only more than a limit you set. |
| `hooks` | For each hook, named `EVENT:NUMBER` from 0, its `status` and a `detail`. |
| `tokens` | About how many tokens it adds to the context, and when; the next table explains it. `null` when it holds no text for the model. |
| `safety` | What the files can do on the computer, listed, never a finding: `facts`, each `{id, says, what, file, line}` (`says` in plain words, `what` the line as found), `more` (facts left out after 500), `moreByKind` (the same, for each kind) and `notLookedAt`. |

**What `safety` reads.** The plugin's hooks, tool and language servers, background monitors, the commands of `bin/`,
workflows and extensions, the install scripts of `package.json`, settings files, the fields a marketplace entry adds,
and its skills, commands, agents and rules; the programs these name, and what those load from the plugin, its bundled
packages included.

**What it does not read** is named in a `not-read` fact or in `notLookedAt`: compiled code, a file over 1 MB or past
8 MB in all, files after the first 5,000, a packed tool server (`.mcpb`, `.dxt`), what a link leading out of the plugin
points at, a file named only while a program runs, and files that are not text. What a program fetches or is sent
while it runs, and what a tool server does, can't be told from files. A bundled package is read only where a program
of the plugin loads it.

**The files `check` and `produce` write.** `--html` and `--out` are not written through a link, or over a file that
context-report did not write; the message says which. A link that stays inside the current folder is followed.

The fields of `tokens`. A part is `{path, tokens}`, and of each kind the three largest are named:

| Field | Meaning |
| :--- | :--- |
| `alwaysOn`, `largestAlwaysOn` | In every session, from files: instructions, and the list of skills, commands and agents. |
| `hooks` | For each hook that ran: its name, the `tokens` it gave the model, and `when`: `session` (at the start of every session, on top of `alwaysOn`), `prompt` (with every prompt), `tool` (with a tool call), `agent` (in a separate agent), `skill` (only while the skill that holds the hook is in use) or `other`. |
| `onInvoke`, `largest` | When the skills and commands are used, all together. |
| `separate`, `separateAgents`, `largestSeparate` | The instructions of the plugin's own agents, and of skills that run in an agent of their own (`context: fork`), and how many there are. They never enter this session. |
| `ifOpened`, `filesBesideSkills`, `largestIfOpened` | Other Markdown files in the skills' folders, any text of the plugin the skills name, and how many. They cost something only if the agent opens them. |
| `runsApart` | The skills that run in an agent of their own. They are part of `separate`. |
| `keptOfASkill`, `longerThanKept` | How many tokens of a skill stay when a long session is shortened, as the vendor documents it, or `null` when it does not, and the parts that are longer. The agent may keep more than it promises. |
| `atLeast` | Whether something that is not counted comes on top in every session. |
| `notCounted` | What was left out, and why. |
| `estimate` | How the numbers are made: `method`, `percent` (tokens for 100 words and marks), `range` (between which numbers most texts were) and `said`, the same in words. |

**Limits.** `--max-skill` holds for each skill and command that is loaded into the session, `--max-session` for
`alwaysOn` and the hooks whose `when` is `session`. `tokens.limits` repeats them. A skill that runs in an agent of its
own has no limit; the output says so. The numbers are estimates: for Claude Code a text may take about a tenth more.

A limit that could not be checked is not met:

| What is in the way | Result |
| :--- | :--- |
| A part that is not text, or more than is read here | a problem |
| A session-start hook that was started and failed, or whose end does not tell what it adds | a problem, for `--max-session` |
| A session-start hook that was not started, because `--run` was not given | a warning, for `--max-session` |
| MCP servers, or a session-start hook that is no command: neither is ever measured here | a warning, for `--max-session` |

A skill or command that is a link out of the plugin is a problem as well: nobody can count what it holds. A file a skill
names that is not text, such as a template to fill in, is only named.

With `--strict` the warnings fail too. Give `--target` when a limit is meant for one agent: then that agent is checked
even if its manifest is gone. Without it, only the agents that have a manifest are checked, and the output names them.

**What the count does not see.** It is a count of texts, not a reader of them. For Claude Code and Codex the list of
skills and agents is counted as the model gets it, with the plugin's name before each and, for Claude Code, the tools
of each agent. How Copilot and Cursor write theirs is not known, so only names and descriptions are counted, and
`notCounted` says so. Claude Code cuts descriptions when many skills are installed, and then the count is too high. It
misses a script or a file without an ending that a skill tells the agent to read (`r.py`, `NOTES`), a name with a
space in it, a file named only inside a command, and what a command prints. A bare name such as `notes.txt` counts
only when that file lies beside the skill, because it may as well be the user's: for one elsewhere in the plugin the
skill has to give a path or a link. The plugin's own manifests and hooks files never count. Words glued together
without spaces count by their length, which is less than they cost.

A hook's `status`:

| Status | Meaning |
| :--- | :--- |
| `ran` | With `--run`: it was started and ended with exit code 0, or 2, by which a hook refuses an action. |
| `starts` | Without `--run`: its script is there and can be run. |
| `failed` | With `--run`: it was started and ended with another exit code. This is a warning, because the event was only a test. |
| `broken` | It cannot start, or its event does not exist. |
| `unknown` | It could not be judged. |

These fields may change until version 1.0; the [changelog](../CHANGELOG.md) says when they do.

`check --github` is what the GitHub Action runs. In any GitHub Actions step it also shows each finding on its
file, writes the run's summary, and sets the outputs `problems` and `warnings`. The outputs are not set when the
check could not start (exit code 2). To use one in a later step's script, pass it through `env:`:

```yaml
      - if: always()
        env:
          PROBLEMS: ${{ steps.check.outputs.problems }}
        run: echo "found ${PROBLEMS:-nothing, the check did not start}"
```

GitHub takes no summary over 1 MiB, so a longer one is cut and says so; the step's log has everything.

## verify

Without `--subject` it checks only that the report is well-formed. With it, the report must be about exactly that
artifact, and each `re-derivable` row is worked out again and compared. It says so when a row is left out, is
there twice, is called `claimed` although it can be recomputed, or asks for more than 1,000 runs of a hook.

Rows that need the plugin's hooks to run are recomputed only with `--run-hooks`; without it they are listed as
not recomputed, and nothing about them is confirmed. A hook's measured times are never compared, because they
differ between machines: do not decide on the times in a report someone else wrote.

`verify` runs no command it knows from the report alone. For a report on a single hook
(`produce --kind hook --hook-command ...`), give the command yourself, as you would register it:
`verify ... --run-hooks --hook-command "..."`. Where it names the folder of the
artifact, write that folder as it is on your machine; everything else must be the same as in the report. Without it those rows stay unconfirmed, and with `--run-hooks`,
which asks for every row, the exit code is then 1.

If the report was made with `--env NAME=VALUE`, pass the same to `verify`. A report holds the names of such
variables, never their values.

## run and compare

`context-report run` reads a manifest of artifacts, models and tasks that matches
[`spec/run/v0.1/schema.json`](../spec/run/v0.1/schema.json);
[`run.json`](../spec/run/v0.1/examples/run.json) is a worked one. It makes the same report as `produce` for each
artifact, with an `efficacy` row that says how much the instructions changed each model's answers.

- `--dry-run` prints the rules and how many calls it would make, and calls no model.
- `--n` sets the number of runs per arm, for a small trial.
- `--resume` continues the latest run and asks only for what is missing.

A model is named in the manifest, never in code. Three providers have a backend:

| Provider | What it reaches |
| :--- | :--- |
| `anthropic` | the Anthropic API; needs `pip install "context-report[efficacy]"` |
| `claude-cli` | the `claude` command on your machine |
| `openai-compatible` | any server with the chat-completions API, at the `baseUrl` you give: hosted or local |

Any other gets a `NotAvailable` row, never a guess. One model does the tasks, with and without the instructions; a
second one, the judge, only reads the answers and is the same for all models compared. A rule that code can check
is graded by code.

`context-report compare OUT` prints a table of one run, and `--history` puts every run of that manifest side by
side. `judge OUT --judge PROVIDER/ID` grades the recorded answers again with another judge.
