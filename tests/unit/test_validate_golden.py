"""Unit tests for scripts/validate_golden.py — no services, no Blender required."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.validate_golden import collect_task_files, validate_task_file


def _make_valid_task() -> dict[str, Any]:
    return {
        "id": "task_001",
        "title": "Add a default cube to an empty scene",
        "difficulty": "simple",
        "blender_version": "4.2",
        "bpy_symbols": ["bpy.ops.mesh.primitive_cube_add"],
        "steps": ["1. Add a cube."],
        "assertions": [
            {
                "step": 1,
                "description": "Cube exists",
                "expression": "len(bpy.data.objects) == 1",
            }
        ],
        "reference_script": "import bpy\nimport sys\nprint('GOLDEN_OK')\nsys.exit(0)\n",
    }


def _write_yaml(path: Path, data: Any) -> Path:
    path.write_text(yaml.dump(data), encoding="utf-8")
    return path


def test_validate_passes_valid_task(tmp_path: Path) -> None:
    task = _make_valid_task()
    path = _write_yaml(tmp_path / "task.yaml", task)
    assert validate_task_file(path) == []


def test_validate_fails_yaml_parse_error(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "task.yaml"
    bad_yaml.write_text("key: : bad", encoding="utf-8")
    errors = validate_task_file(bad_yaml)
    assert len(errors) == 1
    assert "YAML parse error" in errors[0]


def test_validate_fails_missing_id(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["id"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'id'" in e for e in errors)


def test_validate_fails_missing_title(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["title"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'title'" in e for e in errors)


def test_validate_fails_missing_difficulty(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["difficulty"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'difficulty'" in e for e in errors)


def test_validate_fails_missing_blender_version(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["blender_version"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'blender_version'" in e for e in errors)


def test_validate_fails_missing_bpy_symbols(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["bpy_symbols"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'bpy_symbols'" in e for e in errors)


def test_validate_fails_missing_steps(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["steps"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'steps'" in e for e in errors)


def test_validate_fails_missing_assertions(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["assertions"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'assertions'" in e for e in errors)


def test_validate_fails_missing_reference_script(tmp_path: Path) -> None:
    task = _make_valid_task()
    del task["reference_script"]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("missing field 'reference_script'" in e for e in errors)


def test_validate_fails_invalid_difficulty(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["difficulty"] = "extreme"
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("invalid difficulty" in e for e in errors)


def test_validate_fails_empty_bpy_symbols(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["bpy_symbols"] = []
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("bpy_symbols must be a non-empty list" in e for e in errors)


def test_validate_fails_empty_steps(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["steps"] = []
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("steps must be a non-empty list" in e for e in errors)


def test_validate_fails_empty_assertions(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["assertions"] = []
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("assertions must be a non-empty list" in e for e in errors)


def test_validate_fails_assertion_missing_step(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["assertions"] = [{"description": "x", "expression": "True"}]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("assertion[0] missing 'step'" in e for e in errors)


def test_validate_fails_assertion_missing_description(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["assertions"] = [{"step": 1, "expression": "True"}]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("assertion[0] missing 'description'" in e for e in errors)


def test_validate_fails_assertion_missing_expression(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["assertions"] = [{"step": 1, "description": "x"}]
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("assertion[0] missing 'expression'" in e for e in errors)


def test_validate_fails_empty_reference_script(tmp_path: Path) -> None:
    task = _make_valid_task()
    task["reference_script"] = "   "
    path = _write_yaml(tmp_path / "task.yaml", task)
    errors = validate_task_file(path)
    assert any("reference_script must be a non-empty string" in e for e in errors)


def test_collect_task_files_returns_only_yaml(tmp_path: Path) -> None:
    (tmp_path / "task_001.yaml").write_text("", encoding="utf-8")
    (tmp_path / "task_002.yaml").write_text("", encoding="utf-8")
    (tmp_path / "task_003.txt").write_text("", encoding="utf-8")
    result = collect_task_files(tmp_path)
    names = [p.name for p in result]
    assert "task_001.yaml" in names
    assert "task_002.yaml" in names
    assert "task_003.txt" not in names
    assert len(result) == 2


def test_collect_task_files_sorted(tmp_path: Path) -> None:
    (tmp_path / "task_003.yaml").write_text("", encoding="utf-8")
    (tmp_path / "task_001.yaml").write_text("", encoding="utf-8")
    result = collect_task_files(tmp_path)
    assert [p.name for p in result] == ["task_001.yaml", "task_003.yaml"]
