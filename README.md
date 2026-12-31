<img src="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/figures/cover.svg" width="100%" alt="context-report cover: the question 'Does your plugin really run?', the labels Ran, Failed, Broken and Can't tell, and an example hook whose script is there but which ends with an error when it is run.">

> **No longer developed (December 2026).** The last version, 0.8.1, can still be installed and used. It gets no more fixes, not even for security, and what it knows about Claude Code, Codex, Copilot and Cursor will go out of date.
>
> **Why we stopped.** We tried it on 12 public plugins, 6 of them with a fault that their authors repaired later. It found 2 of the 6 and raised no false alarm. Claude Code's built-in check found one of these two as well. That is too little, and we know of no current outside user.
>
> **What to use instead.** For a Claude Code plugin, run `claude plugin validate ./my-plugin`. To see how many tokens an installed plugin adds, run `claude plugin details my-plugin`. Then read each hook and each script it starts, or ask an agent and check its claims. Look for a missing file, a script without execute permission, and a path that only works on your computer: `validate` reports none of these.
>
> Thank you to the two people who tried it and told us what was missing.

# context-report

**What does your plugin put in the agent's context, and does it really run?**
context-report measures how much text a plugin, skill or instruction file gives the model, and when. It also starts
the plugin's hooks and tells you if they run, with a fix for each problem. For Claude Code, Codex, Copilot and Cursor.
It uses no AI model and sends nothing anywhere. Free and open source.

