"""Turn Pydantic output models into strict JSON schemas that every provider's structured-output mode
accepts, and parse model output back into validated objects."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

_DROP_KEYS = {
    "title",
    "default",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "pattern",
    "format",
}


class OutputValidationError(Exception):
    """The model's output was not valid JSON for the expected schema."""


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Inline $refs, require every property and forbid extra ones. Range limits are dropped from the
    schema (not every provider supports them) and enforced by Pydantic validation instead."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def convert(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return convert(defs[node["$ref"].split("/")[-1]])
            out = {k: convert(v) for k, v in node.items() if k not in _DROP_KEYS}
            if out.get("type") == "object" and "properties" in out:
                out["required"] = list(out["properties"].keys())
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [convert(v) for v in node]
        return node

    return convert(raw)


def extract_json(text: str) -> Any:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise OutputValidationError("Model output was not valid JSON")


def parse_output[T: BaseModel](model: type[T], text: str) -> T:
    data = extract_json(text)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise OutputValidationError(f"Model output did not match {model.__name__}: {exc.errors()[:3]}") from exc
