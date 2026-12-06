"""Sphinx extension: reference pages generated from the repo, so they never go stale.

Directives (use them in a MyST page as ```` ```{make-targets} ```` and so on):

=====================  ==============================================================================
``make-targets``       every ``make`` target with its ``## help`` text, grouped by Makefile section
``env-vars``           every variable in ``.env.example``, grouped by its ``# --- Section ---`` header
``script-reference``   every script in ``BE/scripts`` with its module docstring (usage included)
``migrations``         the SQL migrations in a folder (argument), with the title from each file's header
``prompt-templates``   the bundled prompt templates, their purpose and their ``{{variables}}``
``http-routes``        every HTTP route of the FastAPI app (read from its OpenAPI schema), grouped by tag
``package-map``        the modules of a Python package folder (argument) with each docstring's summary
``frontend-map``       the frontend source files with the summary of each file's header comment
=====================  ==============================================================================

Events:

* ``source-read`` / ``include-read``: Markdown links into the repo (``[x](../BE/src/...)``, ``[x](ROADMAP.md)``)
  are rewritten. A repo file that is a page of this site (``repo_docs_pages``) links to that page, anything
  else links to the file on GitHub (``repo_docs_url`` + ``repo_docs_branch``). So the repo's Markdown reads
  correctly both on GitHub and here.
* ``autodoc-process-docstring``: docstrings in this codebase are mostly free-form text with ASCII diagrams. An
  indented block after a prose line becomes a literal block, so diagrams keep their line breaks.
* ``build-finished``: static sites listed in ``repo_docs_static`` (the tbls schema docs) are copied as they are.

Everything is read with ``ast`` / plain text parsing, never by importing the code, except ``http-routes``, which
imports the FastAPI app to read its OpenAPI schema (no services need to be running).
"""

from __future__ import annotations

import ast
import os
import re
import shutil
from pathlib import Path

from docutils import nodes
from docutils.parsers.rst import directives
from docutils.statemachine import StringList
from sphinx.application import Sphinx
from sphinx.util import logging
from sphinx.util.docutils import SphinxDirective

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------------------------------------
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")


def md_cell(text: str) -> str:
    """Make free text safe for one Markdown table cell: one line, pipes escaped, raw HTML neutralised."""
    text = " ".join(str(text or "").split())
    out, last = [], 0
    for m in _CODE_SPAN.finditer(text):           # leave code spans alone, escape the prose between them
        out.append(_escape_prose(text[last:m.start()]))
        out.append(m.group(0).replace("|", "\\|"))
        last = m.end()
    out.append(_escape_prose(text[last:]))
    return "".join(out)


def _escape_prose(s: str) -> str:
    return s.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def summary(doc: str | None, limit: int = 220) -> str:
    """The first paragraph of a docstring or comment, on one line, cut at a sentence end near `limit`."""
    if not doc:
        return ""
    para = " ".join(doc.strip().split("\n\n", 1)[0].split())
    if len(para) <= limit:
        return para
    cut = para[:limit]
    end = max(cut.rfind(". "), cut.rfind(": "))
    return (cut[: end + 1] if end > 60 else cut.rsplit(" ", 1)[0] + " ...").strip()


def table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return lines + [""]


class GeneratedMarkdown(SphinxDirective):
    """Base class: subclasses return Markdown lines, which are parsed in place as part of the page."""

    has_content = False

    def markdown(self) -> list[str]:
        raise NotImplementedError

    def run(self) -> list[nodes.Node]:
        try:
            lines = self.markdown()
        except Exception as exc:                  # a broken generator must not break the whole build silently
            log.warning(f"{self.name}: could not generate ({exc!r})", location=self.get_location())
            lines = [f"*Could not generate this section: {md_cell(repr(exc))}*"]
        container = nodes.container(classes=["repo-docs", f"repo-docs-{self.name}"])
        self.state.nested_parse(StringList(lines, source=f"<{self.name}>"), 0, container)
        return [container]

    # paths and links
    @property
    def repo(self) -> Path:
        return Path(self.config.repo_docs_root)

    def source_url(self, rel: str, line: int | None = None) -> str:
        kind = "tree" if (self.repo / rel).is_dir() else "blob"
        url = f"{self.config.repo_docs_url}/{kind}/{self.config.repo_docs_branch}/{rel}"
        return url + (f"#L{line}" if line else "")

    def note_dependency(self, *paths: Path) -> None:
        for p in paths:
            self.env.note_dependency(str(p))


