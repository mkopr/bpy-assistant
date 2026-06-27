"""Inner introspect_api script — runs INSIDE a headless Blender instance.

Invoked via:
    blender --background --python scripts/_bpy_introspect_api_inner.py \
        -- <symbol> /path/to/out.json

Writes a compact JSON object to the output path, then prints:
    INTROSPECT_API_OK

On any failure, prints to stderr:
    INTROSPECT_API_ERROR: {msg}
and exits with code 1.

Constraints: only stdlib + bpy may be imported here.
"""

from __future__ import annotations

import inspect
import json
import re
import sys
import traceback
from types import ModuleType

_MAX_MEMBERS: int = 100


def _get_version(bpy: ModuleType) -> str:
    version_str: str = bpy.app.version_string
    match = re.match(r"(\d+\.\d+)", version_str)
    return match.group(1) if match else version_str


def _top_level(bpy: ModuleType, version: str) -> dict[str, object]:
    namespaces = sorted(f"bpy.{n}" for n in dir(bpy) if not n.startswith("_"))
    return {
        "found": True,
        "symbol": "bpy",
        "version": version,
        "namespaces": namespaces,
    }


def _types_module(bpy: ModuleType, version: str) -> dict[str, object]:
    all_members = sorted(name for name in dir(bpy.types) if not name.startswith("_"))
    count = len(all_members)
    members = all_members[:_MAX_MEMBERS]
    result: dict[str, object] = {
        "found": True,
        "symbol": "bpy.types",
        "version": version,
        "members": members,
        "count": count,
    }
    if count > _MAX_MEMBERS:
        result["truncated"] = True
    return result


def _type_entry(bpy: ModuleType, type_name: str, version: str) -> dict[str, object]:
    cls = getattr(bpy.types, type_name, None)
    if cls is None or not hasattr(cls, "bl_rna"):
        return {"found": False, "symbol": f"bpy.types.{type_name}", "version": version}
    rna = cls.bl_rna
    description: str = getattr(rna, "description", "") or ""
    properties: list[dict[str, str]] = []
    try:
        for p in rna.properties:
            if p.identifier == "rna_type":
                continue
            properties.append(
                {
                    "name": p.identifier,
                    "type": p.type,
                    "description": p.description or "",
                }
            )
    except Exception:
        pass
    functions: list[dict[str, object]] = []
    try:
        for f in rna.functions:
            params = [p.identifier for p in f.parameters]
            functions.append(
                {
                    "name": f.identifier,
                    "parameters": params,
                    "description": f.description or "",
                }
            )
    except Exception:
        pass
    return {
        "found": True,
        "symbol": f"bpy.types.{type_name}",
        "version": version,
        "description": description,
        "properties": properties[:_MAX_MEMBERS],
        "functions": functions[:_MAX_MEMBERS],
    }


def _ops_module_list(bpy: ModuleType, version: str) -> dict[str, object]:
    all_modules = sorted(name for name in dir(bpy.ops) if not name.startswith("_"))
    count = len(all_modules)
    modules = [f"bpy.ops.{m}" for m in all_modules[:_MAX_MEMBERS]]
    result: dict[str, object] = {
        "found": True,
        "symbol": "bpy.ops",
        "version": version,
        "modules": modules,
        "count": count,
    }
    if count > _MAX_MEMBERS:
        result["truncated"] = True
    return result


def _ops_submodule(bpy: ModuleType, mod_name: str, version: str) -> dict[str, object]:
    mod = getattr(bpy.ops, mod_name, None)
    if mod is None:
        return {"found": False, "symbol": f"bpy.ops.{mod_name}", "version": version}
    all_ops = sorted(name for name in dir(mod) if not name.startswith("_"))
    count = len(all_ops)
    operators = [f"bpy.ops.{mod_name}.{op}" for op in all_ops[:_MAX_MEMBERS]]
    result: dict[str, object] = {
        "found": True,
        "symbol": f"bpy.ops.{mod_name}",
        "version": version,
        "operators": operators,
        "count": count,
    }
    if count > _MAX_MEMBERS:
        result["truncated"] = True
    return result


def _op_entry(
    bpy: ModuleType, mod_name: str, op_name: str, version: str
) -> dict[str, object]:
    symbol_str = f"bpy.ops.{mod_name}.{op_name}"
    mod = getattr(bpy.ops, mod_name, None)
    if mod is None:
        return {"found": False, "symbol": symbol_str, "version": version}
    op = getattr(mod, op_name, None)
    if op is None:
        return {"found": False, "symbol": symbol_str, "version": version}
    description = ""
    parameters: list[dict[str, str]] = []
    try:
        rna = op.get_rna_type()
        description = getattr(rna, "description", "") or ""
        for p in rna.properties:
            if p.identifier == "rna_type":
                continue
            parameters.append(
                {
                    "name": p.identifier,
                    "type": p.type,
                    "description": p.description or "",
                }
            )
    except Exception:
        pass
    return {
        "found": True,
        "symbol": symbol_str,
        "version": version,
        "description": description,
        "parameters": parameters,
    }


