"""Unit tests for scripts/eval_hallucination.py — no services, no Blender required."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.eval_hallucination import (
    HallucinatedSymbol,
    IndexNotBuiltError,
    ScriptVerdict,
    _should_check,
    check_script,
    extract_bpy_refs,
    load_symbol_index,
)


def _write_index(tmp_path: Path, symbols: list[str]) -> Path:
    index_path = tmp_path / "introspected_chunks.json"
    index_path.write_text(
        json.dumps([{"symbol_name": s} for s in symbols]), encoding="utf-8"
    )
    return index_path


# ---------------------------------------------------------------------------
# load_symbol_index
# ---------------------------------------------------------------------------


def test_load_symbol_index_missing_file(tmp_path: Path) -> None:
    with pytest.raises(IndexNotBuiltError) as exc_info:
        load_symbol_index(tmp_path / "nonexistent.json")
    assert "make introspect" in str(exc_info.value)


def test_load_symbol_index_returns_correct_set(tmp_path: Path) -> None:
    symbols = [
        "bpy.ops.mesh.primitive_cube_add",
        "bpy.types.Mesh",
        "bpy.props.IntProperty",
    ]
    result = load_symbol_index(_write_index(tmp_path, symbols))
    assert "bpy.ops.mesh.primitive_cube_add" in result
    assert "bpy.types.Mesh" in result
    assert "bpy.props.IntProperty" in result


def test_load_symbol_index_skips_entries_without_symbol_name(tmp_path: Path) -> None:
    index_path = tmp_path / "introspected_chunks.json"
    index_path.write_text(
        json.dumps(
            [
                {"symbol_name": "bpy.ops.mesh.primitive_cube_add"},
                {"text": "some corpus chunk with no symbol_name"},
            ]
        ),
        encoding="utf-8",
    )
    result = load_symbol_index(index_path)
    assert result == frozenset({"bpy.ops.mesh.primitive_cube_add"})


def test_load_symbol_index_is_frozenset(tmp_path: Path) -> None:
    path = _write_index(tmp_path, ["bpy.ops.mesh.primitive_cube_add"])
    result = load_symbol_index(path)
    assert isinstance(result, frozenset)


# ---------------------------------------------------------------------------
# extract_bpy_refs
# ---------------------------------------------------------------------------


def test_extract_bpy_refs_ops_call() -> None:
    source = "bpy.ops.mesh.primitive_cube_add(size=2.0)"
    result = extract_bpy_refs(source)
    assert ("bpy.ops.mesh.primitive_cube_add", 1) in result


def test_extract_bpy_refs_types_reference() -> None:
    source = "obj = bpy.types.Object"
    result = extract_bpy_refs(source)
    assert ("bpy.types.Object", 1) in result


def test_extract_bpy_refs_data_access_included() -> None:
    source = "objs = bpy.data.objects"
    result = extract_bpy_refs(source)
    assert ("bpy.data.objects", 1) in result
    assert _should_check("bpy.data.objects") is False


def test_extract_bpy_refs_subscript_chain() -> None:
    source = 'bpy.data.objects["Cube"].modifiers'
    result = extract_bpy_refs(source)
    symbols = [sym for sym, _ in result]
    assert "bpy.data.objects" in symbols
    assert not any(s.startswith("bpy.data.objects[") for s in symbols)


def test_extract_bpy_refs_multiline() -> None:
    source = "x = 1\nbpy.ops.mesh.primitive_cube_add()\ny = 2"
    result = extract_bpy_refs(source)
    assert ("bpy.ops.mesh.primitive_cube_add", 2) in result


def test_extract_bpy_refs_syntax_error() -> None:
    source = "def foo(: invalid syntax"
    result = extract_bpy_refs(source)
    assert result == []


# ---------------------------------------------------------------------------
# _should_check
# ---------------------------------------------------------------------------


def test_should_check_ops_true() -> None:
    assert _should_check("bpy.ops.mesh.primitive_cube_add") is True


def test_should_check_types_true() -> None:
    assert _should_check("bpy.types.Mesh") is True


def test_should_check_props_true() -> None:
    assert _should_check("bpy.props.IntProperty") is True


def test_should_check_utils_true() -> None:
    assert _should_check("bpy.utils.register_class") is True


def test_should_check_data_false() -> None:
    assert _should_check("bpy.data.objects") is False


def test_should_check_context_false() -> None:
    assert _should_check("bpy.context.scene") is False


# ---------------------------------------------------------------------------
# check_script
# ---------------------------------------------------------------------------


def test_check_script_clean(tmp_path: Path) -> None:
    symbols = ["bpy.ops.mesh.primitive_cube_add", "bpy.types.Mesh"]
    index = load_symbol_index(_write_index(tmp_path, symbols))
    source = "bpy.ops.mesh.primitive_cube_add()\nbpy.data.objects['X']"
    verdict = check_script("task_001", source, index)
    assert verdict.status == "clean"
    assert verdict.hallucinations == ()


def test_check_script_hallucinated(tmp_path: Path) -> None:
    symbols = ["bpy.ops.mesh.primitive_cube_add"]
    index = load_symbol_index(_write_index(tmp_path, symbols))
    source = "bpy.ops.fake_operator.nonexistent()"
    verdict = check_script("task_x", source, index)
    assert verdict.status == "hallucinated"
    assert len(verdict.hallucinations) == 1
    assert verdict.hallucinations[0].symbol == "bpy.ops.fake_operator.nonexistent"
    assert verdict.hallucinations[0].task_id == "task_x"


def test_check_script_reports_line_number(tmp_path: Path) -> None:
    index = load_symbol_index(_write_index(tmp_path, []))
    source = "\n\nbpy.ops.fake_operator.nonexistent()"
    verdict = check_script("task_x", source, index)
    assert verdict.hallucinations[0].line == 3


def test_check_script_multiple_hallucinations(tmp_path: Path) -> None:
    index = load_symbol_index(_write_index(tmp_path, []))
    source = "bpy.ops.fake_a.foo()\nbpy.ops.fake_b.bar()"
    verdict = check_script("task_x", source, index)
    assert len(verdict.hallucinations) == 2


def test_check_script_data_access_not_flagged(tmp_path: Path) -> None:
    index = load_symbol_index(_write_index(tmp_path, []))
    source = "bpy.data.objects['Cube']"
    verdict = check_script("task_x", source, index)
    assert verdict.status == "clean"


def test_check_script_verdict_is_frozen(tmp_path: Path) -> None:
    index = load_symbol_index(_write_index(tmp_path, []))
    verdict = check_script("task_x", "", index)
    assert isinstance(verdict, ScriptVerdict)
    with pytest.raises((AttributeError, TypeError)):
        verdict.status = "hallucinated"  # type: ignore[misc]


def test_hallucinated_symbol_is_frozen() -> None:
    h = HallucinatedSymbol(symbol="bpy.ops.fake.x", line=1, task_id="t")
    with pytest.raises((AttributeError, TypeError)):
        h.symbol = "other"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# main() smoke test
# ---------------------------------------------------------------------------


def test_main_exits_0_when_all_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    symbols = ["bpy.ops.mesh.primitive_cube_add"]
    index_file = _write_index(tmp_path, symbols)

    golden_dir = tmp_path / "golden"
    golden_dir.mkdir()
    task_yaml = golden_dir / "task_001.yaml"
    task_yaml.write_text(
        "id: task_001\n"
        "reference_script: |\n"
        "  import bpy\n"
        "  bpy.ops.mesh.primitive_cube_add()\n",
        encoding="utf-8",
    )

    from scripts.eval_hallucination import main

    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "--index-file",
                str(index_file),
                "--golden-dir",
                str(golden_dir),
            ]
        )
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "1/1 scripts clean" in captured.out


def test_main_exits_2_when_index_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.eval_hallucination import main

    with pytest.raises(SystemExit) as exc_info:
        main(["--index-file", str(tmp_path / "nonexistent.json")])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "make introspect" in captured.err


def test_main_exits_1_when_hallucination_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    index_file = _write_index(tmp_path, [])

    golden_dir = tmp_path / "golden"
    golden_dir.mkdir()
    task_yaml = golden_dir / "task_001.yaml"
    task_yaml.write_text(
        "id: task_001\n"
        "reference_script: |\n"
        "  import bpy\n"
        "  bpy.ops.fake_operator.nonexistent()\n",
        encoding="utf-8",
    )

    from scripts.eval_hallucination import main

    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "--index-file",
                str(index_file),
                "--golden-dir",
                str(golden_dir),
            ]
        )
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "0/1 scripts clean" in captured.out
