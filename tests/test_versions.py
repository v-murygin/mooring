import ast
import plistlib
import re
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = ("agent", "core", "panel", "telegram")
XCCONFIG = ROOT / "mac" / "Config" / "Version.xcconfig"
LAUNCHER_ID = "com.murygin.workflow-murygin.app.agent-launcher"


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


def _module_value(path: Path, name: str):
    """The expression assigned to `name` at the top of a Python module."""
    tree = ast.parse(path.read_text())
    return next(node.value for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name
                        for target in node.targets))


def agent_requirement() -> str:
    agent = ROOT / "agent" / "wm_agent"
    bundle_id = ast.literal_eval(_module_value(agent / "install.py", "APP_BUNDLE_ID"))
    expression = ast.Expression(_module_value(agent / "launcher.py", "REQUIREMENT"))
    return eval(compile(expression, "launcher.py", "eval"),
                {"install": SimpleNamespace(APP_BUNDLE_ID=bundle_id)})


def build_script_requirement() -> str:
    script = (ROOT / "scripts" / "build_mac_app.sh").read_text()
    lines = [line for line in script.splitlines()
             if re.match(r"(TEAM_ID|LAUNCHER_ID|LAUNCHER_REQUIREMENT)=", line)]
    assert len(lines) == 3, lines
    done = subprocess.run(["/bin/bash", "-c", "\n".join(lines)
                           + '\nprintf %s "$LAUNCHER_REQUIREMENT"'],
                          capture_output=True, text=True, check=True, env={})
    return done.stdout


def _swift_constant(text: str, name: str) -> str:
    return re.search(rf'static let {name} = "([^"\\]*)"', text).group(1)


def app_requirement() -> str:
    signing = ROOT / "mac" / "WMKit" / "Sources" / "WMKit" / "Signing" / "CodeRequirement.swift"
    identity = ROOT / "mac" / "WMKit" / "Sources" / "WMKit" / "App" / "AppIdentity.swift"
    text = signing.read_text()
    body = re.search(r"func developerID\(identifier: String\) -> String \{(.*?)\n    \}", text,
                     re.DOTALL).group(1)
    literal = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', body))
    suffix = re.search(r'launcherIdentifier = AppIdentity\.bundleID \+ "([^"]*)"', text).group(1)
    identifier = _swift_constant(identity.read_text(), "bundleID") + suffix
    return (literal.replace(r"\(identifier)", identifier)
            .replace(r"\(teamID)", _swift_constant(text, "teamID")).replace('\\"', '"'))


def test_the_launcher_requirement_is_the_same_string_in_the_agent_the_app_and_the_build():
    requirement = agent_requirement()
    assert requirement.startswith(f'anchor apple generic and identifier "{LAUNCHER_ID}" and ')
    assert requirement.endswith('certificate leaf[subject.OU] = "S5W3985ZD8"')
    assert app_requirement() == requirement
    assert build_script_requirement() == requirement


def test_the_launcher_is_built_with_the_identifier_the_requirement_names():
    info = ROOT / "mac" / "WMKit" / "Support" / "agent-launcher-Info.plist"
    assert plistlib.loads(info.read_bytes())["CFBundleIdentifier"] == LAUNCHER_ID
