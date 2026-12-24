"""What `check` found as one page to read or share: no script, nothing loaded from anywhere.

A plugin's own names are on it, so every text goes through `_text`, and the page's policy allows
nothing but its own style.
"""

from __future__ import annotations

import html
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import Any

from context_report import __version__, impact, safety
from context_report.produce.conformance import OLD_RULES_DAYS, rules_age, ruleset
from context_report.produce.findings import PROBLEM, Checked, Finding
from context_report.terminal import printable
from context_report.write import write_text

AGENTS = {
    "claude_code": "Claude Code",
    "codex_cli": "Codex",
    "copilot": "Copilot",
    "cursor": "Cursor",
}
#: status -> (word, look, what it means)
_MARKS = {
    "ran": ("Ran", "good", "It was started here with a test event, and it worked."),
    "starts": ("Can start", "good", "Its script is there and can be run. Nothing was run."),
    "failed": ("Failed", "bad", "It was started here, and it ended with an error."),
    "broken": ("Broken", "bad", "It cannot work as written."),
    "over": (
        "Over limit",
        "bad",
        "A limit you set is passed or can't be checked. It may still work.",
    ),
    "warning": ("Check", "warn", "It may not do what you expect."),
    "unknown": ("Can't tell", "", "This check could not judge it."),
}


def _data(name: str) -> str:
    return files("context_report.data").joinpath(name).read_text("utf-8")


def _text(raw: str) -> str:
    """Any text as HTML: markup shown, not obeyed; `code` between backticks set apart."""
    clean = html.escape(printable(raw))
    parts = clean.split("`")
    if len(parts) % 2 == 0:  # a backtick without a partner stays as it is
        return clean
    return "".join(f"<code>{p}</code>" if i % 2 else p for i, p in enumerate(parts))


def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def _row(mark: str, body: str, file: str = "") -> str:
    word, look, _ = _MARKS[mark]
    where = f'<span class="file">{html.escape(printable(file))}</span>' if file else ""
    return f'<li class="r"><span class="tag {look}">{word}</span><span>{body}</span>{where}</li>'


def _rows(items: list[str]) -> str:
    return f'<ul class="rows">{"".join(items)}</ul>'


def _finding(f: Finding) -> str:
    said = f'<span class="more said">{_text(f.detail)}</span>' if f.detail else ""
    fix = f'<span class="more"><b>Fix:</b> {_text(f.fix)}</span>'
    return _row(_mark(f), _text(f.message) + said + fix, f.path)


def _mark(f: Finding) -> str:
    if f.over_limit:
        return "over"
    return "broken" if f.severity == PROBLEM else "warning"


def _hook(hook_id: str, hook: dict[str, str]) -> str:
    event, _, index = hook_id.rpartition(":")
    name = f"<code>{html.escape(printable(event))}</code> hook {int(index) + 1}"
    return _row(hook["status"], f'{name}<span class="more">{_text(hook["detail"])}</span>')


def _agent(target: str) -> str:
    return AGENTS.get(target, target)


def _context(tokens: dict[str, Any], target: str) -> str:
    """The numbers of each moment that has any, how sure they are, and what stands behind them."""
    about = "At least about" if tokens["atLeast"] else "About"
    panes = [("In every session", about, impact.in_every_session(tokens))]
    panes.append(("Only when used", "About", tokens["onInvoke"]))
    if tokens["separate"]:
        panes.append(("In separate agents", "About", tokens["separate"]))
    shown = "".join(
        f'<div class="pane"><b>{title}</b><p>{word} {_count(n, "token")}</p>'
        f"<small>{impact.likely(n, target)}</small></div>"
        for title, word, n in panes
    )
    told = [*impact.details(tokens, target), impact.how(target)]
    lines = "".join(f"<li>{_text(d[:1].upper() + d[1:])}</li>" for d in told)
    return f'<div class="pair">{shown}</div><ul>{lines}</ul>'


