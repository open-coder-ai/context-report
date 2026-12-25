"""`context-report check`: what is wrong with a plugin, skill or instruction file, and the fix.

It reads files and runs nothing, unless `--run` is given.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
from pathlib import Path
from typing import Any

from context_report import annotate, impact, page, safety, terminal
from context_report.handover import save_findings
from context_report.locate import (
    DEFAULT_TARGET,
    entries_of,
    entry_of,
    kind_of,
    manifest_targets,
    marketplace_of,
    targets_of,
)
from context_report.produce import added, discover, payloads, static
from context_report.produce.conformance import (
    OLD_RULES_DAYS,
    entry_findings,
    never_runs,
    rules_age,
    ruleset,
)
from context_report.produce.conformance import findings as structure_findings
from context_report.produce.cost import context_tokens_row
from context_report.produce.findings import PROBLEM, Checked, Finding, problem, warning
from context_report.produce.parts import (
    SKILL,
    Part,
    beside,
    mcp_list,
    out_of_reach,
    parts_of,
    plugin_name,
    uncounted,
)
from context_report.produce.paths import file_inside, inside
from context_report.produce.reachability import (
    Attempt,
    HookError,
    run_attempts,
    start_folders,
)
from context_report.produce.run import parse_env
from context_report.produce.workdir import hook_environ, scoped_environ, workdir
from context_report.terminal import emit, printable
from context_report.write import link_in

_FOLDER = {
    "root": "the plugin's folder",
    "nested": "a folder inside the plugin",
    "parent": "the folder above the plugin",
    "outside": "an unrelated folder",
}
#: What `--run` can say of a hook, besides broken and unknown.
RAN, FAILED = "ran", "failed"


def _last_line(text: str) -> str:
    """What an interpreter said last, which is where it names the error."""
    return next((ln.strip() for ln in reversed(text.splitlines()) if ln.strip()), "")


def _meanwhile(hook: discover.Hook, target: str, exit_code: int) -> str:
    """What the agent does as long as this hook fails."""
    if hook.event not in payloads.pre_tool_events(target):
        return "an agent treats this as a hook that failed"
    blocks = payloads.blocks_on_failure(target, hook.handler)
    if payloads.lets_through(target, exit_code, "", blocks_on_failure=blocks):
        return f"until it works, {target} goes ahead as if it had allowed the call"
    return f"until it works, {target} refuses every call it is asked about"


def _said(
    hook: discover.Hook, target: str, runs: list[Attempt]
) -> tuple[int | None, Finding | None]:
    """The most tokens a run of this hook put in the context, and text of it that is lost."""
    ends = dict.fromkeys((r.exit_code, r.stdout, r.stderr) for r in runs)  # each answer once
    put = [added.added(target, hook, *end) for end in ends]
    most = max(put, key=lambda a: -1 if a.tokens is None else a.tokens)
    label = f"{hook.event} hook {hook.index + 1}"
    if any(a.cut for a in put):
        cut = next(a.cut for a in put if a.cut)
        fix = "print less, or write the rest to a file and name that file in the text"
        return most.tokens, warning(hook.source, f"{label} printed {cut}", fix)
    if any(a.lost for a in put):
        text = f"{label} prints text for the model in a form {target} does not read, so it is lost"
        return most.tokens, warning(hook.source, text, added.right_form(target, hook.event))
    return most.tokens, None


def _run_one(
    hook: discover.Hook, plugin: Path, target: str
) -> tuple[dict[str, str], Finding | None, int | None]:
    """Start one hook from every folder its agent may start it in, and say how it went.

    Last comes how many tokens it put in the context, None when no run can tell.
    """
    if payloads.shape(target, hook.event):
        payload, _ = payloads.pre_tool_payload(target, "true", cwd=str(plugin), event=hook.event)
    else:
        payload = payloads.event_payload(target, hook.event, cwd=str(plugin))
        payload.update(added.sample(target, hook))
    folders = start_folders(target, hook.event)
    label = f"{hook.event} hook {hook.index + 1}"
    try:
        with hook_environ(hook):
            runs = run_attempts(
                hook.command, plugin, payload=payload, folders=folders, argv=hook.argv
            )
    except HookError:
        why = "it did not finish in 10 seconds or could not be run"
        found = warning(hook.source, f"{label}: {why}", "run it by hand to see what it waits for")
        return {"status": static.UNKNOWN, "detail": why}, found, None
    lost = [r for r in runs if not r.started]
    if lost:
        where = "any folder" if len(lost) == len(folders) else _FOLDER[lost[0].folder]
        said = next(iter(lost[0].stderr.splitlines()), "")
        detail = f"it does not start from {where}" + (f" ({said})" if said else "")
        var = (discover.layout(target) or {}).get("root_var", "PLUGIN_ROOT")
        fix = f"name its script through ${{{var}}} and check that the script is in the plugin"
        if lost[0].missing and "/" not in lost[0].missing and len(lost) == len(folders):
            fix = f"install `{lost[0].missing}`, or bring it with the plugin"
        found = problem(hook.source, f"{label} can't start: {detail}", fix)
        return {"status": static.BROKEN, "detail": detail}, found, None
    failed = next(
        (
            r
            for r in runs
            if r.fault
            or (
                r.exit_code not in (0, payloads.REFUSES)
                and not added.answered(target, hook, r.stdout)
            )
        ),
        None,
    )
    if failed:
        said = _last_line(failed.stderr)
        detail = f"it started, then ended with exit code {failed.exit_code}" + f": {said}" * bool(
            said
        )
        fix = "run it by hand with the same input; " + _meanwhile(hook, target, failed.exit_code)
        found = warning(hook.source, f"{label} failed: {detail}", fix)
        return {"status": FAILED, "detail": detail}, found, None
    tokens, lost = _said(hook, target, runs)
    ran = {"status": RAN, "detail": "it ran, whichever folder it was started from"}
    return ran, lost, tokens


def _check_hooks(
    hooks: list[discover.Hook], plugin: Path, target: str, *, run: bool, env: dict[str, str]
) -> tuple[dict[str, dict[str, str]], list[Finding], dict[str, int]]:
    """Each hook's status, what running it found, and the tokens each that ran put in the context.

    What reading it finds is in `findings`.
    """
    statuses: dict[str, dict[str, str]] = {}
    for h in hooks:
        read = static.resolve(h, plugin, target)
        statuses[h.hook_id] = {"status": read.status, "detail": read.detail}
        never = never_runs(h.event, target)
        if never or (never is None and read.status != static.BROKEN):
            detail = f"`{h.event}` is not an event {target} is known to have"
            status = static.BROKEN if never else static.UNKNOWN
            statuses[h.hook_id] = {"status": status, "detail": detail}
    setting = discover.user_setting(target)
    unbroken = [
        h
        for h in hooks
        if statuses[h.hook_id]["status"] != static.BROKEN and setting not in h.command
    ]
    found: list[Finding] = []
    put: dict[str, int] = {}
    while run and unbroken:
        with workdir(plugin, target) as work, scoped_environ({**work.variables, **env}):
            while unbroken and work.plugin.is_dir():  # a hook may remove it: then a new copy
                h = unbroken.pop(0)
                statuses[h.hook_id], finding, tokens = _run_one(h, work.plugin, target)
                if finding:
                    found.append(finding)
                if tokens is not None:
                    put[h.hook_id] = tokens
    return statuses, found, put


#: Its script is named from the plugin's folder, or from a project: neither is known here.
ALONE = "whether it starts can only be told where it is installed: check the plugin it belongs to"


_ENTRY_PARTS = ("skills", "commands", "agents")


def _entry(path: Path, target: str, given: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    """The marketplace entry of this plugin, and its listing as a path from the plugin's folder."""
    found = entry_of(path, target)
    if not found:
        return {}, ""
    listed_as, listing = found
    own = path.resolve()
    for root in [own, *own.parents]:
        if os.path.isfile(root / listing):
            listing = Path(os.path.relpath(root / listing, own)).as_posix()
            break
    return given or listed_as, listing


