"""The example answers in `mac/Contract/`, which the agent's and the app's tests both read.

Shape rule: at every object level the key sets are equal; list elements are checked against
the fixture's first element; two non-null scalars have the same JSON type; `null` on either
side passes."""
import json
from pathlib import Path

CONTRACT_DIR = Path(__file__).resolve().parents[2] / "mac" / "Contract"


def load(name: str):
    return json.loads((CONTRACT_DIR / name).read_text())


def load_lines(name: str) -> list[dict]:
    return [json.loads(line) for line in (CONTRACT_DIR / name).read_text().splitlines()
            if line.strip()]


def _kind(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    raise TypeError(f"not a JSON value: {value!r}")


def assert_shape(actual, fixture, where: str = "$") -> None:
    if actual is None or fixture is None:
        return
    kind = _kind(fixture)
    assert _kind(actual) == kind, f"{where}: {_kind(actual)}, the contract has {kind}"
    if kind == "object":
        missing, extra = sorted(fixture.keys() - actual.keys()), sorted(actual.keys() - fixture)
        assert not missing and not extra, f"{where}: missing {missing}, extra {extra}"
        for key in fixture:
            assert_shape(actual[key], fixture[key], f"{where}.{key}")
    elif kind == "array" and fixture:
        for index, item in enumerate(actual):
            assert_shape(item, fixture[0], f"{where}[{index}]")