def facts_left_out(looked: dict[str, Any]) -> str:
    """One line for the facts found and not listed: how many, and of which kinds. "" when none."""
    more = looked.get("more") or 0
    sentences = safety.rules()["sentences"]
    kinds = more if isinstance(more, dict) else {}
    total = sum(kinds.values()) if isinstance(more, dict) else more
    if not total:
        return ""
    each = "; ".join(f"{n:,} that: {sentences.get(k, k)}" for k, n in kinds.items() if n)
    said = f"{_count(total, 'more fact')} found and not listed here"
    return f"{said} ({each})" if each else said


def _can_do(looked: dict[str, Any]) -> str:
    out = ["<h4>What it can do on your computer</h4>"]
    out.append("<p>Read from its files; nothing was run.</p>")
    items = "".join(f"<li>{_text(line)}</li>" for line in safety.told(looked, 40))
    out.append(f"<ul>{items}</ul>" if items else "")
    if left_out := facts_left_out(looked):
        out.append(f"<p>{_text(left_out)}.</p>")
    if not looked["facts"]:
        out.append("<p>Nothing of the kinds looked for was seen.</p>")
    unseen = "".join(f"<li>{_text(n)}</li>" for n in looked["notLookedAt"])
    out.append(f"<p>Not looked at:</p><ul>{unseen}</ul>")
    return "".join(out)


def _checked(c: Checked, ident: str) -> str:
    """One artifact for one agent: what needs attention, each hook, and the context it takes."""
    body = [f'<p class="who">{html.escape(c.kind)} for {html.escape(_agent(c.target))}</p>']
    if c.findings:
        body.append("<h4>Needs your attention</h4>" + _rows([_finding(f) for f in c.findings]))
    else:
        body.append("<p>No problems found.</p>")
    if c.tokens:
        body.append("<h4>What it adds to the context</h4>" + _context(c.tokens, c.target))
    if c.hooks:
        body.append("<h4>Hooks</h4>" + _rows([_hook(i, h) for i, h in c.hooks.items()]))
    if c.safety:
        body.append(_can_do(c.safety))
    name = html.escape(printable(c.name))
    return f'<section class="sec" id="{ident}"><h3>{name}</h3>{"".join(body)}</section>'


def _listing(listing: list[Finding]) -> str:
    rows = _rows([_finding(f) for f in listing])
    return f'<section class="sec" id="listing"><h2>The marketplace file</h2>{rows}</section>'


def _next(checked: list[Checked], listing: list[Finding], *, ran: bool) -> str:
    out = []
    if listing or any(c.findings for c in checked):
        out.append("<p>Fix what is marked above, then run the check again.</p>")
    if not ran and any(c.hooks for c in checked):
        out.append(
            "<p>To see whether the hooks really run, add <code>--run</code>. That runs the "
            "plugin's own code on your computer, so do it only for code you trust.</p>"
        )
    return "".join(out) or "<p>Nothing.</p>"


def _unseen(checked: list[Checked], *, ran: bool) -> str:
    unknown = sum(h["status"] == "unknown" for c in checked for h in c.hooks.values())
    out = [f"{_count(unknown, 'hook')} could not be judged."] if unknown else []
    if any(c.hooks for c in checked):
        if ran:
            out.append("What a hook does and says at a real event: it was sent a small test event.")
        out.append("Whether the agent itself calls a hook.")
        out.append("Whether a hook's matcher picks the tools you mean.")
    if any(c.target == "codex_cli" and c.hooks for c in checked):
        out.append("Whether the hooks are trusted: Codex runs none until the user trusts them.")
    out.extend(dict.fromkeys(n for c in checked if c.tokens for n in c.tokens["notCounted"]))
    out.append("Anything about Windows.")
    return "<ul>" + "".join(f"<li>{_text(line)}</li>" for line in out) + "</ul>"


def _headline(checked: list[Checked], problems: int) -> str:
    if len(checked) == 1:
        kind, agent = checked[0].kind, _agent(checked[0].target)
        if problems:
            return f"{_count(problems, 'problem')} found in this {kind} for {agent}."
        return f"Nothing broken was found for {agent}."
    bad = sum(not c.ok for c in checked)
    if bad or problems:
        return f"{bad} of {_count(len(checked), 'check')} found something broken."
    return f"Nothing broken was found in {_count(len(checked), 'check')}."


