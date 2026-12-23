# Using context-report as a library

The commands are thin wrappers around these functions. `__all__` in `context_report/__init__.py` lists them all;
nothing else in the package is public.

| Function | What it does |
| :--- | :--- |
| `check(path, target=..., run=False)` | What is broken in one artifact for one agent, and what it adds to the context: `.findings`, `.hooks`, `.tokens`, `.ok` |
| `produce_statement(...)` | Makes a report. For a plugin or hook this runs its hooks |
| `validate(stmt)` | Schema errors; an empty list means the report is well-formed |
| `verify(stmt, subject_path=...)` | The same, and whether the report is about this artifact |
| `recompute(stmt, path, run_hooks=False)` | Works out every row again and compares |
| `load_manifest`, `run`, `resolve_run_dir`, `render_table`, `render_history`, `history_markdown`, `rule_history_markdown` | What the `run` and `compare` commands do |

## A catalog checking a report someone sends in

You have the report, a JSON file, and your own clone of the plugin it is about.

```python
import json
from pathlib import Path

from context_report import recompute, verify

stmt = json.loads(Path("submission.json").read_text(encoding="utf-8"))

result = verify(stmt, subject_path="clone/")
if not result.ok:
    raise SystemExit(f"rejected: {result.schema_errors or 'it is about another version'}")

# run_hooks=True runs the plugin's own code: do this in a container without secrets or network.
again = recompute(stmt, "clone/", run_hooks=True)
if not again.ok:
    wrong = [d.attribute for d in again.mismatches] + again.missing + again.relabelled
    raise SystemExit(f"rejected: {wrong + list(again.refused)}")
```

Every row of this report that can be worked out again is true. (`efficacy` cannot be: it is the sender's word.) That does not make the plugin a good one: each row states a fact, and
what you accept is your own rule. `again.diffs` holds each row as **you** measured it. Use those for anything
that depends on the machine, such as a hook's time; the times in the report are only the sender's word.

```python
LONGEST_MS = 500

for attribute, row in ((d.attribute, d.recomputed_row) for d in again.diffs):
    if attribute == "conformance" and row["result"] == "FAILED":
        raise SystemExit(f"rejected: {row['reasoning']}")
    if attribute == "cost.latency_ms" and "measurement" in row:  # absent when no hook was timed
        p95 = row["measurement"]["percentiles"]["95"]
        if p95 > LONGEST_MS:
            raise SystemExit(f"rejected: its hooks add {p95:.0f} ms to a tool call")
```

With `run_hooks=False` nothing runs, and `again.not_recomputed` names the rows that still rest on the sender's word.
`again.noted` names a row that was checked in an older way of counting.

## A plugin author's CI making one

```python
import json
from pathlib import Path

from context_report import produce_statement

stmt = produce_statement(
    subject=Path("my-plugin"),
    subject_kind="plugin",
    target="claude_code",
    producer_id="https://github.com/acme/my-plugin/.github/workflows/context-report.yml",
)
Path("context-report.json").write_text(json.dumps(stmt, indent=2), encoding="utf-8")
```

Write the report outside the plugin's own folder, or it changes the very files it is about. `produce_statement`
calls no model: its `efficacy` row says `NotAvailable` unless you pass one in as `efficacy_row`.
