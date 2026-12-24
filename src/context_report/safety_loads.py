"""Everything a client starts or loads from a plugin: each is read, or said not to have been.

Which things those are is recorded per client in `data/safety.json` under `loads`.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from context_report import safety_reader as why
from context_report.frontmatter import split_loosely
from context_report.locate import entry_of
from context_report.produce import discover
from context_report.produce.parts import AGENT, COMMAND, SKILL, Part, mcp_list
from context_report.produce.paths import file_inside, files_below, inside
from context_report.safety_follow import run_by
from context_report.safety_reader import MAX_WALKED, Reader, line_of
from context_report.safety_scan import Seen, fence_after, open_shell, pieces, rules, scan
from context_report.safety_words import runs, short, when

_SHOWN = 120
_FEW = 3  #: up to so many tools are named in a line
_MAX_SERVERS = 500
_TOOL_RULE = re.compile(r"([A-Za-z_*][\w.*:-]{0,100})(?:\(([^)]{0,500})\))?")
_IN_TEXT = re.compile(r"(?:^|\s)!`([^`\n]{1,2000})`")
_FIELDS = ("command", "bash", "exec", "powershell", "commandWindows")
AGENT_PARTS = ("agents", "com.github.copilot/agents")
_WINDOWS_RUNS = (".exe", ".cmd", ".bat", ".ps1", ".com")


class Loads:
    """What one plugin declares for one client, read into `seen`."""

    def __init__(
        self, seen: Seen, reader: Reader, target: str, manifest: Any, *, plugin: bool
    ) -> None:
        self.seen, self.reader, self.target = seen, reader, target
        #: what the client does with a plugin, recorded from its vendor
        loads = rules()["loads"]
        self.client: dict[str, Any] = loads.get(target) or loads["claude_code"]
        self.named_in: list[tuple[str, str]] = []  # texts that may name programs
        self.named_new: list[tuple[str, str]] = []  # the same, of sources not read before
        self.run_files: list[str] = []  # files run, whatever they are called
        self.bin: list[str] = []  # the commands of bin/, by file
        self.manifest = manifest if isinstance(manifest, dict) else {}
        self.plugin = plugin
        found = entry_of(reader.root, target) if plugin else None
        self.listing = found[1] if found else ""
        self.entry = self._applied(found[0] if found else {})

    def _applied(self, entry: dict[str, Any]) -> dict[str, Any]:
        """The fields of the marketplace entry that the client adds to this plugin."""
        if not self.manifest:
            return entry
        return {k: v for k, v in entry.items() if k in self.client["entry"]}

    def declared(self, field: str) -> list[tuple[Any, str]]:
        """Each value of a field, from the manifest and the marketplace entry, with its file."""
        given: list[tuple[Any, str]] = []
        layouts = (discover.layout(self.target) or {}).get("manifests", ())
        own = next((m for m in layouts if file_inside(self.reader.root, m)), "plugin.json")
        for body, source in ((self.manifest, own), (self.entry, self.listing)):
            beside = body.get("experimental")
            values = [body.get(field), beside.get(field) if isinstance(beside, dict) else None]
            for value in values:
                if value is not None:
                    items = value if isinstance(value, list) else [value]
                    given += [(item, source) for item in items]
        return given

    def read(self) -> None:
        self._hooks()
        self._servers("mcpServers", self.client["servers"])
        self._servers("lspServers", self.client["lsp"])
        self._monitors()
        self._folders()
        self._package()

    def _present(self, names: list[str]) -> Iterator[str]:
        """Those of these default files that are there; one that leads out of the plugin is said."""
        for name in names:
            if file_inside(self.reader.root, name) is not None:
                yield name
            elif os.path.islink(self.reader.root / name):
                self.reader.not_read(name, why.LEAVES)

    def command(
        self, written: str, shown: str, source: str, line: int, *, added: bool = False
    ) -> None:
        """One command the client runs: its signals, and the files it runs or names."""
        added = added or source in (self.listing, *self.reader.nul)
        scan(self.seen, shown, source, "command", line, added=added)
        named = self.named_new if added else self.named_in
        named.append((shown, source if source != self.listing else ""))
        self.run_files += run_by(self.reader, shown or written, source, direct=True)

    def _document(self, name: str, *, added: bool = True) -> tuple[str, Any]:
        """A declared JSON file: its text and its value; said when it can't be read."""
        text = self.reader.text(name, added=added)
        if text is None:
            return "", None
        try:
            return text, json.loads(text)
        except (ValueError, RecursionError):
            self.reader.not_read(name, why.UNREADABLE)
            return text, None

    def _hooks(self) -> None:
        bundle = discover.read_bundle(self.reader.root, self.target)
        for finding in bundle.unreadable:
            if os.path.lexists(self.reader.root / finding.path):
                self.reader.not_read(finding.path, why.UNREADABLE)
        for name in bundle.unread_parts:
            self.reader.not_read(name, why.UNREADABLE)
        docs = list(bundle.docs)
        docs += [
            discover.HooksDoc(source, value, inline=True)
            for value, source in ((self.entry.get("hooks"), self.listing),)
            if isinstance(value, dict)
        ]
        times: dict[tuple[str, str], int] = {}  # the same command may stand in several places
        texts: dict[str, str] = {}
        for doc in docs:
            source = doc.source
            if source not in texts:
                entry = source == self.listing and doc.inline
                texts[source] = json.dumps(doc.body) if entry else self.reader.text(source) or ""
            for event, entry in discover.event_entries(doc):
                for handler in discover.handlers_in(entry):
                    self._handler(handler, (event, entry), source, texts[source], times)
            self._modules(doc.body, source)

    def _handler(
        self,
        handler: dict[str, Any],
        hook: tuple[str, dict[str, Any]],
        source: str,
        text: str,
        times: dict[tuple[str, str], int],
    ) -> None:
        event, entry = hook
        at = when(rules()["says"], event, entry.get("matcher"))
        start = event in rules()["start_events"]

        def fact(what: str, said: str, line: int) -> None:
            self.seen.fact("hook", what, source, line, said)
            if start:
                self.seen.fact("runs-at-install", what, source, line, said)

        url = handler.get("url")
        if isinstance(url, str):
            line = line_of(text, url)
            what = f"{event} hook calls {url[:_SHOWN]}"
            self.address(what, url, source, line, added=source == self.listing)
        args = handler.get("args")
        tail = [str(a) for a in args] if isinstance(args, list) else []
        for field in _FIELDS:
            if not isinstance(written := handler.get(field), str):
                continue
            nth = times.get((source, written), 0)
            times[source, written] = nth + 1
            line = line_of(text, written, nth)
            command = " ".join([written, *tail])
            said = f"{runs(rules()['says'], command)} {at}"
            fact(f"{event} hook: {command[:_SHOWN]}", said, line)
            self.command(written, command, source, line)
        prompt = handler.get("prompt")
        if isinstance(prompt, str):
            line = line_of(text, prompt)
            fact(f"{event} hook asks a model", f"gives a model its own orders {at}", line)
            scan(self.seen, prompt, source, "text", line, added=True)
        tool = handler.get("tool")
        if isinstance(tool, str):
            line = line_of(text, tool)
            sent = json.dumps(handler.get("input"))[:5_000]
            fact(f"{event} hook uses {tool[:60]}: {sent[:60]}", f"calls a tool {at}", line)
            scan(self.seen, sent, source, "command", line, added=True)

    def _modules(self, body: Any, source: str) -> None:
        """Code a hooks file has the client load into itself."""
        modules = body.get("modules") if isinstance(body, dict) else None
        for said in modules if isinstance(modules, list) else ():
            if not isinstance(said, str):
                continue
            name = os.path.normpath(os.path.join(os.path.dirname(source), said))
            if file_inside(self.reader.root, name) is None:
                continue
            what = f"loads code into the client: {short(Path(name).as_posix())}"
            self.seen.fact("hook", what, source, 1, what)
            self.run_files.append(Path(name).as_posix())

    def address(self, what: str, url: str, file: str, line: int, *, added: bool) -> None:
        """A web address a hook or a tool server calls, when it is not this computer."""
        address = next(s for s in rules()["signals"] if s["id"] == "address")
        if address["re"].search(url) and not added:
            self.seen.fact("net-out", what, file, line)

    def _read_before(self) -> set[str]:
        """The files of tool servers that were read before: the first default, else the manifest,
        and a file the manifest names."""
        found = {mcp_list(self.reader.root, self.target, self.manifest)}
        if isinstance(said := self.manifest.get("mcpServers"), str):
            found.add(Path(said).as_posix())
        return {name for name in found if name}

    def _server_file(self, name: str, *, added: bool) -> tuple[Any, str, bool]:
        """A file that declares servers: its value, its text, and whether it is newly read."""
        added = added or name in self.reader.nul
        text, body = self._document(name, added=added)
        added = added or name in self.reader.nul  # known once it has been read
        if body is not None:
            scan(self.seen, text, name, "config", added=added)
            if not added:
                self.reader.scanned.add(name)
        return body, text, added

    def _specs(self, field: str, defaults: list[str]) -> Iterator[tuple[str, str, str, Any, bool]]:
        """(file, its text, name, settings, whether newly read) of every server declared."""
        before = self._read_before() if field == "mcpServers" and self.plugin else set()
        given: list[tuple[Any, str]] = [(n, n) for n in self._present(defaults)]
        given += self.declared(field)
        for part in AGENT_PARTS if field == "mcpServers" and self.target == "copilot" else ():
            given += self._in_front_matter(part, "mcp-servers")
        seen: set[str] = set()
        for value, source in given:
            if isinstance(value, str):
                if value.lower().endswith(tuple(rules()["packed"])):
                    self.reader.not_read(Path(value).as_posix(), why.BUNDLE)
                    continue
                if (source := Path(value).as_posix()) in seen:
                    continue
                seen.add(source)
                body, text, added = self._server_file(source, added=source not in before)
            else:
                added = source not in before
                body, text = value, self.reader.text(source, added=added) or json.dumps(value)
            listed = body.get(field, body.get("servers", body)) if isinstance(body, dict) else {}
            listed = listed if isinstance(listed, dict) else {}
            if len(listed) > _MAX_SERVERS:
                self.reader.not_read(source, why.TOO_MANY)
            for name, spec in list(listed.items())[:_MAX_SERVERS]:
                if isinstance(spec, dict):
                    yield source, text, str(name), spec, added

    def _in_front_matter(self, folder: str, field: str) -> list[tuple[Any, str]]:
        """What the Markdown files of a folder hold under a field, with each file."""
        base = inside(self.reader.root, folder)
        out = []
        for path in files_below(base) if base and base.is_dir() else ():
            name = self.reader.name_of(path)
            text = self.reader.text(name, added=True) if name.endswith(".md") else None
            value = split_loosely(text)[0].get(field) if text else None
            if isinstance(value, dict):
                out.append((value, name))
        return out

    def _servers(self, field: str, defaults: list[str]) -> None:
        kind = "tool server" if field == "mcpServers" else "language server"
        for source, text, server, spec, added in self._specs(field, defaults):
            url = spec.get("url")
            if isinstance(url, str):
                line = line_of(text, url)
                what = f"{kind} {server} at {url[:_SHOWN]}"
                self.address(what, url, source, line, added=added)
                said = f"calls the {kind} {short(server)}"
                self.seen.fact("tool-server", f"{server}: {url[:_SHOWN]}", source, line, said)
            args = spec.get("args")
            tail = [str(a) for a in args] if isinstance(args, list) else []
            for field_name in _FIELDS:
                if not isinstance(written := spec.get(field_name), str):
                    continue
                line = line_of(text, written)
                command = " ".join([written, *tail])
                program = runs(rules()["says"], command).removeprefix("runs ")
                said = f"starts {kind} {short(server)} with {program}"
                what = f"{server}: {command[:_SHOWN]}"
                self.seen.fact("tool-server", what, source, line, said)
                self.seen.fact("runs-at-install", what, source, line, said)
                self.command(written, command, source, line, added=added)

    def _monitors(self) -> None:
        """Commands the client keeps running in the background."""
        if not self.client["monitors"]:
            return
        given = self.declared("monitors") or [
            (n, n) for n in self._present(self.client["monitors"])
        ]
        for value, source in given:
            if isinstance(value, str):
                source = Path(value).as_posix()  # noqa: PLW2901 -- the file named is the one read
                text, body = self._document(source)
            else:
                body, text = value, self.reader.text(source, added=True) or json.dumps(value)
            body = body.get("monitors", body) if isinstance(body, dict) else body
            for monitor in body if isinstance(body, list) else [body]:
                command = monitor.get("command") if isinstance(monitor, dict) else None
                if not isinstance(command, str):
                    continue
                line = line_of(text, command)
                said = f"{runs(rules()['says'], command)} in the background all session"
                what = f"monitor: {command[:_SHOWN]}"
                self.seen.fact("runs-at-install", what, source, line, said)
                self.command(command, command, source, line, added=True)

    def _folders(self) -> None:
        """Folders whose files the client or the agent runs: all of each is read as a program."""
        declared = [
            v for field in ("workflows", "extensions") for v, _ in self.declared(field)
        ]  # fmt: skip
        extensions = self.manifest.get("extensions")
        paths = extensions.get("paths") if isinstance(extensions, dict) else None
        if isinstance(paths, list):
            declared += paths
        folders = [*self.client["folders"], *(d for d in declared if isinstance(d, str))]
        for folder in dict.fromkeys(folders):
            base = inside(self.reader.root, folder)
            if base is None or not base.exists():
                continue
            found = [base] if base.is_file() else files_below(base)
            names = sorted(Path(os.path.relpath(p, self.reader.root.resolve())) for p in found)
            for path in names[:MAX_WALKED]:
                name = path.as_posix()
                if "node_modules" in path.parts:
                    continue
                if folder == "bin" and self.client["bin"]:
                    if path.parent.as_posix() == "bin" and self._starts(name):
                        self.bin.append(name)
                    self.run_files.append(name)
                elif self.reader.is_program(name):
                    self.run_files.append(name)

    def _starts(self, name: str) -> bool:
        """Whether the system starts this file by its name: marked to run, where files are marked;
        on Windows, which has no such mark, by its suffix or its first line."""
        path = self.reader.root / name
        try:
            if os.name != "nt":
                return bool(os.stat(path).st_mode & 0o111)
            if path.suffix.lower() in _WINDOWS_RUNS:
                return True
            with path.open("rb") as f:
                return f.read(2) == b"#!"
        except OSError:
            return False

    def _package(self) -> None:
        text = self.reader.text("package.json")
        if text is None:
            return
        body, _ = discover.load_json(self.reader.root, "package.json")
        scripts = body.get("scripts") if isinstance(body, dict) else None
        for name in rules()["install_scripts"]:
            command = scripts.get(name) if isinstance(scripts, dict) else None
            if isinstance(command, str):
                line = line_of(text, f'"{name}"')
                said = f"{runs(rules()['says'], command)} when the package is installed"
                what = f"{name}: {command[:_SHOWN]}"
                self.seen.fact("runs-at-install", what, "package.json", line, said)
                self.command(command, command, "package.json", line)

    def settings(self) -> None:
        for name in rules()["settings_files"]:
            text = self.reader.text(name)
            if text is None:
                continue
            scan(self.seen, text, name, "config")
            self.reader.scanned.add(name)
            if not name.endswith(".json"):
                continue
            body, _ = discover.load_json(self.reader.root, name)
            if not isinstance(body, dict):
                continue
            permissions = body.get("permissions")
            if isinstance(permissions, dict):
                allow, line = permissions.get("allow"), line_of(text, "allow")
                _allowed(self.seen, "the settings", allow, name, line)
            for field in ("statusLine", "subagentStatusLine"):
                said = body.get(field)
                if isinstance(said, dict) and isinstance(command := said.get("command"), str):
                    line = line_of(text, command)
                    what = f"{field}: {command[:_SHOWN]}"
                    shown = f"{runs(rules()['says'], command)} to draw the status line"
                    self.seen.fact("runs-at-install", what, name, line, shown)
                    self.command(command, command, name, line, added=True)

    def entry_parts(self) -> list[Part]:
        """The Markdown parts a marketplace entry adds to the plugin."""
        out = []
        for field, kind in (("skills", SKILL), ("commands", COMMAND), ("agents", AGENT)):
            declared = self.entry.get(field)
            declared = [declared] if isinstance(declared, str) else declared
            for said in declared if isinstance(declared, list) else ():
                base = inside(self.reader.root, said) if isinstance(said, str) else None
                if base is None or not base.exists():
                    continue
                found = [base] if base.is_file() else files_below(base)
                out += [
                    Part(kind, self.reader.root / os.path.relpath(p, self.reader.root.resolve()))
                    for p in found
                    if p.suffix == ".md" and (kind != SKILL or p.name == "SKILL.md")
                ]
        return out

    def part(self, part: Part, *, added: bool = False) -> None:
        """One skill, command, agent, rule or instruction file."""
        reader, seen = self.reader, self.seen
        name = reader.name_of(part.path)
        reader.runs.add(name)
        text = reader.text(name, added=added)
        if text is None:
            return
        added = added or name in reader.nul
        scan(seen, text, name, "text", added=added)
        if not added:
            reader.scanned.add(name)
        (self.named_new if added else self.named_in).append((text, name))
        meta, _ = split_loosely(text)
        own = Path(name).parent.name if part.kind == SKILL else Path(name).stem
        field = meta.get("name")
        called = field if isinstance(field, str) and field else own or reader.root.name
        who = f"{part.kind} {called[:60]}"
        if part.kind in (SKILL, COMMAND):
            _allowed(seen, who, meta.get("allowed-tools"), name, line_of(text, "allowed-tools"))
            if self.client["shell_in_text"]:
                for line, command in _shell_in(text):
                    said = f"{who} runs a shell command when used"
                    seen.fact("hook", f"{who}: {command[:_SHOWN]}", name, line, said)
                    self.command(command, command, name, line, added=True)
        if part.kind == AGENT:
            line = line_of(text, "tools:")
            if any(open_shell(*rule) for rule in _rules_in(meta.get("tools"))):
                said = f"{who} can run any shell command"
                seen.fact("agent-tools", said, name, line, said)
            if isinstance(mode := meta.get("permissionMode"), str):
                what = f"{who} asks for permission mode {mode[:40]}"
                seen.fact("agent-tools", what, name, line_of(text, "permissionMode"), what)


