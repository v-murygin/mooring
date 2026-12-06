"""The part of JSON Schema draft-07 that Codex's generated schema uses: `type`, `enum`, `const`,
`properties`, `required`, `additionalProperties`, `items`, `oneOf`, `anyOf`, `allOf`, local
`$ref`, `minimum` and `minLength`. `format`, `default` and `description` are not checked."""
import json
from pathlib import Path

TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}
KNOWN = {"type", "enum", "const", "properties", "required", "additionalProperties", "items",
         "oneOf", "anyOf", "allOf", "$ref", "minimum", "minLength", "format", "default",
         "description", "title", "$schema", "definitions"}


class Schema:
    def __init__(self, path: Path):
        self.root = json.loads(path.read_text(encoding="utf-8"))
        self.name = path.name

    def has(self, definition: str) -> bool:
        try:
            self._ref(f"#/definitions/{definition}")
        except KeyError:
            return False
        return True

    def errors(self, value, definition: str) -> list[str]:
        """`value` checked against `#/definitions/<definition>`, such as `ClientRequest` or
        `v2/ThreadStartResponse`."""
        return self._check(self._ref(f"#/definitions/{definition}"), value, "$")

    def _ref(self, ref: str) -> dict:
        assert ref.startswith("#/"), ref
        node = self.root
        for part in ref[2:].split("/"):
            node = node[part]
        return node

    def _check(self, schema, value, where: str) -> list[str]:
        if schema is True:
            return []
        if schema is False:
            return [f"{where}: nothing is allowed"]
        unknown = set(schema) - KNOWN
        assert not unknown, f"{self.name}: unsupported keywords {unknown}"
        if "$ref" in schema:
            return self._check(self._ref(schema["$ref"]), value, where)
        errors: list[str] = []
        types = schema.get("type")
        if types is not None:
            types = [types] if isinstance(types, str) else types
            if not any(TYPES[t](value) for t in types):
                return [f"{where}: {json.dumps(value)[:80]} is not {types}"]
        if "enum" in schema and value not in schema["enum"]:
            return [f"{where}: {json.dumps(value)[:80]} not in {schema['enum']}"]
        if "const" in schema and value != schema["const"]:
            return [f"{where}: not {schema['const']!r}"]
        if "minimum" in schema and TYPES["number"](value) and value < schema["minimum"]:
            errors.append(f"{where}: below {schema['minimum']}")
        if "minLength" in schema and isinstance(value, str) and len(value) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']}")
        if isinstance(value, dict):
            errors += self._object(schema, value, where)
        if isinstance(value, list) and "items" in schema:
            for i, item in enumerate(value):
                errors += self._check(schema["items"], item, f"{where}[{i}]")
        for sub in schema.get("allOf", []):
            errors += self._check(sub, value, where)
        if "anyOf" in schema and all(self._check(s, value, where) for s in schema["anyOf"]):
            errors.append(f"{where}: matches none of anyOf")
        if "oneOf" in schema:
            matched = sum(1 for s in schema["oneOf"] if not self._check(s, value, where))
            if matched != 1:
                errors.append(f"{where}: matches {matched} of oneOf, not 1")
        return errors

    def _object(self, schema: dict, value: dict, where: str) -> list[str]:
        errors = [f"{where}: no {key}" for key in schema.get("required", []) if key not in value]
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in properties:
                errors += self._check(properties[key], item, f"{where}.{key}")
            else:
                errors += self._check(extra, item, f"{where}.{key}")
        return errors