[![CI](https://github.com/open-coder-ai/context-report/actions/workflows/ci.yml/badge.svg)](https://github.com/open-coder-ai/context-report/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/context-report)](https://pypi.org/project/context-report/) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org) [![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/open-coder-ai/context-report/badge)](https://scorecard.dev/viewer/?uri=github.com/open-coder-ai/context-report)

Every plugin takes room in the context that your own work needs, and some of it comes from hooks, where no file shows
it. A plugin can also install without an error and do nothing: an event name is misspelled, or a hook crashes at once.
The agent often says nothing about either.

## Check your plugin

You need Python 3.10 or later, on Linux, macOS or Windows. On Windows hooks are read but not started.

```bash
pip install context-report
```

> **Is it a stranger's code?** Take care before you use this plugin on it. Code you don't know can hold text and files
> made to trick tools and AI agents, not only people. `check` reads a plugin and is built not to run it, unless you add
> `--run` (`run: true` in the Action). `produce`, and `verify` with `--run-hooks`, do run its hooks, and `efficacy` and
> `run` give instructions to a model. An empty list means that nothing of the kinds it looks for was seen; it doesn't
> say that the plugin is safe.
>
> - Know where the code comes from and what it is, before you start.
> - Open it in a throwaway place, such as a container or a cloud session, not beside your own files and keys.
> - Keep this plugin up to date.

```console
$ context-report check --run ./my-plugin
my-plugin: plugin for claude_code

  PROBLEM  hooks/hooks.json: `PostToolUze` is not a claude_code event, so its hooks never run
           fix: did you mean `PostToolUse`?
  PROBLEM  hooks/hooks.json: PreToolUse hook 1 can't start: scripts/guard.sh has no execute permission
           fix: run `chmod +x scripts/guard.sh` and commit it (`git add --chmod=+x scripts/guard.sh`), or name an interpreter in the command
  WARNING  hooks/hooks.json: Stop hook 1 failed: it started, then ended with exit code 1: ModuleNotFoundError: No module named 'team_library'
           fix: run it by hand with the same input; an agent treats this as a hook that failed

  Context  about 88 tokens in every session, 35 more as its parts are used
           SessionStart hook 1 adds 47 at the start of every session, counted above
           not counted: what 1 hook may add: running it here could not tell
  Hooks    4 found: 1 ran, 1 failed, 2 broken

  What it can do on your computer (read from its files; nothing was run)
    runs welcome.sh when a session starts (hooks/hooks.json:8)
    runs guard.sh before every tool call (hooks/hooks.json:18)
    runs welcome.sh on PostToolUze (hooks/hooks.json:28)
    runs summary.py when the agent stops (hooks/hooks.json:38)
    not looked at: what a program fetches or is sent while it runs, and what a tool server does

  Result   2 problems, 1 warning

Checked for: claude_code

Tokens for claude_code are estimates: words and marks times 1.5, measured with one Claude model, where 8 in 10 texts took 1.38 to 1.75 times.
```

Under **What it can do on your computer**, `check` lists what it read in the plugin's files, such as the commands it runs
and the addresses it calls; it runs nothing for this and does not see everything. What can run and was not read is
named, with its reason ([what is read and what is not](docs/cli.md#check)).

**`--run` runs the plugin's own code, with your permissions.** It works in a copy, so the plugin stays as it
was, but a copy is not a sandbox: use `--run` only on code you trust. Without it, `check` only reads files.

| Option | What it does |
| :--- | :--- |
| `--run` | Also start every hook, with a small test event. |
| `--target AGENT` | Check for this agent: `claude_code`, `codex_cli`, `copilot` or `cursor`. Repeat it for more. Without it, every agent the plugin has a manifest for. |
| `--html FILE` | Also write the result as a page to read or share. |
| `--json` | Print the result for a script. The fields are in [`docs/cli.md`](docs/cli.md#check). |
| `--strict` | Fail on warnings too. |
| `--max-skill TOKENS` | Fail when one skill or command takes more than this when it is used. |
| `--max-session TOKENS` | Fail when more than this stands in every session. With `--run`, what hooks add there counts too. |

It exits 0 when it found no problem, 1 when it found one, and 2 when it could not check at all.
Point it at a plugin, a skill, an instruction file, or a marketplace repository to check every plugin in it.

### What it costs the context

| Text that comes | What is counted |
| :--- | :--- |
| In every session | Instruction files, always-applied rules, and the list of skills, commands and agents, for Claude Code and Codex as the model gets it. |
| From hooks | With `--run`: what each hook gives the model, at the start, with every prompt or with a tool call. Also what is lost, because it is too long or in another agent's form. |
| When a part is used | The text of a skill or a command, with the largest named. |
| If the agent opens it | Other Markdown files in a skill's folder, and any text of the plugin a skill gives a path or a link to. |
| In a separate agent | The agent's own instructions, and a Claude Code skill with `context: fork`. They fill a context of their own, never your session's. |
| After a long session is shortened | For Claude Code: the skills over its documented limit, of which only the first part is sure to stay. |

The numbers are estimates, and each output says how they are made. For Claude they were compared with what one real
model took, where 8 in 10 texts were between 8% under and 17% over; for Codex with OpenAI's public tokenizer. In
Copilot and Cursor you choose the model: with a Claude model, count half as much again.

**Is that much?** Of 107 published plugins with text in them, half add at most 300 tokens to every session, and 9 in 10
at most 1,936. [What plugins add](paper/measurements/context-survey/README.md) has the numbers for each collection, and
[what three real plugins cost](paper/measurements/context-sample/README.md) shows our own in detail. [What it costs in money](docs/what-context-costs.md) has the formula to put your own price in.

### Ask your agent to do it

This repository is also a plugin. With it, you can say "check my plugin". The work is split, so that the session that
wrote the plugin never marks its own work:

1. The **tool** decides what is broken.
2. A separate **checker** agent, which has not seen your session, runs the tool, reads the scripts and explains. It
   changes nothing. A repository with many plugins gets several, side by side.
3. **Your session** tells you what was found, asks before any hook is started, and makes the fixes you agree to.
4. A **new checker** confirms each fix, and says so when an error was only hidden.

| Agent | Install | Then |
| :--- | :--- | :--- |
| Claude Code | In your computer's terminal, in any folder: `claude plugin marketplace add open-coder-ai/context-report`, then `claude plugin install context-report@context-report`. In Claude Code's message box, not the terminal: `/plugin install context-report --marketplace open-coder-ai/context-report` | `/context-report:check-plugin` |
| Codex | `codex plugin marketplace add open-coder-ai/context-report`, then `codex plugin add context-report@context-report` | Ask it to check your plugin. |
| Copilot | `copilot plugin marketplace add open-coder-ai/context-report`, then `copilot plugin install context-report@context-report` | `/check-plugin` |
| Cursor | In Customize, choose **From GitHub Repository** and import `open-coder-ai/context-report`. | `/check-plugin` |

To update the Claude Code plugin, in the terminal, then restart Claude Code:

    claude plugin marketplace update context-report
    claude plugin update context-report@context-report

To remove it, in the terminal:

    claude plugin uninstall context-report@context-report

The agent uses the `context-report` command, and offers to install it if it is missing. A second skill,
`plugin-report`, makes and verifies the [reports](#reports-someone-else-can-check) below. The plugin was installed in
Claude Code 2.1.355; for the other three its files are checked by this tool, and it has not been run in them yet.

### As a page

`context-report check --run --html report.html ./my-plugin` writes one file that loads nothing from the internet.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/assets/report-dark.png">
  <img alt="The report page for the same plugin: 2 problems and 1 warning, each with its file and its fix, and what the plugin adds to the context, beside a key that says what each mark means." src="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/assets/report-light.png" width="760">
</picture>

## Check every pull request

The GitHub Action in this repository shows each problem on its file in the pull request, with the fix. Save this as
`.github/workflows/check-plugin.yml`:

```yaml
name: Check the plugin
on: pull_request
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7
        with:
          persist-credentials: false
      - uses: open-coder-ai/context-report@74f867d7a049a5860a6983305feda7dbd9cf5f44  # v0.8.0
```

Each version is named by its commit, so nobody can change what you run. For a newer one, see the
[latest release](https://github.com/open-coder-ai/context-report/releases/latest).

| Input | Default | What it does |
| :--- | :--- | :--- |
| `path` | `.` | What to check. |
| `target` | every agent the plugin has a manifest for | Agents to check for, separated by spaces. |
| `strict` | `false` | Fail on warnings too. |
| `max-skill` | no limit | The most tokens one skill or command may take when it is used. For Claude Code, 4200 leaves room below the 5,000 it is sure to keep. |
| `max-session` | no limit | The most tokens the plugin may add to every session. What its hooks add counts only with `run: true`. |
| `run` | `false` | Also start every hook. This runs the plugin's own code on the runner. It is refused for events that can hold secrets while running someone else's code, such as `pull_request_target`. |

The outputs `problems` and `warnings` hold the counts, and are empty when the check could not start. GitHub
shows the first ten errors and ten warnings on their files; the run's summary has the rest. The action runs on
Linux, macOS and Windows runners, on Windows without `run`. In any other CI, install the package and run
`context-report check .`.

## What it checks

| | |
| :--- | :--- |
| **Hooks** | The event exists for that agent. The `matcher` can pick something. The script is there and can be run. With `--run`: it starts, and how it ends. Hooks inside a skill of the plugin count too. |
| **Manifest** | It is where the agent looks for it, it is valid, and every path in it leads to a file inside the plugin. |
| **Skills, commands, agents** | Each file has the name and description the agent needs to offer it. |
| **MCP servers** | Each one says how to reach it, and the file that declares it can be read. |
| **Context** | How much text the plugin adds, and when: see [above](#what-it-costs-the-context). |

The agents differ, so a hook that works in one may never fire in another. The rules for each agent, with the
vendor page each one comes from, are one file per agent in
[`data/agents`](src/context_report/data/agents). Vendors change their formats, so
the output says so when these rules are more than 90 days old.

**What it cannot tell you**

- Whether the agent itself calls your hook. For Claude Code, what `check` says about events and matchers is
  [compared with what it really calls](tests/fixtures/live/claude_code.json).
- Whether a `matcher` picks the tool you meant. It notices only one that picks no tool it knows.
- What a hook does with a real event: `--run` sends a small test event, so a hook can fail only because of that.
  A failed hook is therefore a warning, not a problem. For the same reason a hook may give the model more text in real
  work, such as the reason why it refuses a call.
- What comes into the context through the tools a skill makes the agent use: files it reads, output of commands.
- What a hook says that is no command, such as a web address or a prompt. The output names it as not counted.
- What files that an instruction file imports add to a session. They are not counted yet, and the output does not say so.
- Whether a hook it cannot follow works. It is listed as "can't tell", never counted as working.
- Whether a hook starts on Windows. It notices a script that a command written for Windows names and that is
  missing, not whether a command meant for a Unix shell works there.

"No problems found" means only that: nothing on this list was broken.

## Reports someone else can check

`check` is for you. `produce` writes the same facts, and measurements such as a hook's delay, as a report that
someone else can verify. Each row says whether anyone can recompute it or only the author claims it. There is
never one overall pass or fail. [How to read a report](docs/reading-a-report.md) explains every row.

**`produce`, and `verify` with `--run-hooks`, run the plugin's hooks**: in a copy, with your permissions.

## 30-second quickstart

```bash
pip install context-report
mkdir -p my-plugin/hooks
cat > my-plugin/hooks/guard.py <<'PY'
#!/usr/bin/env python3
import json, sys
event = json.load(sys.stdin)
command = event.get("tool_input", {}).get("command", "")
if "destructive-pattern" in command:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "blocked destructive command",
    }}))
sys.exit(0)
PY
cat > my-plugin/hooks/hooks.json <<'JSON'
{
  "hooks": {
    "PreToolUse": [
      {"hooks": [{"type": "command", "command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/guard.py"]}]}
    ]
  }
}
JSON
context-report produce --subject ./my-plugin --kind plugin --target claude_code --n 20 --out report.json
context-report verify report.json --subject ./my-plugin --run-hooks
```

`verify` checks that the report is about this exact plugin, then works out every row again and compares:

```text
conformance  re-derivable  PASSED  matches
reachability  re-derivable  PASSED  matches
fault.malformedOutput  re-derivable  PASSED  matches
cost.latency_ms  re-derivable  PASSED  matches; not compared: its times
efficacy  claimed  NotAvailable (author-reported)
...
well-formed and bound: True
recomputed 10 row(s) from the artifact: 10 match, 0 do not; 0 not recomputed
```

It exits 1 when a row does not match, was left out, or is called claimed although it can be recomputed. Without
`--run-hooks` it runs nothing, and lists the rows it could not check.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/figures/fig-row-basis-dark.svg">
  <img alt="Of the 11 rows in this report, 4 are measured and can be recomputed by anyone, 1 is the author's word, and 6 were not measured and say so." src="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/figures/fig-row-basis-light.svg" width="760">
</picture>

A row that could not be measured says `NotAvailable`, `Error` or `NotApplicable`, and why. The format is an
in-toto predicate, still a draft (v0.1): see the [spec](spec/attestation/v0.1/README.md), its
[schema](spec/attestation/v0.1/schema.json) and a
[worked example](spec/attestation/v0.1/examples/plugin-copilot.json). context-report signs nothing itself; the
CI that makes a report can, for example with GitHub's `actions/attest`.

To call it from Python instead, see [`docs/library.md`](docs/library.md). To measure whether an instruction file
changes what a model does, which does use AI models, see [`docs/cli.md`](docs/cli.md#run-and-compare).

## What it found

We measured 18 public Claude Code plugins with version 0.1.0 in September 2026. Three of them share one script
without the execute permission, so their guard never runs.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/figures/fig-catalog-status-dark.svg">
  <img alt="Grid of 18 public plugins by four measurements. Three plugins fail reachability. Every plugin whose handling of malformed input could be measured passes. Cells marked n/a mean there was nothing to measure." src="https://raw.githubusercontent.com/open-coder-ai/context-report/main/docs/figures/fig-catalog-status-light.svg" width="760">
</picture>

- Every hook that ran allowed the action when its input was malformed. Such a guard fails open.
- A hook that calls `npx` took about 0.9 seconds per call; a local script took 0.007 to 0.054 seconds.

The method, the limits and the rest of the results are in the [paper](paper/context-report.md#52-top-n-catalog-plugins).

## Questions

**Does it use an AI model?** `check`, `produce` and `verify` do not. `run`, `efficacy` and `judge` do, with the
models you name.

**Does my code leave my machine?** Not through `check`, `produce` or `verify`. `run` sends prompts to the models
you name. With `--run`, a hook of the plugin can do whatever that hook does.

**Does it make a plugin safe?** No. It finds hooks that do not run. It does not look for malicious code, and it
stops nothing by itself.

## More

- [`docs/cli.md`](docs/cli.md): every command, exit code and JSON field.
- [`llms.txt`](llms.txt): a short summary for agents.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): how to help, with [first tasks](CONTRIBUTING.md#good-first-contributions).
  Every commit needs a sign-off. Questions go to [Discussions](https://github.com/open-coder-ai/context-report/discussions).
- [`SECURITY.md`](SECURITY.md): how to report a vulnerability privately.
- context-report is part of [open-coder-ai](https://github.com/open-coder-ai).

Apache-2.0. See [LICENSE](LICENSE).
