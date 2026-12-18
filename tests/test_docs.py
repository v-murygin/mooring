"""The docs stay true: relative links resolve, every page is reachable from an index, AGENTS.md
names only real paths, no long dashes or process words, and the configuration reference lists
exactly the environment variables the code reads."""
import os
import re
import subprocess
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAC_BUILD = ("mac", "build")
COMPONENT_READMES = ("core/README.md", "agent/README.md", "panel/README.md",
                     "panel/web/README.md", "telegram/README.md", "mac/README.md")
AGENTS_MAX_LINES = 100
LONG_DASHES = re.compile("[–—]")
PROCESS_WORDS = (
    re.compile(r"\bOG-\d"),
    re.compile(r"\bM[1-3]\b"),
    re.compile(r"spike", re.IGNORECASE),
    re.compile(r"superpowers", re.IGNORECASE),
    re.compile(r"\bplan [0-9]", re.IGNORECASE),
    re.compile(r"workflow\." + "mury" + r"gin\.app", re.IGNORECASE),
)
# Spec and plan folders are work notes: they live in the issue tracker, never in the repository.
# The patterns are assembled so that this file does not name what it forbids.
SPECS_FOLDER = "docs/" + "specs"
SPECS_TRACE = re.compile("|".join((
    "docs/" + "specs",
    r"\b" + "specs" + "/",
    "Specs in " + "progress",
    "agent-" + r"engine(-[a-z-]+)?\.md",
    r"\bTask [0-9]+\b",
    r"\bwave [0-9]+\b",
)))
ENV_SOURCES = ("core/wm_core", "panel/wm_panel", "telegram/wm_telegram", "agent/wm_agent")
CONFIGURATION = "docs/reference/configuration.md"
# A name in a Python string literal (os.environ[...], .get(...) or a constant naming the
# variable) or a shell expansion in the agent's templates.
ENV_LITERAL = re.compile(r"""["'](WM_[A-Z0-9_]*[A-Z0-9])["']""")
ENV_SHELL = re.compile(r"\$\{?(WM_[A-Z0-9_]*[A-Z0-9])")
ENV_NAME = re.compile(r"\bWM_[A-Z0-9_]*[A-Z0-9]\b")

FENCE = re.compile(r"^\s*(```|~~~)")
CODE_SPAN = re.compile(r"(`+)(.+?)\1")
INLINE_LINK = re.compile(r"!?\[(?:[^\]\\]|\\.)*\]\(\s*<?([^)\s>]*)>?(?:\s+\"[^\"]*\")?\s*\)")
REFERENCE_LINK = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)")
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
HTML_ANCHOR = re.compile(r"<a\s+[^>]*(?:id|name)=\"([^\"]+)\"", re.IGNORECASE)
PATH_SUFFIXES = (".md", ".py", ".sql", ".sh", ".json", ".toml", ".ts", ".tsx", ".swift",
                 ".plist", ".xcconfig", ".xcodeproj", ".yml", ".yaml", ".txt")


