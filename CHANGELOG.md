# context-report changelog

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Per in-toto convention, `0.X` versions are major: fields may change until 1.0.

## [Unreleased]

- context-report is no longer developed; 0.8.1 is the last version.

## [0.8.1] - 2026-12-25

### Changed

- A plugin's agent without a `name` or `description` is no longer a problem for Claude Code, which takes it; a missing
  `description` is a warning. An agent file checked by itself still needs both.
- Front matter is read as Claude Code reads it: a block it cannot parse is a problem and none of its fields are counted,
  and a `description` that is a list or a map is a problem.
- `result` says how many checks and answers came. Of two checks of one plugin for one agent the worse counts, and every
  answer's remarks are shown.
- A Cursor rule with `alwaysApply: false`, or a described file in an `agents` folder, checked by itself is no longer
  called always loaded.
- Hooks written in a marketplace entry are checked, and entries that make several plugins out of one folder are
  reported one by one.
- The checker that needs no model judges a rule about tabs only when the rule asks for tabs.
- A YES or NO in bold or after other words is read as written; an answer with neither ends in one line.
- An agent that only rules tools out is not said to get every tool. A forced output style, a link to a sibling plugin's
  files and what monitors print are named as not counted. A `.*` matcher is worded as every tool call.
- No warning about a `.*` matcher on an event that ignores matchers, a folder beside the manifest that the manifest
  names, or another agent's Gemini CLI hooks file.
- The README gives the install lines for a terminal and for Claude Code's message box.
- A report made by 0.8.0 or earlier on a plugin with one of the shapes above may no longer verify: make it again.

## [0.8.0] - 2026-12-24

### Added

- `handover` writes what a checker is to do into a file and prints two lines; `order` prints it, `check --into` saves
  what the tool found beside it, `answer` saves the checker's remarks, and `result` prints both. The `check-plugin`
  skill and its checker use them, so that no file tool has to open the temporary folder. A second check names the folder
  of the first.
- The findings are saved by the check itself: if the checker's remarks can't be saved, you still get them, and the skill
  says that the remarks are missing. The remarks are plain marked lines, which the agent's permission check reads.

### Changed

- `check-plugin` and its checker hand each other files, so that a filter on messages between agents is not tripped by
  a plugin's folder or a finding, and the checker replies `Saved.`. After a refusal by a hook or a permission rule the
  skill stops and says so.
- Both skills need `context-report` 0.8.0 or later.
- For Claude Code, the warning about a skill or command without a `description` says what happens: the first line of its
  text is shown instead. A report made by 0.7.0 or earlier that holds this warning no longer verifies: make it again.
- The `check-plugin` skill names the largest part when used, and gives the sum only as "all parts together".
- Each command of the skills and the checker is one program call, run where the session is, instead of a chain that
  first makes a new empty folder. The `context-report` command takes the folder it is started in off Python's import
  path, so that an empty or relative entry in `PYTHONPATH` loads nothing from it.
- Text from a plugin or a finding goes into a file only with the agent's file tool.
- After a refusal the skill quotes its exact words, and says whether it was a hook or a rule, or the agent's ordinary
  permission question.

## [0.7.0] - 2026-12-24

### Added

- `check` lists what a plugin's files can do on your computer: hooks, tool and language servers, background monitors,
  commands put on the agent's shell path, install scripts, what may run without asking, addresses, packages, places
  written outside its folder, invisible characters, a file that is downloaded and run, keys that are read, a safety
  check turned off, a sentence that tells the agent to keep something from you. Nothing is run or fetched. It is a
  list: it adds no warning and never changes the exit code. `--json` and `--html` have it.
- What can run and was not read is named, with its reason. "Nothing of the kinds looked for was seen" is said only
  when there is no such line.
- A marketplace entry's own hooks, servers and parts are read, and so are the programs a command names and what they
  load from the plugin.
- Where a plugin has more facts than are listed, their number is said by kind.
- `check` says when the path is a link and where it leads. In the GitHub Action a link out of the workspace fails.