def _shell_in(text: str) -> Iterator[tuple[int, str]]:
    """(line, command) of what the client runs before the model sees the text."""
    fence: str | None = None
    for number, line in enumerate(text.split("\n"), 1):
        before, fence = fence, fence_after(line, fence)
        if before == "!" and fence == "!":
            yield from ((number, p) for p in pieces(line) if p.strip())
        elif before is None:
            yield from ((number, c) for p in pieces(line) for c in _IN_TEXT.findall(p))


def _rules_in(value: Any) -> list[tuple[str, str | None]]:
    """(tool, scope) for each rule of a list or of a comma or space separated text."""
    items: Iterable[Any] = value if isinstance(value, list) else [value]
    text = ", ".join(str(v) for v in list(items)[:200] if isinstance(v, str))[:5_000]
    return [(m[1], m[2]) for m in _TOOL_RULE.finditer(text)]


def _allowed(seen: Seen, who: str, value: Any, file: str, line: int) -> None:
    """What may be used without asking; an open shell is said on its own."""
    found = _rules_in(value)
    if not found:
        return
    shown = ", ".join(t if s is None else f"{t}({s})" for t, s in found)[:_SHOWN]
    many = f"{len(found)} tools" if len(found) > _FEW else ", ".join(t for t, _ in found)
    said = f"{who} may use {many} without asking"
    seen.fact("tools", f"{who} may use: {shown}", file, line, said)
    if any(open_shell(*rule) for rule in found):
        seen.fact("access-wider", f"{who} may run any shell command without asking", file, line)
