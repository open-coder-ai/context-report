# What `check` finds in the vendors' own plugin collections

Every plugin kept in the four public repositories that the agents' vendors publish, read with
`context-report check` on 2026-12-22. Nothing of theirs was run. Each plugin is as published; no author was
contacted, and nothing here is a request to them.

| Repository, at its commit | Plugins | With hooks | Hooks | With a problem | Only a warning |
| :--- | ---: | ---: | ---: | ---: | ---: |
| [anthropics/claude-plugins-official](https://github.com/anthropics/claude-plugins-official/tree/c9308d8f85c0dd11919e9c9620743e5246980241) | 55 | 7 | 31 | 0 | 0 |
| [openai/plugins](https://github.com/openai/plugins/tree/84267b5457bcc380c35113b68caf6599099c31b5) | 62 | 0 | 0 | 0 | 0 |
| [cursor/plugins](https://github.com/cursor/plugins/tree/559923e0c8236ab1ca43d0ccf56a634248053548) | 424 | 3 | 7 | 1 | 2 |
| [github/copilot-plugins](https://github.com/github/copilot-plugins/tree/b0216dbc8f6f7ac1cfce85e925dfa5d5e423876a) | 2 | 0 | 0 | 0 | 0 |
| **All** | **543** | **10** | **38** | **1** | **2** |

The one problem: the `stop` hook of Cursor's `ralph-loop` names its script by a relative path, and Cursor starts
that event in the folder of the session, not of the plugin. The two warnings are a plugin folder without quotes in a
command, and a skill whose YAML block can't be read.

## What this says, and what it does not

- **Plugins that a vendor publishes itself are nearly free of what `check` looks for.** Few of them have hooks at all:
  10 of 543. Whoever wants to find broken plugins has to look elsewhere.
- It is also a test of the tool: 543 plugins of others, and no false alarm that we know of.
- It is not a sample of all plugins. These are the vendors' own collections, looked after by the vendors. It says
  nothing about plugins from anyone else, or about plugins before they are published, which is when an author would run
  `check`.
- Plugins that a collection only links to, in another repository, are not counted.
- "No problem" means only that nothing `check` looks for was broken. Nobody saw whether the plugins work.

## Reproduce

Clone each repository at the commit in the table, then:

```bash
context-report check path/to/the/repository --json
```

`results.json` has every plugin, its hooks and what was found, under the rules named in its first line. A later version
of the tool has other rules and may find something else. Made with the code that becomes 0.4.0.