# ----------------------------------------------------------------------------------------------------------------
# make targets
# ----------------------------------------------------------------------------------------------------------------
_TARGET = re.compile(r"^([a-zA-Z][\w-]*):[^=]*?##\s*(.+)$")
_RULE = re.compile(r"^#\s*-{10,}\s*$")


class MakeTargets(GeneratedMarkdown):
    """All `make` targets that have a `## help` comment, grouped by the Makefile's `# ----` sections."""

    def markdown(self) -> list[str]:
        makefile = self.repo / "Makefile"
        self.note_dependency(makefile)
        lines = makefile.read_text().splitlines()
        groups: dict[str, list[list[str]]] = {}
        section, after_rule = "General", False
        for line in lines:
            if _RULE.match(line):
                after_rule = True
                continue
            if after_rule and line.startswith("#"):
                section = line.lstrip("# ").split(":", 1)[0].split(" (", 1)[0].strip() or section
            after_rule = False
            if m := _TARGET.match(line):
                groups.setdefault(section, []).append([f"`make {m.group(1)}`", md_cell(m.group(2))])
        out: list[str] = []
        for name, rows in groups.items():
            out += [f"```{{rubric}} {name}", "```", *table(["Command", "What it does"], rows)]
        return out


# ----------------------------------------------------------------------------------------------------------------
# environment variables
# ----------------------------------------------------------------------------------------------------------------
_SECTION = re.compile(r"^#\s*-{2,}\s*(.+?)\s*-*\s*$")
_VAR = re.compile(r"^(#\s*)?([A-Z][A-Z0-9_]*)=(.*)$")


class EnvVars(GeneratedMarkdown):
    """Every variable in .env.example: the comment lines right above a variable are its description; a
    commented-out variable (`# NAME=value`) is optional and off by default."""

    def markdown(self) -> list[str]:
        path = self.repo / ".env.example"
        self.note_dependency(path)
        groups: dict[str, list[list[str]]] = {}
        section, comments, used = "General", [], False
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line:
                comments, used = [], False
                continue
            if m := _SECTION.match(line):
                section, comments, used = m.group(1), [], False
                continue
            if m := _VAR.match(line):
                optional, name, value = bool(m.group(1)), m.group(2), m.group(3).strip().strip('"')
                text = " ".join(comments)
                # a comment describes the variable right below it, and later ones only when it names them
                text = text if (not used or name in text) else ""
                used = True
                desc = md_cell(text) + (" *(optional, commented out)*" if optional else "")
                example = f"`{value}`" if value else "*(empty)*"
                groups.setdefault(section, []).append([f"`{name}`", example, desc.strip()])
                continue
            if line.startswith("#"):
                if used:                            # a new comment after a variable starts a new description
                    comments, used = [], False
                comments.append(line.lstrip("# "))
        out: list[str] = []
        for name, rows in groups.items():
            out += [f"```{{rubric}} {name}", "```", *table(["Variable", "Example", "Description"], rows)]
        return out


# ----------------------------------------------------------------------------------------------------------------
# scripts
# ----------------------------------------------------------------------------------------------------------------
class ScriptReference(GeneratedMarkdown):
    """Each script in BE/scripts with its full module docstring, which is where its usage is written."""

    def markdown(self) -> list[str]:
        folder = self.repo / "BE" / "scripts"
        out: list[str] = []
        for path in sorted(folder.glob("*.py")):
            self.note_dependency(path)
            doc = ast.get_docstring(ast.parse(path.read_text())) or "(No docstring yet.)"
            rel = path.relative_to(self.repo).as_posix()
            out += [f"```{{rubric}} {path.name}", "```", f"[Source]({self.source_url(rel)})", "",
                    "```text", *doc.splitlines(), "```", ""]
        return out


# ----------------------------------------------------------------------------------------------------------------
# SQL migrations
# ----------------------------------------------------------------------------------------------------------------
class Migrations(GeneratedMarkdown):
    """The numbered SQL migrations in a folder, with the title line of each file's header comment."""

    required_arguments = 1

    def markdown(self) -> list[str]:
        folder = self.repo / self.arguments[0]
        rows = []
        for path in sorted(folder.glob("[0-9][0-9][0-9]_*.sql")):
            self.note_dependency(path)
            title, desc = "", []
            for line in path.read_text().splitlines()[:40]:
                if not line.startswith("--"):
                    break
                text = line.lstrip("- ").strip()
                if not text or set(text) <= {"=", "-"}:
                    if title and desc:
                        break
                    continue
                if not title:
                    title = text.split("·")[-1].strip()
                else:
                    desc.append(text)
            rel = path.relative_to(self.repo).as_posix()
            rows.append([f"[`{path.name}`]({self.source_url(rel)})", md_cell(title),
                         md_cell(summary(" ".join(desc), 180))])
        return table(["Migration", "Title", "Summary"], rows)


