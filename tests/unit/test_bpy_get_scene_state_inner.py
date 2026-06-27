from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest


@pytest.fixture(autouse=True)
def mock_bpy(tmp_path: Path) -> MagicMock:  # type: ignore[misc]
    mock = MagicMock()

    cube_obj = MagicMock()
    cube_obj.name = "Cube"
    cube_obj.type = "MESH"
    mat_slot = MagicMock()
    mat_slot.material = MagicMock()
    mat_slot.material.name = "Material"
    cube_obj.material_slots = [mat_slot]

    camera_obj = MagicMock()
    camera_obj.name = "Camera"
    camera_obj.type = "CAMERA"
    camera_obj.material_slots = []

    light_obj = MagicMock()
    light_obj.name = "Light"
    light_obj.type = "LIGHT"
    light_obj.material_slots = []

    mock.data.objects = [cube_obj, camera_obj, light_obj]
    sys.modules["bpy"] = mock  # type: ignore[assignment]
    yield mock
    del sys.modules["bpy"]


def _run_inner(result_path: Path) -> None:
    inner_path = (
        Path(__file__).resolve().parent.parent.parent
        / "scripts"
        / "_bpy_get_scene_state_inner.py"
    )
    original_argv = sys.argv[:]
    sys.argv = ["_bpy_get_scene_state_inner.py", str(result_path)]
    try:
        spec = importlib.util.spec_from_file_location(
            "_bpy_get_scene_state_inner", inner_path
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[attr-defined]
        mod.main()
    finally:
        sys.argv = original_argv


def test_inner_writes_objects_to_result_file(tmp_path: Path) -> None:
    result_path = tmp_path / "result.json"
    _run_inner(result_path)
    data = json.loads(result_path.read_text())
    assert "objects" in data
    assert len(data["objects"]) == 3


def test_inner_cube_has_correct_fields(tmp_path: Path) -> None:
    result_path = tmp_path / "result.json"
    _run_inner(result_path)
    data = json.loads(result_path.read_text())
    cube = next(o for o in data["objects"] if o["name"] == "Cube")
    assert cube["type"] == "MESH"
    assert cube["materials"] == ["Material"]


def test_inner_camera_has_empty_materials(tmp_path: Path) -> None:
    result_path = tmp_path / "result.json"
    _run_inner(result_path)
    data = json.loads(result_path.read_text())
    camera = next(o for o in data["objects"] if o["name"] == "Camera")
    assert camera["type"] == "CAMERA"
    assert camera["materials"] == []


def test_inner_empty_scene_writes_empty_objects_list(
    tmp_path: Path, mock_bpy: MagicMock
) -> None:
    mock_bpy.data.objects = []
    result_path = tmp_path / "result.json"
    _run_inner(result_path)
    data = json.loads(result_path.read_text())
    assert data["objects"] == []


def test_inner_material_slot_with_no_material_writes_null(
    tmp_path: Path, mock_bpy: MagicMock
) -> None:
    obj = MagicMock()
    obj.name = "EmptySlotObj"
    obj.type = "MESH"
    empty_slot = MagicMock()
    empty_slot.material = None
    obj.material_slots = [empty_slot]
    mock_bpy.data.objects = [obj]

    result_path = tmp_path / "result.json"
    _run_inner(result_path)
    data = json.loads(result_path.read_text())
    assert data["objects"][0]["materials"] == [None]