def candidate_files(root: Path, *patterns: str) -> list[str]:
    """Repo-relative paths a commit would carry, tracked or untracked-not-ignored, that match
    the git pathspecs; minus mac/build."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *patterns],
        cwd=root, check=True, capture_output=True).stdout
    paths = set()
    for raw in out.decode("utf-8", "surrogateescape").split("\0"):
        if raw and Path(raw).parts[:2] != MAC_BUILD and (root / raw).is_file():
            paths.add(raw)
    return sorted(paths)


def markdown_files(root: Path) -> list[str]:
    return candidate_files(root, "*.md")


def unfenced_lines(text: str):
    """(line number, line) of every line outside fenced code blocks."""
    fence = None
    for number, line in enumerate(text.splitlines(), start=1):
        match = FENCE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence is None:
            yield number, line


def prose_lines(text: str):
    """Unfenced lines with inline code spans blanked."""
    for number, line in unfenced_lines(text):
        yield number, CODE_SPAN.sub(lambda m: "x" * len(m.group(0)), line)


def links(text: str):
    """(line number, target) of every inline, image and reference link."""
    for number, line in prose_lines(text):
        for match in INLINE_LINK.finditer(line):
            yield number, match.group(1)
        match = REFERENCE_LINK.match(line)
        if match:
            yield number, match.group(1)


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading: link text kept, markup and punctuation dropped,
    lower case, each space a hyphen."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return text.replace(" ", "-")


def anchors(text: str) -> set[str]:
    """Every heading anchor of a Markdown text, duplicates numbered as GitHub does, plus
    explicit `<a id>` and `<a name>` anchors."""
    seen: dict[str, int] = {}
    found = set()
    for _, line in unfenced_lines(text):
        found.update(HTML_ANCHOR.findall(line))
        heading = HEADING.match(line)
        if heading:
            base = slug(heading.group(1))
            count = seen.get(base, 0)
            seen[base] = count + 1
            found.add(base if count == 0 else f"{base}-{count}")
    return found


def resolve(root: Path, source: str, target: str) -> tuple[Path | None, str]:
    """The file or folder a relative link points at, and its anchor; None for a URL."""
    if SCHEME.match(target):
        return None, ""
    path, _, anchor = target.partition("#")
    path = urllib.parse.unquote(path)
    if not path:
        return root / source, anchor
    base = root if path.startswith("/") else (root / source).parent
    return Path(os.path.normpath(base / path.lstrip("/"))), anchor


def broken_links(root: Path) -> list[str]:
    """`file:line: target` for every relative link whose file is missing or whose anchor
    names no heading of a Markdown target."""
    texts: dict[Path, str] = {}
    broken = []
    for source in markdown_files(root):
        text = (root / source).read_text(encoding="utf-8")
        for number, target in links(text):
            path, anchor = resolve(root, source, target)
            if path is None:
                continue
            if not path.exists():
                broken.append(f"{source}:{number}: {target}")
                continue
            if anchor and path.is_file() and path.suffix == ".md":
                if path not in texts:
                    texts[path] = path.read_text(encoding="utf-8")
                if anchor.lower() not in anchors(texts[path]):
                    broken.append(f"{source}:{number}: {target}")
    return broken


def linked_files(root: Path, source: str) -> set[str]:
    """Repo-relative paths of the files that one Markdown file links to."""
    found = set()
    for _, target in links((root / source).read_text(encoding="utf-8")):
        path, _ = resolve(root, source, target)
        if path is not None and path.is_file():
            found.add(path.relative_to(root).as_posix())
    return found


def backticked_paths(text: str) -> list[str]:
    """Words inside code spans that look like repo paths: a `/` or a known file suffix, and
    no placeholder, glob, home folder, variable or URL."""
    paths = []
    for _, line in unfenced_lines(text):
        for match in CODE_SPAN.finditer(line):
            for word in match.group(2).split():
                if re.search(r"[<>*~$:{}()\[\]=|]", word) or word.startswith("-"):
                    continue
                if "/" in word or word.endswith(PATH_SUFFIXES):
                    paths.append(word.rstrip("/"))
    return paths


def code_env_names(root: Path) -> set[str]:
    names = set()
    for folder in ENV_SOURCES:
        for path in sorted((root / folder).rglob("*")):
            if path.suffix == ".py":
                names.update(ENV_LITERAL.findall(path.read_text(encoding="utf-8")))
            elif path.suffix == ".sh":
                names.update(ENV_SHELL.findall(path.read_text(encoding="utf-8")))
    return names


def specs_traces(root: Path) -> list[str]:
    """`file` for each file under the specs folder and `file:line` for each line of any other
    text file that names it, a plan or a task number; hidden folders at the root are tools'."""
    found = []
    for rel in candidate_files(root):
        if rel.startswith(SPECS_FOLDER + "/"):
            found.append(rel)
            continue
        if rel.startswith("."):
            continue
        try:
            lines = (root / rel).read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        found += [f"{rel}:{number}" for number, line in enumerate(lines, start=1)
                  if SPECS_TRACE.search(line)]
    return found


def _process_scope(root: Path) -> list[str]:
    return [rel for rel in markdown_files(root)
            if rel.startswith("docs/") or Path(rel).name in ("README.md", "AGENTS.md")]


def test_every_relative_link_resolves():
    broken = broken_links(ROOT)
    assert broken == [], "\n".join(broken)


def test_every_docs_page_is_in_the_docs_index():
    index = "docs/README.md"
    assert (ROOT / index).is_file(), f"{index} is missing"
    linked = linked_files(ROOT, index)
    pages = [rel for rel in markdown_files(ROOT) if rel.startswith("docs/") and rel != index]
    missing = [rel for rel in pages if rel not in linked]
    assert missing == [], "not linked from docs/README.md:\n" + "\n".join(missing)


def test_every_component_readme_is_linked_from_the_root_readme():
    linked = linked_files(ROOT, "README.md")
    missing = [rel for rel in COMPONENT_READMES if rel not in linked]
    assert missing == [], "not linked from README.md:\n" + "\n".join(missing)