# ----------------------------------------------------------------------------------------------------------------
# prompt templates
# ----------------------------------------------------------------------------------------------------------------
_PROMPT_VAR = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")


class PromptTemplates(GeneratedMarkdown):
    """The bundled prompt templates: purpose (from PURPOSE in scripts/register_prompts.py) and variables."""

    def markdown(self) -> list[str]:
        purposes: dict[str, str] = {}
        script = self.repo / "BE" / "scripts" / "register_prompts.py"
        self.note_dependency(script)
        for node in ast.walk(ast.parse(script.read_text())):
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "PURPOSE" for t in node.targets):
                purposes = ast.literal_eval(node.value)
        folders = list((self.repo / "BE" / "src").glob("*/prompts/templates"))
        rows = []
        for folder in folders:
            for path in sorted(folder.glob("*.md")):
                self.note_dependency(path)
                names = sorted(set(_PROMPT_VAR.findall(path.read_text())))
                rel = path.relative_to(self.repo).as_posix()
                rows.append([f"[`{path.stem}`]({self.source_url(rel)})", md_cell(purposes.get(path.stem, "")),
                             ", ".join(f"`{n}`" for n in names) or "*(none)*"])
        return table(["Template", "Purpose", "Variables"], rows)


# ----------------------------------------------------------------------------------------------------------------
# HTTP routes
# ----------------------------------------------------------------------------------------------------------------
class HttpRoutes(GeneratedMarkdown):
    """Every HTTP route of the FastAPI app, from its OpenAPI schema, grouped by tag (untagged = core)."""

    option_spec = {"app": directives.unchanged}

    def markdown(self) -> list[str]:
        import importlib

        target = self.options.get("app", "retail_insights_copilot.api.main:app")
        module, _, attr = target.partition(":")
        app = getattr(importlib.import_module(module), attr)
        mod_file = getattr(importlib.import_module(module), "__file__", None)
        if mod_file:
            self.note_dependency(Path(mod_file))
        spec = app.openapi()
        groups: dict[str, list[list[str]]] = {}
        for path, ops in spec["paths"].items():
            for method, op in ops.items():
                tag = (op.get("tags") or ["core"])[0]
                text = summary(op.get("description"), 200) or op.get("summary", "")
                groups.setdefault(tag, []).append([f"`{method.upper()}`", f"`{path}`", md_cell(text)])
        out = [f"{len(spec['paths'])} paths, generated from the app's OpenAPI schema.", ""]
        for tag in sorted(groups, key=lambda t: (t != "core", t)):
            out += [f"```{{rubric}} {tag.capitalize()}", "```",
                    *table(["Method", "Path", "Description"], sorted(groups[tag], key=lambda r: r[1]))]
        return out


# ----------------------------------------------------------------------------------------------------------------
# Python package map
# ----------------------------------------------------------------------------------------------------------------
def _module_doc(path: Path) -> str | None:
    try:
        return ast.get_docstring(ast.parse(path.read_text()))
    except SyntaxError:
        return None