def _after(declared: list[discover.Hook], doc: discover.HooksDoc) -> list[discover.Hook]:
    """The hooks of a marketplace entry, numbered on from the plugin's own of the same event."""
    more = discover.hooks_in(discover.Bundle(None, None, (doc,), ()))
    return [
        dataclasses.replace(h, index=h.index + sum(d.event == h.event for d in declared))
        for h in more
    ]


def _only_listed(path: Path, parts: list[Part], listed: Any) -> list[Part]:
    """The parts without the skills this entry does not list. Its list replaces the folder's own
    skills where several plugins share the folder."""
    items = [listed] if isinstance(listed, str) else listed
    wanted = [inside(path, i) for i in items if isinstance(i, str)] if items else []
    return [
        p
        for p in parts
        if p.kind != SKILL or any(w and p.path.resolve().is_relative_to(w) for w in wanted)
    ]


def check(  # noqa: PLR0913 -- keyword-only; the CLI's own flags
    path: str | Path,
    *,
    kind: str | None = None,
    target: str | None = None,
    run: bool = False,
    env: dict[str, str] | None = None,
    listed: bool = False,
    limits: impact.Limits | None = None,
    entry: dict[str, Any] | None = None,
) -> Checked:
    """Check one artifact for one agent. Runs the plugin's own hooks only when `run` is true.

    `listed` is a plugin named by a marketplace, whose entry may stand in for a manifest. What is
    more than `limits` allows is a problem. `entry` picks the one marketplace entry to check, for
    a folder that several list as plugins of their own.
    """
    path = Path(path)
    if path.name == "SKILL.md" and kind in (None, "skill"):
        kind, path = "skill", path.parent
    kind = kind or kind_of(path)
    target = target or (targets_of(path)[0] if kind == "plugin" else DEFAULT_TARGET)
    found = structure_findings(path, kind, target, listed=listed)
    hooks: dict[str, dict[str, str]] = {}
    manifest, declared, others, put = None, [], [], {}
    if kind == "plugin":
        bundle = discover.read_bundle(path, target)
        manifest, declared = bundle.manifest, discover.hooks_in(bundle)
        others = discover.not_commands(bundle, target)
        listed_as, listing = _entry(path, target, entry)
        if entry:  # its own name and parts stand where a manifest would
            manifest = {k: entry[k] for k in ("name", *_ENTRY_PARTS) if k in entry}
        if isinstance(listed_as.get("hooks"), dict):
            doc = discover.HooksDoc(listing, {"hooks": listed_as["hooks"]}, inline=True)
            found.extend(entry_findings(path, doc, target))
            declared = declared + _after(declared, doc)
        hooks, hook_findings, put = _check_hooks(declared, path, target, run=run, env=env or {})
        found.extend(hook_findings)
    for h in discover.lone_hooks(path, kind, target):
        hooks[h.hook_id] = {"status": static.UNKNOWN, "detail": ALONE}
    parts = parts_of(path, kind, target, manifest)
    if entry and "skills" in entry:
        parts = _only_listed(path, parts, entry["skills"])
    more = beside(path, parts)
    row = context_tokens_row(
        [*parts, *more.parts], root=path, target=target, plugin=plugin_name(manifest)
    )
    if kind == "instruction-file" and not row.measurement:
        found.append(problem(path.name, "can't be read as UTF-8 text", "save it as UTF-8"))
    alive = [h for h in declared if hooks[h.hook_id]["status"] != static.BROKEN]
    left_out = [*uncounted(path, kind, target, manifest), *more.left_out]
    tokens = impact.summary(
        row, target, left_out, hooks=alive, others=others, added=put if run else None
    )
    if limits:
        if tokens:
            tokens["limits"] = dataclasses.asdict(limits)
        unheard = {"others": others, "ran": run, "stopped": more.stopped}
        unheard["mcp"] = mcp_list(path, target, manifest) or ""
        unheard["away"] = out_of_reach(path, target, manifest) if path.is_dir() else []
        found.extend(impact.over(limits, row, tokens or impact.NOTHING, target, alive, **unheard))
    looked = safety.look(path, kind, target, [*parts, *more.parts], manifest)
    found.sort(key=lambda f: f.severity != PROBLEM)  # problems first, otherwise in file order
    folder = str(path if path.is_dir() else path.parent)
    name = plugin_name(entry) or path.resolve().name
    return Checked(name, kind, target, found, hooks, tokens, folder, looked)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


