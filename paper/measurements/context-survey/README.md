# What plugins add to an agent's context

**Is your plugin large, or about usual?** Run `context-report check ./my-plugin` and compare its `Context` line. Of 107
published plugins with text in them, half add at most 230 tokens to every session, and 9 in 10 at most 1,858.

These are the plugins of the four public repositories that the agents' vendors publish, at the commits of the
[check survey](../check-survey/README.md), read on 2026-12-23. Nothing of theirs was run. Each plugin is as published;
no author was contacted, and nothing here is a request to them.

Three numbers stand in each cell: half of the plugins with text are at or under the first, 9 in 10 at or under the
second, and the third is the largest.

| Collection | Plugins | With text | In every session | Its largest skill or command | All of them, when used |
| :--- | ---: | ---: | ---: | ---: | ---: |
| anthropics/claude-plugins-official | 55 | 29 | 148 / 1,704 / 2,203 | 2,790 / 8,991 / 26,132 | 3,304 / 28,085 / 47,058 |
| openai/plugins | 62 | 46 | 407 / 1,346 / 4,336 | 3,187 / 9,169 / 34,721 | 11,870 / 48,363 / 138,966 |
| cursor/plugins | 424 | 30 | 92 / 771 / 2,980 | 1,050 / 4,219 / 6,961 | 1,253 / 12,237 / 40,833 |
| github/copilot-plugins | 2 | 2 | 71 / 75 / 75 | 3,862 / 7,977 / 7,977 | 3,862 / 7,977 / 7,977 |
| **All**, counted as for Claude Code | 543 | 107 | 230 / 1,858 / 6,504 | 3,462 / 11,301 / 52,082 | 6,015 / 53,006 / 208,449 |

Each collection is counted for its own agent. The same text counts 1.5 times as much for Claude Code as for the others,
so the last line counts all of them as for Claude Code. To compare a plugin for another agent with it, multiply yours
by 1.5.

## What this count cannot see

- **MCP servers.** 440 of the 543 plugins bring one. Only the running server can say what its tools add, so nothing is
  counted for it. 436 plugins have no text at all, most of them because they are only a server. They are not in the
  numbers above: they would count as zero, and that is not what they cost.
- **Hooks.** 10 plugins have some, and none was started. What a hook says to the model is not counted.
- **What the skills make the agent read and run.** In real work that is often the larger part.
- **How Claude Code writes its list.** The plugin's name before each skill, and the tools of each agent, come on top:
  [15 to 43% more](../context-sample/README.md) in every session for three plugins. It is left out for every
  plugin here, but plugins with many agents miss more, so compare only roughly.
- **All plugins there are.** These are collections the vendors look after. Plugins from anyone else may differ.
- The numbers are estimates, and large is not bad: a big plugin may be worth what it costs.

## Reproduce

Clone each repository at its commit in `results.json`. Then, for each, with the version that becomes 0.5.1:

```bash
context-report check path/to/OWNER/NAME --json > NAME.json
```

`python summarize.py OWNER/NAME AGENT COMMIT NAME.json ...` makes `results.json` from these files. Without arguments it
prints the table above.