class PackageMap(GeneratedMarkdown):
    """The packages and modules under a folder, each with its docstring summary and a link to its API page.

    The argument is a folder relative to the repo root. A folder that is itself a package (has __init__.py) is
    mapped as one package; otherwise every package inside it is."""

    required_arguments = 1

    def markdown(self) -> list[str]:
        folder = self.repo / self.arguments[0]
        roots = [folder] if (folder / "__init__.py").exists() else sorted(
            p for p in folder.iterdir() if (p / "__init__.py").exists())
        out: list[str] = []
        for root in roots:
            out += self._package(root, root.name, top=True)
        return out

    def _package(self, pkg: Path, dotted: str, top: bool = False) -> list[str]:
        self.note_dependency(pkg / "__init__.py")
        mods, subs = [], []
        for child in sorted(pkg.iterdir()):
            if child.name.startswith(("_", ".")):
                continue
            if child.is_dir() and (child / "__init__.py").exists():
                subs.append(child)
            elif child.suffix == ".py":
                mods.append(child)
        out: list[str] = []
        doc = summary(_module_doc(pkg / "__init__.py"))
        if top:
            out += [f"```{{rubric}} {{py:mod}}`{dotted}`", "```", md_cell(doc), ""] if doc else []
            rows = [[f"{{py:mod}}`{s.name} <{dotted}.{s.name}>`", md_cell(summary(_module_doc(s / "__init__.py"))
                     or self._first_module_summary(s))] for s in subs]
            rows += [[f"{{py:mod}}`{m.stem} <{dotted}.{m.stem}>`", md_cell(summary(_module_doc(m)))] for m in mods]
            out += table(["Package / module", "What it is"], rows)
            for s in subs:
                out += self._package(s, f"{dotted}.{s.name}")
            return out
        out += [f"```{{rubric}} {{py:mod}}`{pkg.name} <{dotted}>`", "```"]
        if doc:
            out += [md_cell(doc), ""]
        rows = [[f"{{py:mod}}`{m.stem} <{dotted}.{m.stem}>`", md_cell(summary(_module_doc(m)))] for m in mods]
        rows += [[f"{{py:mod}}`{s.name} <{dotted}.{s.name}>`", md_cell(summary(_module_doc(s / '__init__.py')))]
                 for s in subs]
        for m in mods:
            self.note_dependency(m)
        return out + (table(["Module", "What it is"], rows) if rows else [])

    @staticmethod
    def _first_module_summary(pkg: Path) -> str:
        for m in sorted(pkg.glob("*.py")):
            if not m.name.startswith("_") and (doc := summary(_module_doc(m), 160)):
                return f"{m.stem}: {doc}"
        return ""


# ----------------------------------------------------------------------------------------------------------------
# Frontend source map
# ----------------------------------------------------------------------------------------------------------------
_BLOCK = re.compile(r"^\s*/\*\*?(.*?)\*/", re.S)
_IMPORT = re.compile(r"^[ \t]*import\b[^;]*?['\"][^'\"\n]+['\"];?[ \t]*$", re.M | re.S)


def header_comment(text: str) -> str:
    """A TypeScript file's header comment: the first /* ... */ block or run of // lines before any code (imports may
    come first), without comment markers."""
    text = _IMPORT.sub("", text).lstrip()
    if m := _BLOCK.match(text):
        return "\n".join(re.sub(r"^\s*\* ?", "", ln) for ln in m.group(1).splitlines()).strip()
    lines = []
    for ln in text.splitlines():
        if not ln.lstrip().startswith("//"):
            break
        lines.append(ln.lstrip()[2:].strip())
    return "\n".join(lines).strip()


class FrontendMap(GeneratedMarkdown):
    """Every .ts/.tsx file under FE/src, grouped by folder, with the summary of its header comment."""

    def markdown(self) -> list[str]:
        src = self.repo / "FE" / "src"
        groups: dict[str, list[list[str]]] = {}
        for path in sorted(src.rglob("*.ts*")):
            if path.suffix not in (".ts", ".tsx") or path.name.endswith(".d.ts"):
                continue
            self.note_dependency(path)
            rel = path.relative_to(self.repo).as_posix()
            folder = path.parent.relative_to(self.repo).as_posix()
            text = summary(header_comment(path.read_text()), 240) or "*(No header comment yet.)*"
            groups.setdefault(folder, []).append([f"[`{path.name}`]({self.source_url(rel)})", md_cell(text)
                                                  if not text.startswith("*(") else text])
        out: list[str] = []
        for folder, rows in groups.items():
            out += [f"```{{rubric}} {folder}/", "```", *table(["File", "What it is"], rows)]
        return out