#: The words for each status, in the order they are told.
HOOK_WORDS = {
    RAN: "ran",
    static.STARTS: "can start",
    FAILED: "failed",
    static.BROKEN: "broken",
    static.UNKNOWN: "can't be judged by reading",
}


def _hooks_line(hooks: dict[str, dict[str, str]], *, ran: bool, startable: bool) -> str:
    tally = {s: sum(h["status"] == s for h in hooks.values()) for s in HOOK_WORDS}
    always = (RAN if ran else static.STARTS, static.BROKEN)
    words = {**HOOK_WORDS, static.UNKNOWN: "could not be judged"} if ran else HOOK_WORDS
    parts = [f"{n} {words[s]}" for s, n in tally.items() if n or s in always]
    if tally[static.UNKNOWN] and not ran and startable:
        parts[-1] += " (add --run to start them)"
    return f"  Hooks    {len(hooks)} found: " + ", ".join(parts)


#: The most lines of one kind the terminal shows; `--json` has them all.
_MOST_SHOWN = 4


def _can_do(looked: dict[str, Any]) -> list[str]:
    lines = ["", "  What it can do on your computer (read from its files; nothing was run)"]
    lines.extend(f"    {printable(line)}" for line in safety.told(looked, _MOST_SHOWN))
    if left_out := page.facts_left_out(looked):
        lines.append(f"    {printable(left_out)}")
    if not looked["facts"]:
        lines.append("    nothing of the kinds looked for was seen")
    lines.extend(
        f"    {printable(n) if n.startswith('only partly') else f'not looked at: {printable(n)}'}"
        for n in looked["notLookedAt"]
    )
    lines.append("")
    return lines


