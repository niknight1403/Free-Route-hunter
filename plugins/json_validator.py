from __future__ import annotations

import json
import re
from typing import Any, Callable

try:
    import jsonschema
except ImportError:
    jsonschema = None


class SchemaValidationError(ValueError):
    """Raised when a model response is not valid JSON or misses its schema."""


def extract_json_payload(raw_text: str) -> str:
    text = raw_text.strip()
    if not text:
        raise SchemaValidationError("Empty model response; no JSON found.")

    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()

    starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
    if not starts:
        raise SchemaValidationError("No JSON object or array found.")

    start = min(starts)
    stack: list[str] = []
    in_string = False
    escaped = False
    pairs = {"}": "{", "]": "["}

    for index in range(start, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_string:
            escaped = True
            continue
        if char == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if char in "{[":
            stack.append(char)
        elif char in "}]":
            if not stack or stack[-1] != pairs[char]:
                raise SchemaValidationError("Mismatched JSON brackets in response.")
            stack.pop()
            if not stack:
                return text[start : index + 1]

    raise SchemaValidationError("Unbalanced JSON brackets in response.")


def repair_json_string(candidate: str) -> str:
    fixed = re.sub(r",\s*([}\]])", r"\1", candidate.strip())
    try:
        json.loads(fixed)
        return fixed
    except json.JSONDecodeError:
        pass

    fixed = re.sub(r"(?<!\\)'([^'\\]*(?:\\.[^'\\]*)*)'\s*:", r'"\1":', fixed)
    fixed = re.sub(r":\s*'([^'\\]*(?:\\.[^'\\]*)*)'", r': "\1"', fixed)
    return re.sub(r",\s*([}\]])", r"\1", fixed)


def validate_against_schema(data: Any, schema: dict[str, Any] | None) -> None:
    if not schema:
        return

    if jsonschema is not None:
        try:
            jsonschema.validate(instance=data, schema=schema)
            return
        except jsonschema.ValidationError as exc:
            raise SchemaValidationError(f"JSON Schema mismatch: {exc.message}") from exc

    expected_type = schema.get("type")
    type_map: dict[str, tuple[type, ...]] = {
        "object": (dict,),
        "array": (list,),
        "string": (str,),
        "number": (int, float),
        "integer": (int,),
        "boolean": (bool,),
    }
    if expected_type in type_map:
        valid_types = type_map[expected_type]
        if not isinstance(data, valid_types) or (expected_type == "integer" and isinstance(data, bool)):
            raise SchemaValidationError(f"Expected {expected_type}, got {type(data).__name__}.")

    if isinstance(data, dict):
        missing = [key for key in schema.get("required", []) if key not in data]
        if missing:
            raise SchemaValidationError(f"Missing required keys: {', '.join(missing)}")


def validate_and_repair(
    raw_output: str,
    schema: dict[str, Any] | None = None,
    repair_callback: Callable[[str, str], str] | None = None,
    max_repair_attempts: int = 2,
) -> dict[str, Any]:
    current_text = raw_output
    repaired = False
    last_error = "Invalid JSON response."

    for attempt in range(max(0, max_repair_attempts) + 1):
        try:
            extracted = extract_json_payload(current_text)
            try:
                data = json.loads(extracted)
            except json.JSONDecodeError:
                data = json.loads(repair_json_string(extracted))
                repaired = True
            validate_against_schema(data, schema)
            return {"valid": True, "repaired": repaired, "attempts": attempt + 1, "data": data, "error": None}
        except (SchemaValidationError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            if repair_callback is None or attempt >= max_repair_attempts:
                break
            current_text = repair_callback(current_text, last_error)
            repaired = True

    return {
        "valid": False,
        "repaired": repaired,
        "attempts": max(0, max_repair_attempts) + 1,
        "data": None,
        "error": last_error,
    }