# ----------------------------------------------------------------------------------------------------------------
# Link rewriting for repo Markdown
# ----------------------------------------------------------------------------------------------------------------
_LINK = re.compile(r"(?<!!)(\[[^\]\n]*\]\()([^)\s]+)(\s+\"[^\"]*\")?\)")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def rewrite_links(app: Sphinx, text: str, file: Path, docname: str) -> str:
    """Rewrite repo-relative Markdown links in `text`, which comes from `file` and is shown on page `docname`."""
    cfg, srcdir = app.config, Path(app.srcdir).resolve()
    repo = Path(cfg.repo_docs_root).resolve()
    pages: dict[str, str] = cfg.repo_docs_pages
    static: dict[str, str] = cfg.repo_docs_static
    page_dir = os.path.dirname(docname)

    def sub(m: re.Match) -> str:
        target = m.group(2)
        if _SCHEME.match(target) or target.startswith(("#", "/", "{")):
            return m.group(0)
        path, hash_, anchor = target.partition("#")
        resolved = (file.parent / path).resolve()
        try:
            rel = resolved.relative_to(repo).as_posix()
        except ValueError:
            return m.group(0)
        frag = f"#{anchor}" if hash_ else ""
        title = m.group(3) or ""
        if rel in pages:                                            # a page of this site
            return f"{m.group(1)}/{pages[rel]}.md{frag}{title})"
        try:
            in_docs = resolved.relative_to(srcdir).as_posix()
        except ValueError:
            in_docs = None
        if in_docs is not None:
            site = next((s for s in static if in_docs == s or in_docs.startswith(s + "/")), None)
            if site and (resolved.is_dir() or resolved.suffix == ".html"):
                # a static site copied into the output as it is: a plain HTML link, so MyST does not try to
                # resolve it as a page
                href = static[site] + in_docs[len(site):] + ("/index.html" if resolved.is_dir() else "")
                href = os.path.relpath(href, page_dir or ".")
                text = _CODE_SPAN.sub(lambda c: f"<code>{c.group(2)}</code>", m.group(1)[1:-2])
                return f'<a href="{href}{frag}">{text}</a>'
            if not site and resolved.suffix in (".md", ".rst"):
                return m.group(0)                                   # a normal page of this site: leave it
        kind = "tree" if resolved.is_dir() else "blob"
        return f"{m.group(1)}{cfg.repo_docs_url}/{kind}/{cfg.repo_docs_branch}/{rel}{frag}{title})"

    out, fenced = [], False
    for line in text.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        out.append(line if fenced else _LINK.sub(sub, line))
    return "\n".join(out)


def on_source_read(app: Sphinx, docname: str, source: list[str]) -> None:
    path = Path(app.env.doc2path(docname))
    if path.suffix == ".md":
        source[0] = rewrite_links(app, source[0], path, docname)


def on_include_read(app: Sphinx, relative_path: Path, parent_docname: str, content: list[str]) -> None:
    path = (Path(app.srcdir) / relative_path).resolve()
    if path.suffix == ".md":
        # MyST passes only the parent's file stem; the document being read is the page the text is shown on
        content[0] = rewrite_links(app, content[0], path, app.env.docname or parent_docname)


# ----------------------------------------------------------------------------------------------------------------
# Free-form docstrings: indented blocks become literal blocks
# ----------------------------------------------------------------------------------------------------------------
_NAPOLEON = re.compile(r"^\s*(Args|Arguments|Parameters|Params|Keyword Args|Keyword Arguments|Other Parameters|"
                       r"Returns?|Yields?|Raises|Exceptions?|Attributes|Methods|Examples?|Notes?|Warnings?|"
                       r"Warns|See Also|References|Todo|Usage)\s*:\s*$")
_LIST_ITEM = re.compile(r"^\s*([-*+\u2022]\s|\d+[.)]\s|#\.\s)")
_PASS_THROUGH = re.compile(r"^\s*(:\w[^:]*:|\.\.\s|>>>)")


_GLOB_STAR = re.compile(r"(?<=[/.:])\*(?=\S)|(?<![\w*])\*(?=\.\w)")


def _escape_globs(line: str) -> str:
    """Escape the `*` of globs and wildcards in prose (`data/*.yaml`, `outputs:turn:*`) so RST does not read it as
    the start of emphasis. Code spans and `**bold**` are left alone."""
    parts, last = [], 0
    for m in _CODE_SPAN.finditer(line):
        parts += [_GLOB_STAR.sub(r"\\*", line[last:m.start()]), m.group(0)]
        last = m.end()
    return "".join(parts) + _GLOB_STAR.sub(r"\\*", line[last:])


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def literal_blocks(lines: list[str]) -> list[str]:
    """Turn indented blocks in a free-form docstring into RST literal blocks.

    Docstrings here are written for people reading the code: diagrams, command examples and route tables are
    simply indented under a prose line. RST would join their lines into a block quote (or warn about unexpected
    indentation); a literal block keeps them exactly as written. Left alone: Napoleon sections (``Args:``),
    lists and their continuation lines, field lists, directives, doctests and blocks already opened by ``::``.
    """
    out: list[str] = []
    i, n = 0, len(lines)
    owner: int | None = None          # indent of a section / list / directive whose indented body passes through
    while i < n:
        line = lines[i]
        if not line.strip():
            out.append("")
            i += 1
            continue
        ind = _indent(line)
        if owner is not None and ind > owner:
            out.append(line)
            i += 1
            continue
        if owner is not None and ind < owner and out and out[-1].strip():
            out.append("")                             # a list / section / block ended: RST wants a blank line
        owner = None
        prev = next((ln for ln in reversed(out) if ln.strip()), None)
        base = _indent(prev) if prev is not None else 0
        if prev is not None and ind > base and not prev.rstrip().endswith("::"):
            if _LIST_ITEM.match(line):                 # an indented list after prose: needs a blank line first
                if out and out[-1].strip():
                    out.append("")
                out.append(line)
                owner = ind
                i += 1
                continue
            start = i                                  # a literal block: everything indented deeper than `base`
            while i < n and (not lines[i].strip() or _indent(lines[i]) > base):
                i += 1
            while i > start and not lines[i - 1].strip():
                i -= 1
            if out and out[-1].strip():
                out.append("")
            out += [" " * base + "::", "", *[ln if ln.strip() else "" for ln in lines[start:i]], ""]
            continue
        if _NAPOLEON.match(line) or _LIST_ITEM.match(line) or _PASS_THROUGH.match(line) \
                or line.rstrip().endswith("::"):
            owner = ind
        out.append(_escape_globs(line))
        i += 1
    return out


