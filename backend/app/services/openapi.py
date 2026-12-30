import json
import re

import yaml

from .gateway import METHODS

MAX_SPEC = 500_000


class NoAlias(yaml.SafeLoader):
    """YAML aliases allow 'billion laughs' expansion; specs do not need them."""
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not allowed")
        return super().compose_node(parent, index)


def load(text: str) -> dict:
    if len(text) > MAX_SPEC:
        raise ValueError("Spec is larger than 500 KB.")
    try:
        doc = json.loads(text) if text.lstrip().startswith("{") else yaml.load(text, Loader=NoAlias)
    except (ValueError, yaml.YAMLError, RecursionError):
        raise ValueError("Could not parse the file as JSON or YAML.")
    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict):
        raise ValueError("This does not look like an OpenAPI document (no paths).")
    return doc


def deref(doc, node):
    for _ in range(5):
        if not (isinstance(node, dict) and str(node.get("$ref", "")).startswith("#/")):
            break
        target = doc
        for part in node["$ref"][2:].split("/"):
            target = target.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(target, dict) else {}
        node = target
    return node if isinstance(node, dict) else {}


def parse(text: str) -> dict:
    """Turn an OpenAPI 3 (or Swagger 2) document into our publish form. Nothing is fetched."""
    doc = load(text)
    info = doc.get("info") or {}
    base = ""
    if doc.get("servers"):
        base = str(deref(doc, doc["servers"][0]).get("url", ""))
    elif doc.get("host"):
        base = f"https://{doc['host']}{doc.get('basePath', '')}"
    endpoints = []
    for path, item in list(doc["paths"].items())[:100]:
        item = deref(doc, item)
        shared = item.get("parameters") or []
        for method, op in item.items():
            if method.upper() not in METHODS or not isinstance(op, dict):
                continue
            params = []
            for p in [*shared, *(op.get("parameters") or [])][:40]:
                p = deref(doc, p)
                if p.get("in") not in ("path", "query"):
                    continue
                schema = deref(doc, p.get("schema"))
                params.append({"name": str(p.get("name", ""))[:60], "in": p["in"], "required": bool(p.get("required")),
                               "type": str(schema.get("type") or p.get("type") or "string")[:20],
                               "description": str(p.get("description") or "")[:200]})
            sample, errors = "", []
            for code, resp in (op.get("responses") or {}).items():
                resp = deref(doc, resp)
                code = str(code)
                if code.startswith("2") and not sample:
                    media = (resp.get("content") or {}).get("application/json") or {}
                    example = media.get("example")
                    if example is None:
                        for ex in (media.get("examples") or {}).values():
                            example = deref(doc, ex).get("value")
                            break
                    if example is not None:
                        sample = json.dumps(example, indent=2, default=str)[:5000]
                elif re.fullmatch(r"[45]\d\d", code):
                    errors.append({"status": int(code), "meaning": str(resp.get("description") or "")[:200]})
            endpoints.append({"method": method.upper(), "path": str(path)[:300], "params": params,
                              "summary": str(op.get("summary") or op.get("operationId") or "")[:200],
                              "sample_response": sample, "errors": errors[:15]})
    return {"name": str(info.get("title") or "")[:80], "description": str(info.get("description") or "")[:5000],
            "base_url": base, "endpoints": endpoints[:100]}