def _render(c: Checked, *, ran: bool) -> str:
    lines = [f"{printable(c.name)}: {c.kind} for {c.target}", ""]
    for f in c.findings:
        lines.append(f"  {f.severity.upper():8} {printable(f.path)}: {printable(f.message)}")
        if f.detail:
            lines.append(f"  {'':8} {printable(f.detail)}")
        lines.append(f"  {'':8} fix: {printable(f.fix)}")
    if c.findings:
        lines.append("")
    if c.tokens:
        lines.append(f"  Context  {impact.headline(c.tokens)}")
        lines.extend(f"  {'':8} {printable(d)}" for d in impact.details(c.tokens, c.target))
        lines.extend(f"  {'':8} not counted: {n}" for n in c.tokens["notCounted"])
    if c.hooks:
        lines.append(_hooks_line(c.hooks, ran=ran, startable=c.kind == "plugin"))
        lines.extend(
            f"  {'':8} {printable(hook_id)}: {printable(h['detail'])}"
            for hook_id, h in c.hooks.items()
            if h["status"] == static.UNKNOWN
        )
    if c.safety:
        lines.extend(_can_do(c.safety))
    problems = sum(f.severity == PROBLEM for f in c.findings)
    warnings = len(c.findings) - problems
    lines.append(f"  Result   {_count(problems, 'problem')}, {_count(warnings, 'warning')}")
    return terminal.lines(lines) + "\n"


def _tokens(text: str) -> int:
    """A limit: a whole number of tokens, 0 to allow none."""
    if not (text.isascii() and text.isdigit()):
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of tokens, such as 4200")
    return int(text)