def _sections(
    checked: list[Checked], listing: list[Finding], *, ran: bool
) -> list[tuple[str, str, int, str]]:
    """(id, title, how many findings, HTML) of every block; what needs fixing comes first."""
    out = []
    if listing:
        out.append(("listing", "The marketplace file", len(listing), _listing(listing)))
    one_agent = len({c.target for c in checked}) == 1
    for i, c in enumerate(sorted(checked, key=lambda c: (c.ok, not c.findings)), 1):
        title = c.name if one_agent else f"{c.name} for {_agent(c.target)}"
        out.append((f"c{i}", title, len(c.findings), _checked(c, f"c{i}")))
    for ident, title, body in (
        ("next", "Next", _next(checked, listing, ran=ran)),
        ("unseen", "What I could not see", _unseen(checked, ran=ran)),
    ):
        block = f'<section class="sec" id="{ident}"><h2>{title}</h2>{body}</section>'
        out.append((ident, title, 0, block))
    return out


def _contents(sections: list[tuple[str, str, int, str]]) -> str:
    out = []
    for n, (ident, title, count, _) in enumerate(sections, 1):
        tag = f'<span class="tag bad">{count}</span>' if count else ""
        shown = f'<span class="num">{n}</span><span>{html.escape(printable(title))}</span>{tag}'
        out.append(f'<li><a href="#{ident}">{shown}</a></li>')
    return "".join(out)


def _key(used: set[str]) -> str:
    """What each mark on this page means."""
    rows = "".join(
        f'<div><span class="tag {look}">{word}</span><p>{meaning}</p></div>'
        for mark, (word, look, meaning) in _MARKS.items()
        if mark in used
    )
    return f'<div class="key"><p class="label">What the marks mean</p>{rows}</div>' if rows else ""


def render(checked: list[Checked], listing: list[Finding], *, ran: bool, linked: str = "") -> str:
    """The page, for one artifact and one agent or for many."""
    findings = [*listing, *(f for c in checked for f in c.findings)]
    problems = sum(f.severity == PROBLEM for f in findings)
    warnings = len(findings) - problems
    verdict, look = "No problems found", "good"
    if findings:
        verdict, look = ("Broken", "bad") if problems else ("Check", "warn")
        if problems and all(f.over_limit for f in findings if f.severity == PROBLEM):
            verdict = "Over limit"
    used = {h["status"] for c in checked for h in c.hooks.values()}
    used |= {_mark(f) for f in findings}
    names = {c.name for c in checked}
    age = rules_age()
    sections = _sections(checked, listing, ran=ran)
    hooks = sum(len(c.hooks) for c in checked)
    counts = [_count(problems, "problem"), _count(warnings, "warning"), _count(hooks, "hook")]
    if len(checked) == 1 and (tokens := checked[0].tokens):
        about = "at least about " if tokens["atLeast"] else "about "
        start = _count(impact.in_every_session(tokens), "token")
        counts.append(f"{about}{start} in every session")
    ran_where = "The hooks were run in a copy of the plugin."
    return Template(_data("page.html")).substitute(
        style=_data("page.css"),
        name=html.escape(printable(names.pop() if len(names) == 1 else "marketplace")),
        verdict=verdict,
        look=look,
        headline=html.escape(_headline(checked, problems)),
        counts=" · ".join(counts),
        toc=_contents(sections),
        key=_key(used),
        sections="".join(block for *_, block in sections),
        did=(ran_where if ran else "Read from the files. Nothing was run.")
        + (f"</div><div>{_text(linked)}" if linked else ""),
        version=html.escape(__version__),
        rules=html.escape(ruleset()),
        old=f" They are {age} days old and may be out of date." if age > OLD_RULES_DAYS else "",
    )


def _is_page(text: str) -> bool:
    """A page `check --html` made, of this version or an earlier one."""
    return text.startswith("<!doctype html>") and '<span class="brand">context-report<' in text


def write(
    path: Path, checked: list[Checked], listing: list[Finding], *, ran: bool, linked: str = ""
) -> None:
    write_text(path, render(checked, listing, ran=ran, linked=linked), ours=_is_page)
