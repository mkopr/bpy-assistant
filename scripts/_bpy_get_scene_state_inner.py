"""Inner scene-state script — runs INSIDE a headless Blender instance.

Invoked via:
    blender [session.blend] --background \
        --python scripts/_bpy_get_scene_state_inner.py \
        -- /path/to/result.json

Reads the current bpy.data.objects collection and writes a compact JSON
dict {objects: [{name, type, materials}]} to result_file.
Prints SCENE_STATE_OK n_objects=N on success.
Prints SCENE_STATE_ERROR: <msg> to stderr and exits 1 on unexpected failure.
"""

from __future__ import annotations

import json
import sys
import traceback


def main() -> None:
    import bpy  # noqa: PLC0415

    result_file = sys.argv[-1]

    objects = []
    for obj in bpy.data.objects:
        materials = [
            slot.material.name if slot.material else None for slot in obj.material_slots
        ]
        objects.append(
            {
                "name": obj.name,
                "type": obj.type,
                "materials": materials,
            }
        )

    result: dict[str, list[dict[str, object]]] = {"objects": objects}
    with open(result_file, "w", encoding="utf-8") as fh:
        json.dump(result, fh)

    print(f"SCENE_STATE_OK n_objects={len(objects)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"SCENE_STATE_ERROR: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
