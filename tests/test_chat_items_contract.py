"""The agent's chat item constants and the panel's are one list."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "agent" / "wm_agent" / "chat_items.py"
TYPESCRIPT = ROOT / "panel" / "web" / "src" / "chat" / "items.ts"
LISTS = ("KINDS", "TOOL_KINDS", "STATUSES", "OPS", "NOTICE_KINDS", "TODO_STATUSES",
         "FACT_KEYS")
NUMBERS = ("TEXT_MAX_CHARS",)
COMMON = "COMMON_FIELDS"
PER_KIND = "KIND_FIELDS"


def python_values() -> dict[str, object]:
    found = {}
    for node in ast.parse(PYTHON.read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in LISTS:
                found[name] = ast.literal_eval(node.value)
            elif name in NUMBERS:
                found[name] = eval(ast.unparse(node.value), {"__builtins__": {}})
    return found


def python_fields() -> tuple[tuple[str, ...], dict[str, tuple[str, ...]]]:
    found = {}
    for node in ast.parse(PYTHON.read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in (COMMON, PER_KIND):
                found[node.targets[0].id] = ast.literal_eval(node.value)
    return found[COMMON], found[PER_KIND]


def typescript_fields() -> tuple[tuple[str, ...], dict[str, tuple[str, ...]]]:
    text = TYPESCRIPT.read_text()
    common = re.search(rf"export const {COMMON}\s*=\s*\[([^\]]*)\]\s*as const", text)
    per_kind = re.search(rf"export const {PER_KIND}\s*=\s*\{{(.*?)\}}\s*as const", text, re.DOTALL)
    assert common and per_kind, f"{TYPESCRIPT.name} lacks {COMMON} or {PER_KIND}"
    quoted = re.compile(r"""['"]([^'"]*)['"]""")
    kinds = {name: tuple(quoted.findall(body))
             for name, body in re.findall(r"(\w+):\s*\[([^\]]*)\]", per_kind.group(1))}
    return tuple(quoted.findall(common.group(1))), kinds


def typescript_values() -> dict[str, object]:
    text = TYPESCRIPT.read_text()
    found = {}
    for name in LISTS:
        match = re.search(rf"export const {name}\s*=\s*\[([^\]]*)\]\s*as const", text)
        assert match, f"{TYPESCRIPT.name} has no `export const {name} = [...] as const`"
        found[name] = tuple(re.findall(r"""['"]([^'"]*)['"]""", match.group(1)))
    for name in NUMBERS:
        match = re.search(rf"export const {name}\s*=\s*([0-9* ]+?)\s*$", text, re.MULTILINE)
        assert match, f"{TYPESCRIPT.name} has no `export const {name} = <number>`"
        found[name] = eval(match.group(1), {"__builtins__": {}})
    return found


def test_python_and_typescript_constants_match():
    python, typescript = python_values(), typescript_values()
    assert set(python) == set(LISTS + NUMBERS)
    for name in LISTS + NUMBERS:
        assert python[name] == typescript[name], name


def test_python_and_typescript_fields_match():
    assert python_fields() == typescript_fields()