def on_docstring(app, what, name, obj, options, lines: list[str]) -> None:
    lines[:] = literal_blocks(lines)


# ----------------------------------------------------------------------------------------------------------------
# Static sites
# ----------------------------------------------------------------------------------------------------------------
def copy_static(app: Sphinx, exception: Exception | None) -> None:
    if exception or app.builder.format != "html":
        return
    for src, dst in app.config.repo_docs_static.items():
        source = Path(app.srcdir) / src
        if source.exists():
            shutil.copytree(source, Path(app.outdir) / dst, dirs_exist_ok=True)


# ----------------------------------------------------------------------------------------------------------------
# Docstring inheritance: only from this repo's own classes
# ----------------------------------------------------------------------------------------------------------------
def own_docstrings_only(app: Sphinx, config) -> None:
    """sphinx-autoapi fills a missing class or method docstring from a base class. From a third-party base
    (pydantic's BaseModel, the A2A SDK's AgentExecutor) that pastes pages of someone else's docs into ours, so
    inheritance is limited to classes from the packages documented here."""
    try:
        from autoapi import _astroid_utils, _parser
    except ImportError:
        return
    roots = set()
    for d in map(Path, config.autoapi_dirs):
        roots |= {d.name} if (d / "__init__.py").exists() else {p.name for p in d.iterdir() if (p / "__init__.py").exists()}

    def ours(qname: str) -> bool:
        return qname.split(".", 1)[0] in roots

    def get_class_docstring(node) -> str:
        if node.doc_node is not None and node.doc_node.value:
            return node.doc_node.value
        for base in node.ancestors():
            if ours(base.qname()) and base.doc_node is not None:
                return base.doc_node.value
        return ""

    resolve = _parser.Parser._resolve_inheritance

    def resolve_inheritance(self, *mro):
        mro = (mro[0], *(c if ours(c.get("full_name", "")) else
                         {**c, "children": [{**ch, "doc": ""} for ch in c["children"]]} for c in mro[1:]))
        return resolve(self, *mro)

    _astroid_utils.get_class_docstring = get_class_docstring
    _parser.Parser._resolve_inheritance = resolve_inheritance


def setup(app: Sphinx) -> dict:
    app.add_config_value("repo_docs_url", "", "env")
    app.add_config_value("repo_docs_branch", "main", "env")
    app.add_config_value("repo_docs_root", "", "env")
    app.add_config_value("repo_docs_pages", {}, "env")
    app.add_config_value("repo_docs_static", {}, "env")
    for name, cls in {"make-targets": MakeTargets, "env-vars": EnvVars, "script-reference": ScriptReference,
                      "migrations": Migrations, "prompt-templates": PromptTemplates, "http-routes": HttpRoutes,
                      "package-map": PackageMap, "frontend-map": FrontendMap}.items():
        app.add_directive(name, cls)
    app.connect("config-inited", own_docstrings_only)
    app.connect("source-read", on_source_read)
    app.connect("include-read", on_include_read)
    app.setup_extension("sphinx.ext.autodoc")       # defines autodoc-process-docstring, which autoapi emits
    app.connect("autodoc-process-docstring", on_docstring, priority=400)   # before napoleon (500)
    app.connect("build-finished", copy_static)
    return {"version": "1.0", "parallel_read_safe": True, "parallel_write_safe": True}