### Changed

- Every file the program writes (`--html`, `--out`, a run's folder, the cache) is written beside its name and renamed,
  never through a link and never over a file context-report did not write.
- The digest of a folder covers the links inside it, by name and target. A report made by 0.6.0 or earlier for a
  plugin with links no longer verifies, and `verify` says why: make it again.
- The skills run their commands from a new empty folder.

### Fixed

- Front matter that stands for very much through YAML aliases is reported, whichever field holds it.
- A manifest's `"skills": true` is reported and the check goes on, and so is a `mcpServers` of the wrong type.

## [0.6.0] - 2026-12-23

0.5.1 was prepared and never published; what it had is in here.

### Changed

- The number for every session counts the list of skills and agents as the model gets it. For Claude Code that is the
  plugin's name before each part and the tools of each agent, 15 to 43% more for three plugins; compared letter for
  letter with the list in its own session log. For Codex it is the form in its source code. A tight `--max-session`
  can fail now. What a skill costs when it is used is the same, so nothing changes for `--max-skill`.
- For Copilot and Cursor, whose form is not known, `check` says so under "not counted" and counts as before.
- The rows of `cost.context_tokens` name the new way in `conditions.surface`. `verify` still checks reports of 0.5.0 in
  the way they were counted, and marks that row "counted the old way".
- The likely range for Claude Code is 1.38 to 1.75 instead of 1.37 to 1.66: a second measurement, in eight more
  contexts, was wider at the top.
- The advice for `--max-skill` is 4200 instead of 4400, for the same reason.

### Added

- What 543 published plugins add to the context, as a yardstick: `paper/measurements/context-survey`.
- The count beside Claude Code's own estimate, for four plugins: `paper/measurements/context-sample`.
- `docs/what-context-costs.md`: the formula for the price of context, with one dated example.

## [0.5.0] - 2026-12-23

### Added

- `check` says when a plugin's text enters the agent's context, not only how much there is. With `--run` it measures what
  each hook gives the model, by the agent's own rules: at the start of every session, with every prompt or with a tool
  call. A plugin that is only a hook had no context cost at all before.
- A hook whose text is cut, because it is longer than the agent passes on, or lost, because it is in another agent's
  form, is a warning with the form that works.
- The largest parts are named, and for Claude Code the skills over its documented limit: only the first 5,000 tokens of a
  skill are sure to stay when a long session is shortened.
- Other Markdown files in a skill's folder, and any text of the plugin a skill gives a path or a link to, are counted
  apart: they cost something only if the agent opens them.
- The page of `--html` shows the likely range beside each number.
- `--max-skill` and `--max-session`, in the action `max-skill` and `max-session`: limits you set, over which `check` fails.
  A limit that could not be checked is not met, also for a skill that is a link out of the plugin. Without them nothing
  changes.
- The output names the agents that were checked.
- `--run` sends a hook the fields its event really brings, such as how the session started.
- What three plugins of our own cost, next to what Claude Code itself says: `paper/measurements/context-sample`.

### Changed

- For Claude Code, a text counts half as many tokens again as before. The old count was a third too low: in a real
  session 114 texts took 1.49 times as many.
- A word of more than 16 characters counts as several. Before, any name was one token, however long.
- The instructions of a plugin's own agents are no longer part of "as its parts are used": they fill a context of their
  own. In `--json` they are in `separate`.
- A skill with `context: fork` is counted there too, and a long description only as far as Claude Code lists it.
- When something that is not counted comes on top in every session, such as the tools of an MCP server, also one declared
  in the manifest, `check` says "at least".
- A hook that gives Claude Code a valid JSON answer has run, whatever its exit code: Claude Code takes the answer.
- `verify` cannot check a `cost.context_tokens` row of 0.4.0 or earlier, because it was counted by another method. It says
  so, and still ends with exit code 1.
- What Codex takes of a hook's output follows its source code: it refuses a whole answer for one field it does not know.
- Hooks that are no command (`http`, `mcp_tool`, `prompt`, `agent`) are named as not counted.
- `README`, `CHANGELOG`, `LICENSE` and the like at the top of a plugin that is one skill do not count as files beside it,
  unless the skill links to them.
- No plugin can keep the count busy: at most 10 MB of its parts, and 10 MB beside its skills, are read, and at most
  20,000 names in its skills are looked up. Names and descriptions are counted whatever the size of the rest.

### Security

- A plugin whose folder, files or events have names such as `::error::...` could give a CI runner a command through what
  `check` and `verify` print, when they were run in a CI step without `--github`. Every text of a plugin and every line
  of output now goes through one function that spells such names out. 0.4.0 and earlier have this fault.

### Fixed

- A folder tree too deep for any path, or a link to a name too long for the system, crashed `check`.
- `check` listed everything behind a `commands` or `agents` link that leads out of the plugin before it refused it.

## [0.4.0] - 2026-12-23

### Added

- `check` judges each hook's `matcher` by the agent's own rules: one that picks no tool or value the agent has,
  one that names an MCP server without a tool, one the event ignores, and one that is no valid pattern.
- Hooks written inside a skill file of a plugin are read, checked, started with `--run` and part of a report, as Claude
  Code runs them. For a skill checked on its own, only how they are written is checked. Hooks in a plugin's agent file
  are a problem, because Claude Code ignores them.
- A skill whose front matter can't be read, and which may declare hooks there, is named in `check` and in a report.
- Windows: `check`, the action and `verify` work there. `--run`, `--run-hooks` and `produce` for a plugin with
  hooks refuse, because each agent starts hooks in its own way on Windows and that is not tested.
- A script named in Codex's `commandWindows` or Copilot's `powershell` that is not in the plugin is a warning.
- `verify --hook-command`: confirms a report on a single hook, with the command as you know it.
- What `check` says of events and matchers is compared with which hooks the real Claude Code calls, in 17 cases:
  `tools/live_claude.py` records it, a test holds it against `check`.
- `docs/reading-a-report.md`: what each row of a report asks, how it is answered, and what each result means.

### Changed

- A plugin's hooks are read up to 5,000 in all. A file that goes over is reported and not read, so no plugin can
  keep the check busy.
- What is recorded of each agent is one file per agent, in `src/context_report/data/agents`. A weekly job compares
  the events in it, and the tools where the vendor lists them all, with the vendors' own pages.
- A report that calls a skill with hooks something else is refused.
- The rules for each agent are a new version, so `verify` does not accept a `conformance` row of 0.3.0.

## [0.3.0] - 2026-12-22

### Added

- A GitHub Action, `action.yml` in this repository: runs `check` and shows each finding on its file in the
  pull request. It installs the tool from its own commit, with every dependency pinned by hash. Linux and
  macOS. It starts hooks only when asked, and only for events that cannot hold secrets while running someone
  else's code.
- An agent plugin for Claude Code, Codex, Copilot and Cursor, in `plugins/context-report`, with two skills:
  `check-plugin` finds and fixes what is broken, and asks before it starts a hook; `plugin-report` makes or verifies a
  report. A separate `checker` agent with a fresh context does the checking, before a fix and after it.
- `context-report --version`.
- `check --run` says of each hook whether it ran, failed or is broken. A hook that starts and then crashes, for
  example for a missing library, is a warning with its last line of output and what the agent does meanwhile.
- `check --html FILE`: the result as one page, without scripts and without anything loaded from elsewhere.
- `check --github`: the same output as the action, from any GitHub Actions step.
- Marketplace files of Codex, Copilot and Cursor, next to Claude Code's; every one in a repository is read.
- Plugins in the open Agent Plugins format, for the three agents that load them, with Codex's own settings.
- New findings: a manifest path without `./` where the agent requires it, a `commands` entry that names a missing
  file, an MCP server without a way to reach it, `args` that is not a list, an unquoted plugin folder in a
  command, a `skill.md` that only some systems find, and a file over 10 MB.
- The date of the rules in the text, JSON and page, and a note when they are over 90 days old.

### Changed

- **`produce` and `verify --run-hooks` run the hooks in a copy**, no longer in the plugin itself.
- **Exit codes and JSON are documented** in `docs/cli.md`. In `check --json`, a hook's status can now be `ran` or
  `failed`; `passed` says whether the exit code is 0; a finding has the same fields everywhere.
- Reports differ from those of 0.2.0, so `verify` of one version does not accept those of another:
  - `conformance` also covers scripts that are missing or cannot be executed, so a false claim about them is
    noticed without running anything.
  - A folder is hashed with its files sorted by the bytes of their paths.
  - `cost.latency_ms` for several hooks is the distribution of each call's own sum, not a sum of percentiles.
  - Context tokens are counted by `approx-regex-v2`: letters are fixed ranges, so the count no longer depends on
    the Python version. Plain English text counts as before.
  - A report holds neither the folder it was made in nor the value of a variable, only its name.
- `efficacy` ends with exit code 2 when no model is named.

### Fixed

- **A guard that crashes on malformed input was reported as one that blocks the call.** Claude Code, Codex and
  Cursor go ahead after a crash unless the hook is set to block; only Copilot refuses. `would_allow` now follows
  each vendor's documentation, and the hook's own `onFailure` or `failClosed`.
- Claude Code: `agents` in a manifest may not name a folder. Codex: an MCP hook needs `server` and `tool`. Copilot:
  hooks on `preToolUse` are measured and sent their own fields, `SubagentStart` is known, and a refusal at the top
  level of the output counts.
- A hook on an event that does not exist was counted as one that can start.
- Whether a hook started is told from what the shell or interpreter itself says about that hook. A hook that prints
  "not found" and refuses is no longer called broken, one that lacks a program later on has failed, and one a
  shell cannot read is no longer said to have run.
- An answer with other words around it on the output is plain text to the agents, so such a guard lets the call
  through; it was reported as one that refuses.
- `verify` accepts an honest report about a broken hook that was timed more than once.
- Copilot hooks get the variables they set with `env`. Claude Code: a shell command that holds a user setting is a
  problem, as is a script without a `#!` line that is started directly.
- A missing script hidden by `|| true` is found, and `bun run FILE` and `deno run FILE` are judged.
- For a hooks file that two agents read, the fix no longer only says to rename an event, which would break the
  other agent: it also says how to give the second one a file of its own.
- Hooks are given the folders their agent gives them, such as `CLAUDE_PLUGIN_DATA`.
- Text in frontmatter that the agents accept, such as `argument-hint: [a] [b]`, is no longer a warning.
- `produce --target` refuses an agent it does not know.

### Security

Found by six independent reviews of 0.2.0 and of this version before its release:

- `verify` accepted a false report that asked for more than 1,000 runs, held a row twice, named a second subject,
  or called a plugin a hook, a skill or anything else. Each is now refused.
- A small file whose YAML stands for billions of items could use up the memory of whoever checked it.
- A name in a report could write lines of its own into the output of `verify`.
- A path in a plugin could end a check with an error that a GitHub runner obeys as a command.
- Hooks run by `check` or `verify` no longer see the files and variables by which a step changes later steps.
- The release is built with the build tools its lock file names.

### Docs

- A shorter README led by what a plugin author needs, new pictures, and a test that its sample output is what the
  tool prints. The recording of version 0.1.0 is no longer shown.
- The tests hold what each vendor's own page says of 29 small plugins, and compare with `claude plugin validate`
  where it is installed.

## [0.2.0] - 2026-12-22

### Added

- `context-report check [PATH]`: what is broken in a plugin, skill, instruction file or marketplace
  repository, with a fix for each, for every agent the plugin has a manifest for. Exits 1 on a
  problem (`--strict`: on a warning too); `--json` for scripts. It runs nothing unless `--run` is
  given, which starts every hook in a copy of the plugin.
- `verify --subject` recomputes every `re-derivable` row it can and exits 1 when one does not match,
  or was left out. Before, it checked only the schema and the digest, so an edited row passed.
  `--run-hooks` recomputes the rows that run the plugin's hooks too. A row that can be recomputed may
  not be called `claimed`, and a row's `conditions` and `reasoning` are compared as well. The output
  starts with what the report says it is about.
- The `conformance` row is measured for plugins and skills, against rules read from each vendor's
  documentation (`src/context_report/data/bundle-rules-v0.1.json`).
- Library: `check` and `recompute`.

### Changed

- `cost.context_tokens` counts what is in every session: of a skill, command or subagent, its name and
  description. The bodies loaded on use are in `values.onInvoke`, and both numbers per file in
  `values.perFile` (was `per_file`). Commands and subagents are now counted; hooks files, and folders
  the target does not load, no longer are. Numbers are not comparable with 0.1.0.
- The digest covers a `.git` folder below the top of the subject; only the repository's own is left out.
- `reachability` covers hooks on every event. Those outside the pre-tool event are read, not run.
- The `inputHash` of rows that run a hook no longer covers the folder the subject was checked out in,
  which made them impossible to recompute elsewhere. Hashes differ from 0.1.0.

### Fixed

- A hooks file or manifest that is not valid JSON makes the hook rows `Error`; it was reported as a
  plugin that declares no hooks.
- `produce --subject ./relative/path` no longer reports a sound hook as unreachable.
- Cursor starts a plugin's hooks in the plugin's own folder, so a relative path there no longer fails.
- Codex and Cursor plugins: the hooks file named in the manifest is read. Copilot plugins: hooks
  written with `bash`, and the older hooks file locations, are read.
- A hook with `args` is started directly, as Claude Code does, not through a shell: a path with a space
  is one word, and `$(...)` in an argument is text.
- A hook that prints bytes that are not UTF-8 no longer stops the run, and one that times out no longer
  leaves the processes it started behind.
- A Node or Ruby hook whose script is missing is reported as unreachable.
- An agent this version does not know gives `NotAvailable` rows, not a plugin without hooks.
- `values.wouldAllowAny` no longer counts the well-formed control case.
- The README quickstart's example hook uses the fields Claude Code reads.
- The project no longer describes its reports as signed: signing is left to the CI that makes them.

### Security

- Hardening of inputs a run or a producer reads from a manifest or a subject:
  - `openai-compatible` models: `baseUrl` must be https unless the host is loopback, `apiKeyEnv`
    must be named like a provider key (`..._KEY`), and the first request to a host that is not a
    default provider prints the host and variable name to stderr.
  - A plugin manifest's `hooks` path must resolve inside the plugin.
  - The reachability measurement removes only the scratch directory it created.
  - A subject holding a link that resolves outside it is refused, so the digest and the rows
    read the same bytes.
  - A regex grader is stopped after 5 s and the run ends with a clear error instead of hanging.

### CI

- `.github/workflows/render-demo.yml` renamed to `demo-gif.yml`: the `workflow_dispatch`
  trigger still renders and uploads the `demo-gif` artifact, and a new `push` trigger (on
  `docs/assets/demo.tape`, non-default branches only) renders and commits the regenerated GIF
  back to the branch, since `main` is protected with no bypass and cannot receive a workflow
  push directly.
- The `quickstart` job moved out of `ci.yml` into its own `.github/workflows/quickstart.yml`
  (`push`, `pull_request`). It still extracts and runs the README's fenced quickstart block via
  `tools/quickstart_block.py`, and now also regenerates `docs/quickstart.sh` from that block and
  fails if the committed copy has drifted, so the README stays the single source.

### Docs

- README: a rendered `produce`/`verify` demo GIF (`docs/assets/demo.tape`, reproducible via
  `.github/workflows/render-demo.yml`), a quickstart with real `report.json` rows verified in CI
  (`tools/quickstart_block.py`, `.github/workflows/ci.yml`'s `quickstart` job), and a Supported
  agents table.

### Added

- `openai-compatible` provider for `models[]` and `judge`: any server speaking the OpenAI
  chat-completions shape, hosted or local, with `baseUrl` and an optional `apiKeyEnv`; standard
  library only, no SDK.

### Changed

- `statement.validate()` now prefixes every schema error with its JSON-pointer-style path
  (`predicate/attributes/3/environmentSensitive: ...`), matching the convention `run/manifest.py`
  already used; a root-level error gets the stable `(root)` prefix instead of an empty one. A
  `const` mismatch also names the expected and offending values in the same line. The two
  `validate()` functions now share one formatter, `context_report.schema_errors`.

## [0.1.0] - 2026-09-06

First public release: the format, a reference producer and verifier, a run manifest for
paired-ablation measurement, and three measurements in the paper.

### Format

- Attestation predicate v0.1 (`spec/attestation/v0.1/schema.json`): an in-toto Statement whose
  rows carry `basis: re-derivable` (recomputes from the subject, with an `inputHash`) or
  `claimed`; results `PASSED`, `WARNED`, `FAILED`, `NotAvailable`, `Error`, `NotApplicable`; an
  applicability table per subject kind; a worked example.
- Run manifest v0.1 (`spec/run/v0.1/schema.json`): subjects, target agent, models, tasks, arms,
  judge and output directory for one measurement; tasks as JSON or as `claude plugin eval` case
  directories; the rule-id algorithm stated so other tools can name a rule.

### Commands

- `produce`: conformance, reachability (hooks discovered from the plugin itself), the fault rows
  (`scriptMissing`, `interpreterMissing`, `timeout`, `malformedOutput`), `cost.latency_ms` and
  `cost.context_tokens` with subject-relative file names.
- `verify`: schema validity and, with `--subject`, that every re-derivable row recomputes.
- `run`: every subject against every model over the tasks, one statement per pair; every run kept
  under `out/runs/<id>/` with `runs.json` and a side-by-side `SUMMARY.md`; `--resume` continues an
  interrupted run without re-spending recorded calls; `--dry-run` prints the call budget;
  `subjects[].workdir` puts the subject model in the right checkout.
- `judge`: re-grade recorded transcripts with another judge model, writing `.judged.json` siblings.
- `compare`: efficacy by model or subject; `--history` across runs; `--history --rules` per rule.
- `ingest-eval`: an `aggregate-result.json` from `claude plugin eval` as an efficacy row.
- Two model backends: `anthropic` (the API) and `claude-cli` (the local `claude` CLI, so one
  manifest compares `opus`, `sonnet` and `fable` under the account's own login). No model is
  hardcoded; every model comes from the manifest. Input tokens count the cached prefix.

### Library

- `context_report.__all__`: `validate`, `verify`, `produce_statement`, `load_manifest`, `run`,
  `resolve_run_dir`, `history_markdown`, `rule_history_markdown`, `render_table`,
  `render_history`; `py.typed` ships in the wheel. See `docs/library.md`.
- Published to PyPI via trusted publishing on a `v*` tag (`.github/workflows/release.yml`).

### Measurements (in `paper/`)

- chock's 88 plugin bundles across four target agents; 18 public Claude Code plugins; seven
  third-party instruction files and skills, three of them ablated on opus, sonnet and fable with a
  fixed judge. Every statement is committed and re-derives from the recorded commits.

### Known limits

- Fault rows for a live client (`timeout`, crash posture) are `NotAvailable`: v0.1 does not drive
  a client. Efficacy is always a `claimed` row. The tokenizer is an approximation. Coding agents
  only: Claude Code, Codex CLI, GitHub Copilot, Cursor.

[0.8.1]: https://github.com/open-coder-ai/context-report/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/open-coder-ai/context-report/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/open-coder-ai/context-report/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/open-coder-ai/context-report/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/open-coder-ai/context-report/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/open-coder-ai/context-report/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/open-coder-ai/context-report/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/open-coder-ai/context-report/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/open-coder-ai/context-report/releases/tag/v0.1.0
