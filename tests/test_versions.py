import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = ("agent", "core", "panel", "telegram")
XCCONFIG = ROOT / "mac" / "Config" / "Version.xcconfig"


def marketing_version(text: str) -> str:
    found = re.findall(r"^\s*MARKETING_VERSION\s*=\s*(\S+)\s*$", text, re.MULTILINE)
    where = XCCONFIG.relative_to(ROOT)
    assert len(found) == 1, f"{where} sets MARKETING_VERSION {len(found)} times"
    return found[0]


def test_all_five_versions_are_equal():
    versions = {name: tomllib.loads((ROOT / name / "pyproject.toml").read_text())["project"]
                ["version"] for name in COMPONENTS}
    versions["mac"] = marketing_version(XCCONFIG.read_text())
    assert len(set(versions.values())) == 1, versions
    assert re.fullmatch(r"\d+\.\d+\.\d+", versions["mac"])