def add_check_parser(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "check",
        help="find what is broken in a plugin, skill or instruction file, and how to fix it",
        description="Find what is broken and how to fix it. Reads files and runs nothing, unless "
        "--run is given. Exits 1 when it finds a problem.",
    )
    p.add_argument("path", nargs="?", default=".", help="the artifact, or a marketplace repository")
    p.add_argument("--kind", choices=("plugin", "skill", "instruction-file", "subagent"))
    p.add_argument(
        "--target",
        action="append",
        choices=discover.targets(),
        help="agent to check for; repeatable (default: every agent the plugin has a manifest for)",
    )
    p.add_argument(
        "--run",
        action="store_true",
        help="also start every hook, in a copy of the plugin. This runs the plugin's own code with "
        "your permissions; it is not a sandbox",
    )
    p.add_argument("--env", action="append", default=[], metavar="VAR=VALUE", help="used by --run")
    p.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    p.add_argument(
        "--max-skill",
        type=_tokens,
        metavar="TOKENS",
        help="a skill or command that takes more than this when it is used is a problem",
    )
    p.add_argument(
        "--max-session",
        type=_tokens,
        metavar="TOKENS",
        help="more than this in every session is a problem; with --run what hooks add there counts",
    )
    p.add_argument(
        "--html", metavar="FILE", help="also write the result as a page to read or share"
    )
    p.add_argument(
        "--into",
        metavar="FOLDER",
        help="for the check-plugin skill's checker: also save what was found in a folder that "
        "`handover` made for this plugin",
    )
    form = p.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", dest="as_json", help="print it as JSON")
    form.add_argument(
        "--github",
        action="store_true",
        help="for a GitHub Actions step: also show each finding on its file and in the run summary",
    )


def _check_all(args: argparse.Namespace) -> tuple[list[Checked], list[Finding]]:
    root = Path(args.path)
    if not root.exists():
        raise FileNotFoundError(f"{args.path} does not exist")
    env = parse_env(args.env)
    limits = impact.Limits(args.max_skill, args.max_session)
    market = None if args.kind else marketplace_of(root)
    plugins = dict(market.plugins) if market else {}
    own = market is None or bool(discover.manifests_in(root)) or _has_parts(root)
    listed_root = plugins.pop(root.resolve(), None)
    paths = [*([root] if own or listed_root else []), *plugins]
    out = []
    for path in paths:
        whole_skill = path.name == "SKILL.md"
        kind = args.kind or (
            "skill" if whole_skill else kind_of(path) if path == root else "plugin"
        )
        named = plugins.get(path) or listed_root or []
        targets = args.target or [DEFAULT_TARGET]
        if kind == "plugin" and not args.target:
            targets = manifest_targets(path) or named or [DEFAULT_TARGET]
        listed = bool(named)
        out.extend(
            check(
                path,
                kind=kind,
                target=t,
                run=args.run,
                env=env,
                listed=listed,
                limits=limits,
                entry=entry,
            )
            for t in targets
            for entry in _apart(root, path, kind, t)
        )
    problems = market.problems if market else []
    if not out and not problems:
        raise ValueError(f"{args.path} is a marketplace that keeps no plugin in this repository")
    return out, problems


def _apart(root: Path, path: Path, kind: str, target: str) -> list[dict[str, Any] | None]:
    """The entries to check one by one: those that make plugins of their own out of one folder
    without a manifest. Otherwise the folder is checked once."""
    if kind != "plugin" or discover.manifests_in(path):
        return [None]
    entries = entries_of(root, path, target)
    own = any(k in e for e in entries for k in _ENTRY_PARTS)
    return [*entries] if len(entries) > 1 and own else [None]


def _has_parts(root: Path) -> bool:
    """A marketplace's own folder may be a plugin without a manifest; its files say so."""
    skills = inside(root, "skills")  # a link out of the repository is not listed
    has_skill = skills is not None and any(skills.glob("*/SKILL.md"))
    return has_skill or file_inside(root, "hooks/hooks.json") is not None


@dataclasses.dataclass(frozen=True)
class Link:
    """The path to be checked is a link, or goes through one, and what was read is elsewhere."""

    path: str
    to: str
    #: Whether what is read lies outside this folder, given by a GitHub runner.
    leaves_workspace: bool = False

    @property
    def said(self) -> str:
        return f"{self.path} is a link to {self.to}: that is what was checked"


