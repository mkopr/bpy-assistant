"""Inner introspection script — runs INSIDE a headless Blender instance.

Invoked via:
    blender --background --python scripts/_bpy_introspect_inner.py -- /path/to/out.json

Writes a JSON array of raw entry dicts to the output path, then prints:
    INTROSPECT_OK {n_entries} {version}

On any failure, prints to stderr:
    INTROSPECT_ERROR: {msg}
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


def _walk_types(bpy: ModuleType) -> list[dict]:
    entries: list[dict] = []
    for name in sorted(dir(bpy.types)):
        cls = getattr(bpy.types, name, None)
        if cls is None or not hasattr(cls, "bl_rna"):
            continue
        rna = cls.bl_rna
        props: list[dict] = []
        try:
            for p in rna.properties:
                props.append(
                    {
                        "name": p.identifier,
                        "type": p.type,
                        "description": p.description or "",
                    }
                )
        except Exception:
            pass
        funcs: list[dict] = []
        try:
            for f in rna.functions:
                params: list[dict] = []
                for p in f.parameters:
                    params.append(
                        {
                            "name": p.identifier,
                            "type": p.type,
                            "description": p.description or "",
                        }
                    )
                funcs.append(
                    {
                        "name": f.identifier,
                        "description": f.description or "",
                        "parameters": params,
                    }
                )
        except Exception:
            pass
        entries.append(
            {
                "section": "bpy.types",
                "name": name,
                "doc": getattr(rna, "description", "") or "",
                "properties": props,
                "functions": funcs,
            }
        )
    return entries


def _walk_ops(bpy: ModuleType) -> list[dict]:
    entries: list[dict] = []
    for mod_name in sorted(dir(bpy.ops)):
        mod = getattr(bpy.ops, mod_name, None)
        if mod is None:
            continue
        for op_name in sorted(dir(mod)):
            if op_name.startswith("_"):
                continue
            op = getattr(mod, op_name, None)
            if op is None:
                continue
            full_name = f"{mod_name}.{op_name}"
            doc = ""
            params: list[dict] = []
            try:
                rna = op.get_rna_type()
                doc = getattr(rna, "description", "") or ""
                for p in rna.properties:
                    if p.identifier == "rna_type":
                        continue
                    params.append(
                        {
                            "name": p.identifier,
                            "type": p.type,
                            "description": p.description or "",
                        }
                    )
            except Exception:
                pass
            entries.append(
                {
                    "section": "bpy.ops",
                    "name": full_name,
                    "doc": doc,
                    "parameters": params,
                }
            )
    return entries


def _walk_props(bpy: ModuleType) -> list[dict]:
    entries: list[dict] = []
    for name in sorted(dir(bpy.props)):
        if name.startswith("_"):
            continue
        fn = getattr(bpy.props, name, None)
        if fn is None or not callable(fn):
            continue
        try:
            sig = str(inspect.signature(fn))
        except (ValueError, TypeError):
            sig = "()"
        entries.append(
            {
                "section": "bpy.props",
                "name": name,
                "signature": sig,
                "doc": getattr(fn, "__doc__", "") or "",
            }
        )
    return entries


def _walk_utils(bpy: ModuleType) -> list[dict]:
    entries: list[dict] = []
    for name in sorted(dir(bpy.utils)):
        if name.startswith("_"):
            continue
        fn = getattr(bpy.utils, name, None)
        if fn is None or not callable(fn):
            continue
        try:
            sig = str(inspect.signature(fn))
        except (ValueError, TypeError):
            sig = "()"
        entries.append(
            {
                "section": "bpy.utils",
                "name": name,
                "signature": sig,
                "doc": getattr(fn, "__doc__", "") or "",
            }
        )
    return entries


def main() -> None:
    import bpy  # noqa: PLC0415  # only available inside Blender

    output_path = sys.argv[-1]

    version_full = bpy.app.version_string.strip()
    match = re.match(r"(\d+\.\d+)", version_full)
    version = match.group(1) if match else version_full

    entries: list[dict] = []
    entries.extend(_walk_types(bpy))
    entries.extend(_walk_ops(bpy))
    entries.extend(_walk_props(bpy))
    entries.extend(_walk_utils(bpy))

    for entry in entries:
        entry["version"] = version

    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(entries, fh)

    print(f"INTROSPECT_OK {len(entries)} {version}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"INTROSPECT_ERROR: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
