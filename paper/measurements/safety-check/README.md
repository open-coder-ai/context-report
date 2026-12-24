# The plugins "What it can do on your computer" is tried on

Written before the first run of that section on any plugin.

**The rule.** Every plugin that this project's earlier measurements name in a public repository:
[check survey](../check-survey/results.json) (the four collections the agents' vendors publish) and
[catalog sample](../catalog-sample/inventory.json) (`wshobson/agents` and `OthmanAdi/planning-with-files`),
each at the commit recorded there. Those lists were made before the section existed, so no plugin was
picked or left out for what the section finds. [`plugins.txt`](plugins.txt) has them all, one per line:
repository, commit, folder.

**How they are read.** Cloned read only, as data. Nothing of theirs is run. A plugin that cannot be
fetched stays in the list and is counted as not looked at.

**What is measured.** Every warning is read by hand against the file and line it names. The bar, set
before the run: at most one warning in ten is wrong.