def _props_module(bpy: ModuleType, version: str) -> dict[str, object]:
    all_members = sorted(name for name in dir(bpy.props) if not name.startswith("_"))
    count = len(all_members)
    members = [f"bpy.props.{m}" for m in all_members[:_MAX_MEMBERS]]
    result: dict[str, object] = {
        "found": True,
        "symbol": "bpy.props",
        "version": version,
        "members": members,
        "count": count,
    }
    if count > _MAX_MEMBERS:
        result["truncated"] = True
    return result


def _prop_entry(bpy: ModuleType, prop_name: str, version: str) -> dict[str, object]:
    fn = getattr(bpy.props, prop_name, None)
    if fn is None or not callable(fn):
        return {"found": False, "symbol": f"bpy.props.{prop_name}", "version": version}
    try:
        sig = str(inspect.signature(fn))
    except (ValueError, TypeError):
        sig = "(...)"
    description = (getattr(fn, "__doc__", "") or "").strip()
    return {
        "found": True,
        "symbol": f"bpy.props.{prop_name}",
        "version": version,
        "signature": f"bpy.props.{prop_name}{sig}",
        "description": description,
    }


def _utils_module(bpy: ModuleType, version: str) -> dict[str, object]:
    all_members = sorted(
        name
        for name in dir(bpy.utils)
        if not name.startswith("_") and callable(getattr(bpy.utils, name, None))
    )
    count = len(all_members)
    members = [f"bpy.utils.{m}" for m in all_members[:_MAX_MEMBERS]]
    result: dict[str, object] = {
        "found": True,
        "symbol": "bpy.utils",
        "version": version,
        "members": members,
        "count": count,
    }
    if count > _MAX_MEMBERS:
        result["truncated"] = True
    return result


def _util_entry(bpy: ModuleType, util_name: str, version: str) -> dict[str, object]:
    fn = getattr(bpy.utils, util_name, None)
    if fn is None or not callable(fn):
        return {"found": False, "symbol": f"bpy.utils.{util_name}", "version": version}
    try:
        sig = str(inspect.signature(fn))
    except (ValueError, TypeError):
        sig = "(...)"
    description = (getattr(fn, "__doc__", "") or "").strip()
    return {
        "found": True,
        "symbol": f"bpy.utils.{util_name}",
        "version": version,
        "signature": f"bpy.utils.{util_name}{sig}",
        "description": description,
    }


def _resolve(bpy: ModuleType, symbol: str, version: str) -> dict[str, object]:
    sym = symbol.strip()
    if not sym or sym == "bpy":
        return _top_level(bpy, version)
    if not sym.startswith("bpy."):
        return {"found": False, "symbol": sym, "version": version}
    parts = sym.split(".")
    if len(parts) == 2:
        ns = parts[1]
        if ns == "types":
            return _types_module(bpy, version)
        if ns == "ops":
            return _ops_module_list(bpy, version)
        if ns == "props":
            return _props_module(bpy, version)
        if ns == "utils":
            return _utils_module(bpy, version)
        obj = getattr(bpy, ns, None)
        if obj is None:
            return {"found": False, "symbol": sym, "version": version}
        members = sorted(name for name in dir(obj) if not name.startswith("_"))[
            :_MAX_MEMBERS
        ]
        return {"found": True, "symbol": sym, "version": version, "members": members}
    if len(parts) == 3:
        ns, name = parts[1], parts[2]
        if ns == "types":
            return _type_entry(bpy, name, version)
        if ns == "ops":
            return _ops_submodule(bpy, name, version)
        if ns == "props":
            return _prop_entry(bpy, name, version)
        if ns == "utils":
            return _util_entry(bpy, name, version)
    if len(parts) == 4:
        ns, mod_name, op_name = parts[1], parts[2], parts[3]
        if ns == "ops":
            return _op_entry(bpy, mod_name, op_name, version)
    # Generic fallback for unrecognized or deeper paths
    obj: object = bpy
    for part in parts[1:]:
        child = getattr(obj, part, None)
        if child is None:
            return {"found": False, "symbol": sym, "version": version}
        obj = child
    members = sorted(name for name in dir(obj) if not name.startswith("_"))[
        :_MAX_MEMBERS
    ]
    return {"found": True, "symbol": sym, "version": version, "members": members}


def main() -> None:
    import bpy  # noqa: PLC0415  # only available inside Blender

    symbol: str = sys.argv[-2]
    output_path: str = sys.argv[-1]
    version = _get_version(bpy)
    result = _resolve(bpy, symbol, version)
    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    print("INTROSPECT_API_OK")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"INTROSPECT_API_ERROR: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
