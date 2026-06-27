"""Inner execution script — runs INSIDE a headless Blender instance.

Invoked via:
    blender [session.blend] --background --python scripts/_bpy_execute_inner.py \\
        -- /path/to/code.py /path/to/session.blend /path/to/result.json

Loads the session blend file if provided as a positional Blender arg
(before --background).
Executes the user code with stdout and stderr captured to StringIO.
Saves the current scene back to blend_save so session state persists.
Writes a JSON dict {status, output} to result_file.
Prints BPY_EXEC_OK on success (outer script checks for this line).
Prints BPY_EXEC_ERROR: <msg> to stderr and exits 1 on unexpected failure.
"""

from __future__ import annotations

import io
import json
import sys
import traceback


def main() -> None:
    import bpy  # noqa: PLC0415

    code_file = sys.argv[-3]
    blend_save = sys.argv[-2]
    result_file = sys.argv[-1]

    code = open(code_file, encoding="utf-8").read()  # noqa: WPS515

    captured_out = io.StringIO()
    captured_err = io.StringIO()
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = captured_out, captured_err

    status = "success"
    exc_text = ""
    try:
        exec(compile(code, "<execute_bpy>", "exec"), {})  # noqa: S102
    except Exception:
        status = "error"
        exc_text = traceback.format_exc()
    finally:
        sys.stdout, sys.stderr = old_stdout, old_stderr

    stdout_val = captured_out.getvalue()
    stderr_val = captured_err.getvalue()

    parts: list[str] = []
    if stdout_val:
        parts.append(stdout_val)
    if stderr_val:
        parts.append("[stderr]\n" + stderr_val)
    if exc_text:
        parts.append("[traceback]\n" + exc_text)
    output = "\n".join(parts).strip()

    try:
        bpy.ops.wm.save_as_mainfile(filepath=blend_save)
    except Exception as save_exc:
        output = (output + f"\n[warning] could not save session: {save_exc}").strip()

    result: dict[str, str] = {"status": status, "output": output}
    with open(result_file, "w", encoding="utf-8") as fh:
        json.dump(result, fh)

    print(f"BPY_EXEC_OK status={status}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"BPY_EXEC_ERROR: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