def _relative(path: str | Path) -> str:
    """As short as the person typed it, and no home folder on a page that is shared."""
    try:
        return Path(os.path.relpath(path)).as_posix()
    except ValueError:  # another drive on Windows
        return str(path)


def _linked(path: str, *, workspace: str | None) -> Link | None:
    if link_in(path, leaving=False) is None:
        return None
    real = Path(os.path.realpath(path))
    away = bool(workspace) and not real.is_relative_to(os.path.realpath(workspace))
    return Link(Path(path).as_posix(), _relative(real), away)


def _refuse(linked: Link) -> None:
    raise ValueError(f"{linked.path} is a link to {linked.to}, outside the workspace: not checked")


def _document(checked: list[Checked], listing: list[Finding], *, passed: bool) -> dict[str, Any]:
    """`--json`: `passed` is what the exit code says; each `ok` means no problem in that one."""
    return {
        "passed": passed,
        "rules": ruleset(),
        "marketplace": [dataclasses.asdict(f) for f in listing],
        "checked": [{**dataclasses.asdict(c), "ok": c.ok} for c in checked],
    }


def _text(checked: list[Checked], listing: list[Finding], *, ran: bool) -> str:
    parts = [
        terminal.lines((f"{f.severity.upper()} {f.path}: {f.message}", f"  fix: {f.fix}")) + "\n"
        for f in listing
    ]
    parts.extend(_render(c, ran=ran) for c in checked)
    if checked:
        agents = ", ".join(dict.fromkeys(c.target for c in checked))
        parts.append(f"Checked for: {agents}\n")
    counted = dict.fromkeys(c.target for c in checked if c.tokens)
    if counted:
        parts.append("".join(f"{impact.how(t)}\n" for t in counted))
    age = rules_age()
    if age > OLD_RULES_DAYS:
        parts.append(
            f"The rules were read from the agents' documentation {age} days ago and may be out of "
            "date: update context-report\n"
        )
    return "\n".join(parts).rstrip("\n")


def _wrote(
    args: argparse.Namespace,
    checked: list[Checked],
    listing: list[Finding],
    linked: str,
    doc: dict[str, Any],
) -> bool:
    """Write what `--html` and `--into` ask for; say why when one can't be written."""
    try:
        if args.html:
            page.write(Path(args.html), checked, listing, ran=args.run, linked=linked)
        if args.into:
            save_findings(args.into, args.path, doc)
    except OSError as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)  # noqa: T201
        return False
    return True


def run_check(args: argparse.Namespace) -> int:
    try:
        # In the Action, what is checked has to be in the workspace the job checked out.
        workspace = os.environ.get("GITHUB_WORKSPACE") if args.github else None
        linked = _linked(args.path, workspace=workspace)
        if linked and linked.leaves_workspace:
            _refuse(linked)
        checked, listing = _check_all(args)
    except (OSError, ValueError) as exc:
        if args.github:  # only this: a line of its own could hold a command for the runner
            annotate.show_error(str(exc))
        else:
            print(f"error: {printable(str(exc))}", file=sys.stderr)  # noqa: T201
        return 2
    failed = bool(listing) or any(not c.ok or (args.strict and c.findings) for c in checked)
    doc = _document(checked, listing, passed=not failed)
    if linked:
        doc["link"] = {"path": linked.path, "to": linked.to}
    if not _wrote(args, checked, listing, linked.said if linked else "", doc):
        return 2
    if args.as_json:
        print(terminal.as_json(doc))  # noqa: T201
        return 1 if failed else 0
    text = _text(checked, listing, ran=args.run)
    if linked:
        text = terminal.lines([linked.said, ""]) + "\n" + text
    if args.github:
        placed = [annotate.Placed(Path(args.path), f) for f in listing]
        placed.extend(annotate.Placed(Path(c.folder), f) for c in checked for f in c.findings)
        annotate.show(text, placed, os.environ)
    else:
        emit(text)
    return 1 if failed else 0