def test_agents_md_is_short_and_names_only_real_paths():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert len(text.splitlines()) <= AGENTS_MAX_LINES
    missing = [path for path in backticked_paths(text) if not (ROOT / path).exists()]
    assert missing == [], "AGENTS.md names missing paths:\n" + "\n".join(missing)


def test_no_claude_local_md_is_committed():
    assert [rel for rel in candidate_files(ROOT) if Path(rel).name == "CLAUDE.local.md"] == []


def test_no_long_dash_in_markdown():
    hits = [f"{rel}:{number}" for rel in markdown_files(ROOT)
            for number, line in enumerate((ROOT / rel).read_text(encoding="utf-8")
                                          .splitlines(), start=1)
            if LONG_DASHES.search(line)]
    assert hits == [], "\n".join(hits)


def test_no_process_words_in_the_docs():
    hits = [f"{rel}:{number}: {pattern.pattern}" for rel in _process_scope(ROOT)
            for number, line in enumerate((ROOT / rel).read_text(encoding="utf-8")
                                          .splitlines(), start=1)
            for pattern in PROCESS_WORDS if pattern.search(line)]
    assert hits == [], "\n".join(hits)


def test_no_specs_folder_or_links():
    traces = specs_traces(ROOT)
    assert traces == [], "\n".join(traces)


def test_configuration_lists_exactly_the_variables_the_code_reads():
    doc = ROOT / CONFIGURATION
    assert doc.is_file(), f"{CONFIGURATION} is missing"
    documented = set(ENV_NAME.findall(doc.read_text(encoding="utf-8")))
    read = code_env_names(ROOT)
    assert sorted(read - documented) == [], "read by the code, not documented"
    assert sorted(documented - read) == [], "documented, not read by the code"


def _git_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    return path


def test_slug_follows_github():
    assert slug("Run the server side locally") == "run-the-server-side-locally"
    assert slug("`mooring pair` and the [CLI](cli.md)") == "mooring-pair-and-the-cli"
    assert slug("1. Database") == "1-database"
    assert slug("Agent to core: frames, spool") == "agent-to-core-frames-spool"


def test_link_check_catches_missing_files_and_anchors(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / "docs" / "a.md").write_text(
        "# A\n\n## Two words\n\n## Two words\n\n"
        "[ok](b.md) [ok](#two-words) [ok](#two-words-1) [ok](../README.md#top)\n"
        "[gone](missing.md) [bad](#nowhere) [bad](b.md#nope) [web](https://example.com/x)\n"
        "`[code](missing.md)`\n```\n[fenced](missing.md)\n```\n")
    (repo / "docs" / "b.md").write_text("# B\n")
    (repo / "README.md").write_text("# Top\n")
    assert broken_links(repo) == ["docs/a.md:8: missing.md", "docs/a.md:8: #nowhere",
                                  "docs/a.md:8: b.md#nope"]


def test_backticked_paths_skip_placeholders_and_urls():
    text = ("Run `scripts/test_db.sh start wm-<name>-pg <port>` and `uv run pytest tests/ -q`;"
            " see `db/schema.sql`, `~/.claude`, `wm-test-*`, `snake_case`, `cs-<id>`,"
            " `postgresql://postgres:test@127.0.0.1:<port>/postgres`.")
    assert backticked_paths(text) == ["scripts/test_db.sh", "tests", "db/schema.sql"]


def test_env_names_come_from_literals_and_shell_expansions(tmp_path):
    source = tmp_path / "agent" / "wm_agent"
    source.mkdir(parents=True)
    (source / "a.py").write_text('KEY = "WM_ONE"\nos.environ.get(\'WM_TWO\')\nWM = "__WM__"\n'
                                 "# WM_COMMENT is prose\n")
    (source / "hook.sh").write_text('spool=${WM_THREE:-}\necho "$WM_FOUR"\n')
    assert code_env_names(tmp_path) == {"WM_ONE", "WM_TWO", "WM_THREE", "WM_FOUR"}


def test_specs_guard_catches_a_new_folder(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / SPECS_FOLDER).mkdir()
    (repo / SPECS_FOLDER / "x.md").write_text("# X\n")
    (repo / "README.md").write_text(f"# Top\n\n[x]({SPECS_FOLDER}/x.md)\n")
    (repo / "a.py").write_text(f"# Task {3} of the work\nx = 1  # clean\n")
    (repo / ".tool").mkdir()
    (repo / ".tool" / "n.md").write_text(f"{SPECS_FOLDER}\n")
    assert specs_traces(repo) == ["README.md:3", "a.py:1", f"{SPECS_FOLDER}/x.md"]
