"""A small JSON Schema checker covering the keywords the bundled schemas use."""

import re

from .util import SKILL_DIR, read_json

_TYPES = {
    "string": str, "object": dict, "array": list, "boolean": bool, "null": type(None),
}


def _type_ok(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def check(value, schema, root=None, path="$"):
    """Return a list of 'path: problem' strings. Empty means valid."""
    root = root if root is not None else schema
    errors = []
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            target = target[part]
        return check(value, target, root, path)
    if "anyOf" in schema:
        if not any(not check(value, option, root, path) for option in schema["anyOf"]):
            errors.append(f"{path}: matches none of the allowed shapes")
        return errors
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, name) for name in names):
            return [f"{path}: expected {' or '.join(names)}, got {type(value).__name__}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: text is empty or too short")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: needs at least {schema['minItems']} item(s)")
        if "items" in schema:
            for index, item in enumerate(value):
                errors += check(item, schema["items"], root, f"{path}[{index}]")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required key '{key}'")
        props = schema.get("properties", {})
        patterns = schema.get("patternProperties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                errors += check(item, props[key], root, f"{path}.{key}")
                continue
            matched = False
            for pattern, sub in patterns.items():
                if re.search(pattern, key):
                    matched = True
                    errors += check(item, sub, root, f"{path}.{key}")
            if matched:
                continue
            if extra is False:
                errors.append(f"{path}: unexpected key '{key}'")
            elif isinstance(extra, dict):
                errors += check(item, extra, root, f"{path}.{key}")
    return errors


def load(name):
    return read_json(SKILL_DIR / "schemas" / f"{name}.schema.json")


def validate(value, name):
    return check(value, load(name))
