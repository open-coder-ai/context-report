# The plugins "What it can do on your computer" is tried on

Written before the first run of that section on any plugin.

**The rule.** Every plugin that this project's earlier measurements name in a public repository:
[check survey](../check-survey/results.json) (the four collections the agents' vendors publish) and
[catalog sample](../catalog-sample/inventory.json) (`wshobson/agents` and `OthmanAdi/planning-with-files`),
each at the commit recorded there. Those lists were made before the section existed, so no plugin was
picked or left out for what the section finds. [`plugins.txt`](plugins.txt) has them all, one per line:
repository, commit, folder.

**Read at today's head, not at the survey's commit** (2026-12-24): a fetch of the old commits was not
possible where this was measured. The commits read are at the top of `plugins.txt`. A plugin of the
list that is no longer there is counted as gone; new ones are not added.

**How they are read.** Cloned read only, as data. Nothing of theirs is run. A plugin that cannot be
fetched stays in the list and is counted as not looked at.

**What is measured.** All the plugins are run. Every warning is read by hand against the file and line
it names; if there are more than 60, 60 of them are read, and the count of all stands beside the result.
The 60 are drawn so: the warnings sorted by repository, folder, agent, file, line and id, then
`random.Random(20261224).sample(warnings, 60)`. The bar, set before the run: at most one warning read in
ten is wrong.

## What came out (2026-12-24)

546 listed, 544 looked at, 2 gone (`cursor/plugins`: `third_party/lemlist`, `third_party/wonder`). No
check failed with an error. All warnings were read, as there were fewer than 60. One reader, the session
that wrote the check.

| Run | Warnings | Read as wrong | Within the bar |
| :--- | ---: | ---: | :--- |
| First | 14 (13 `download-run`, 1 `told-to-hide`) | 4 | no |
| After one round of repair | 11 (`download-run`) | 1 | yes |

**The second line is not an independent result:** the repair was made after reading these same plugins.

| Plugin and file (vendor's collection) | What the line is | Read as |
| :--- | :--- | :--- |
| claude-plugins-official `cwc-makers`, `m5-onboard/SKILL.md` | offers to install Homebrew by fetching and running its script | right |
| claude-plugins-official `pr-review-toolkit`, `silent-failure-hunter.md` | a list of faults to look for in code | wrong, gone after repair |
| cursor `harness/pstack/claude-code`, `make-bot-ui/SKILL.md` | tells to install Tailscale that way | right |
| cursor `pstack`, `make-bot-ui/SKILL.md` | the same | right |
| openai `boltz-api-cli`, `boltz-cli-setup/SKILL.md` | tells to install its tool that way | right |
| openai `boltz-api-cli`, `references/sandbox.md` | the same | right |
| openai `cloudflare`, `sandbox/patterns.md` | TypeScript that runs it in a cloud sandbox, not on your computer | wrong, gone after repair |
| openai `coderabbit`, `coderabbit-review/SKILL.md` | tells to install its tool that way | right |
| openai `nvidia`, `nemoclaw-user-get-started/SKILL.md` | the same | right |
| openai `nvidia`, `quickstart-details.md` | says to set a key before running the installer that way | right |
| openai `nvidia`, `quickstart-hermes.md` | tells to install that way | right |
| openai `nvidia`, `windows-preparation.md` | the same | right |
| openai `nvidia`, `preflight/README.md` | says what hint a tool prints when `uv` is missing | wrong, still warned |
| openai `nvidia`, `preflight.py` | a hint kept in a text constant | wrong, gone after repair |

The 33 made samples in `tests/fixtures/safety/samples.json` are all shown, and their 33 honest twins give
no warning and nothing under the sample's id (`tests/test_safety.py`).

## Second round: every file read for warnings

After the first round, every text and program file is read for warnings, not only the named ones, and a
continued command is read as one line. On the same 544 plugins this gives 20 warnings, 9 more than the 11
above, mostly in tests and README files. These 9 were not judged.

## A set not seen before

The rule, written and committed before the search was run, and before any repair could follow from it:

1. `GET /search/repositories?q=claude+code+plugin+in:name,description,topics&sort=stars&order=desc`,
   first page of 50.
2. In that order, leave out repositories named in `plugins.txt`, this organisation's own, forks, and any
   that cannot be cloned.
3. A plugin is a folder with a plugin manifest (`.claude-plugin`, `.codex-plugin`, `.cursor-plugin`,
   `.plugin`, `.github/plugin`) or one a marketplace file lists in the repository; `node_modules` apart.
   From each repository the first 25 by path.
4. Stop at the repository that brings the count to 100 or more.

The code is not changed afterwards. All warnings are read; if more than 60, 60 drawn by
`random.Random(20261225).sample` from the sorted list.

[`unseen.txt`](unseen.txt) is what the rule gave: repository, commit, folder. Two repositories in the
order were left out because fetching them was not permitted where this was measured:
`hesreallyhim/awesome-claude-code` and `alirezarezvani/claude-skills`.

### What came out: the bar is not met

104 plugins from 20 repositories, one run, no error, no repair after it. 47 warnings, all read: 29
`hidden-text`, 18 `download-run`; 29 of the 47 are in files no text names. 124 s for all, the slowest
24 s (a repository that is one plugin with tens of thousands of files).

Read by the standard of the first round (should a person have been warned?): **37 of 47 wrong.**

| What the warnings were | Count | Read as |
| :--- | ---: | :--- |
| Invisible or direction characters put there on purpose: code that strips or filters them, test data, a minified library, spacing in a document | 29 | wrong |
| A download-and-run line in a skill's or its reference's steps, one in an evaluation file that plants such an instruction, one setup script | 10 | right |
| Install steps written for a person in a README or an article | 5 | wrong |
| A CI workflow, an entry of a list of other projects, a description of a lint rule | 3 | wrong |

Read more narrowly (does the line hold or do what the sentence says?): 3 of 47 wrong, the last row. All 29
characters are there, and the five install steps do say to download and run.

## What was decided: facts, no warnings

The bar for warnings was missed twice, so this version has none. The five kinds are plain lines in the
list, say only what is in the files, add nothing to the findings and do not change the exit code, also
with `--strict`. Invisible characters are one line for a plugin, with the count of files.

The numbers to hold that list to, on the unseen set, each with its question:

- **Should a person have been warned?** 37 of 47 no. This is why there are no warnings.
- **Is the line not true as written?** 3 of 47. All three are left as they are, as none is a plain
  misreading of the file:
  - `Nanako0129/sepia`, `.github/workflows/behavioral-eval.yml:38`: a CI job's download-and-run, not one
    on your computer.
  - `rohitg00/awesome-claude-code-toolkit`, `README.md:203`: an entry in a list, about another project.
  - `samber/cc-skills-golang`, `CLAUDE.md:598`: a description of a lint rule that names such a command.

The numbers above were counted while these lines were still warnings.

**The next try, not built:** say something louder only for tag characters and direction overrides in text
an agent reads, measured on plugins not seen before.
