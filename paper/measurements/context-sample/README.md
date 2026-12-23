# What three plugins of our own add to the context

Three plugins of the same organisation, read and run with `context-report check --run` on 2026-12-23. They were chosen
because their authors know the right answers: one has a hook that must stay silent, one does most of its work in
separate agents, and one covers a whole development process.

In Claude Code, in tokens:

| Plugin, at its commit | In every session | From its hooks | When used, all parts | In separate agents | Files beside its skills, or named by them |
| :--- | ---: | ---: | ---: | ---: | ---: |
| [session-verdict](https://github.com/open-coder-ai/session-verdict/tree/e0f27b3cb13ad86595e978f93affe44a1228c9ff) | 0 | 0 of 1 hook | 4,622 | none | none |
| [code-manifest](https://github.com/open-coder-ai/code-manifest/tree/26cae76682b5fb63161baf08437cd52c774adea2) | 279 | no hooks | 3,445 | 3,734 in 2 agents | none |
| [engineering-loop](https://github.com/open-coder-ai/engineering-loop/tree/b2978b216842739c9118bb4ccfe7afc13d264615) | 2,668 | 0 of 3 hooks | 93,222 | 34,960 in 17 agents | 106,981 in 46 files |

## What it shows

- **session-verdict** costs nothing until someone uses it. Its one skill is hidden from the model, and its hook prints
  nothing, as it was written to.
- **code-manifest** keeps more text out of the session than it puts in: over half is for two agents with a context of
  their own. Version 0.4.0 of this tool added the two together.
- **engineering-loop** has eight skills over Claude Code's documented limit: when it shortens a long session, it promises
  to keep the first 5,000 tokens of a skill. The longest, `rules`, is about 13,400. Its authors report that in a real
  session on Windows, with Claude Code 2.1.355, all eight came back complete. So the end is not always lost, but nobody
  should count on it. One file beside `rules`, `gate-layers.md`, is about 55,600 tokens if an agent opens it.

## How good the numbers are

**Against real sessions.** In Claude Code, the input of the model grows after each tool result. We divided that growth by
this tool's count of words and marks, for each result of 6,000 characters or more:

| | Results | Half at most | 8 in 10 |
| :--- | ---: | ---: | :--- |
| One long session | 120 | 1.49 | 1.37 to 1.66 |
| Eight separate agents, each with a context of its own | 58 | 1.56 | 1.43 to 1.88 |
| Together | 178 | 1.51 | 1.38 to 1.75 |

That is where the factor of 1.5 for Claude comes from. It was one model and one project, and hardly any of the texts was
a skill. An older model may take fewer tokens.

**Against Claude Code's own estimate**, `claude plugin details` of version 2.1.357, for four plugins at the very same
version. It calls itself an estimate too and does not say how it counts, so this is a comparison and not the truth.

| In every session | This tool | Claude Code's estimate |
| :--- | ---: | ---: |
| engineering-loop 0.3.151 | 3,224 | 2,780 |
| claude-security 0.13.1 | 2,441 | 1,944 |
| frontend-design 1.1.1 | 68 | 80 |
| session-verdict 0.2.86 | 0 | 88 |

A text when it is used counts 9% more here than there (the middle of 54 parts).

The last line differs because Claude Code's documentation says that a skill with `disable-model-invocation` is not in
the context, and its command counts it all the same. In a real session with these plugins, the five such skills were
indeed not in the list the model gets.

**Against the list the model really gets.** Claude Code writes that list into its own session logs. We compared the one of
version 2.1.357 with the lines this tool counts for the first three plugins. All 34 agents are the same to the letter.
So are the 17 skills, as far as they go: Claude Code had cut 10 of them short, which it does when many skills are
installed. Then the number for every session is too high. Versions 2.1.354 to 2.1.356 write the list in the same form.
An agent that names no tools was not among them; how it is listed is our assumption.

Until 0.5 this tool counted the names and descriptions only. The same three plugins now come to 15 to 43% more.

`claude plugin details` calls every hook "harness-only — no model context cost". That is not always so. Anthropic's
own `explanatory-output-style` has nothing but a hook, which gives the model about 390 tokens at the start of every
session. `check --run` counts them.

## What it does not show

- The text a hook gives at a real event. Each was sent one small test event. The hooks of engineering-loop, for example,
  do speak when they refuse something.
- What the skills make the agent read and run. In real work that is often the larger part.
- How any of this changes the agent's work.

## Reproduce

Clone each repository at its commit, then:

```bash
context-report check --run --json path/to/the/repository
```

`--run` starts the plugin's hooks with your permissions. `results.json` has the numbers for every agent each plugin is
made for.
