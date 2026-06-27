from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock


def _load_inner() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "_bpy_introspect_api_inner",
        Path(__file__).resolve().parent.parent.parent
        / "scripts"
        / "_bpy_introspect_api_inner.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


_inner = _load_inner()


def make_mock_bpy() -> MagicMock:
    bpy = MagicMock()
    bpy.app.version_string = "4.3.0 (hash)"
    return bpy


# ---------------------------------------------------------------------------
# _get_version
# ---------------------------------------------------------------------------


def test_get_version_extracts_major_minor() -> None:
    bpy = make_mock_bpy()
    bpy.app.version_string = "4.3.2 (abc)"
    assert _inner._get_version(bpy) == "4.3"


def test_get_version_falls_back_to_full_string() -> None:
    bpy = make_mock_bpy()
    bpy.app.version_string = "custom"
    assert _inner._get_version(bpy) == "custom"


# ---------------------------------------------------------------------------
# _resolve — top-level
# ---------------------------------------------------------------------------


def test_resolve_empty_symbol_returns_namespaces() -> None:
    bpy = make_mock_bpy()
    result = _inner._resolve(bpy, "", "4.3")
    assert result["found"] is True
    assert result["symbol"] == "bpy"
    assert "namespaces" in result
    assert all(str(ns).startswith("bpy.") for ns in result["namespaces"])


def test_resolve_bpy_symbol_same_as_empty() -> None:
    bpy = make_mock_bpy()
    result = _inner._resolve(bpy, "bpy", "4.3")
    assert result["found"] is True
    assert result["symbol"] == "bpy"


# ---------------------------------------------------------------------------
# _resolve — bpy.types module listing
# ---------------------------------------------------------------------------


def test_resolve_bpy_types_module_returns_member_list() -> None:
    bpy = make_mock_bpy()
    bpy.types = SimpleNamespace(Mesh=MagicMock(), Object=MagicMock(), Scene=MagicMock())
    result = _inner._resolve(bpy, "bpy.types", "4.3")
    assert result["found"] is True
    assert result["symbol"] == "bpy.types"
    assert result["count"] == 3
    members = result["members"]
    assert "Mesh" in members
    assert "Object" in members
    assert "Scene" in members


# ---------------------------------------------------------------------------
# _resolve — bpy.types.X type entry
# ---------------------------------------------------------------------------


def test_resolve_bpy_type_found() -> None:
    bpy = make_mock_bpy()
    mesh_rna = MagicMock()
    mesh_rna.description = "A mesh"
    prop = MagicMock()
    prop.identifier = "vertices"
    prop.type = "COLLECTION"
    prop.description = "Mesh verts"
    mesh_rna.properties = [prop]
    mesh_rna.functions = []
    mesh_cls = MagicMock()
    mesh_cls.bl_rna = mesh_rna
    bpy.types = SimpleNamespace(Mesh=mesh_cls)
    result = _inner._resolve(bpy, "bpy.types.Mesh", "4.3")
    assert result["found"] is True
    assert result["description"] == "A mesh"
    props = result["properties"]
    assert len(props) == 1
    assert props[0]["name"] == "vertices"


def test_resolve_bpy_type_not_found() -> None:
    bpy = make_mock_bpy()
    bpy.types = SimpleNamespace()
    result = _inner._resolve(bpy, "bpy.types.Nope", "4.3")
    assert result["found"] is False
    assert result["symbol"] == "bpy.types.Nope"


def test_resolve_bpy_type_without_bl_rna_returns_not_found() -> None:
    bpy = make_mock_bpy()
    bare_cls = MagicMock(spec=[])
    bpy.types = SimpleNamespace(Bare=bare_cls)
    result = _inner._resolve(bpy, "bpy.types.Bare", "4.3")
    assert result["found"] is False


# ---------------------------------------------------------------------------
# _resolve — bpy.ops
# ---------------------------------------------------------------------------


def test_resolve_bpy_ops_returns_module_list() -> None:
    bpy = make_mock_bpy()
    bpy.ops = SimpleNamespace(
        mesh=MagicMock(), object=MagicMock(), armature=MagicMock()
    )
    result = _inner._resolve(bpy, "bpy.ops", "4.3")
    assert result["found"] is True
    assert result["symbol"] == "bpy.ops"
    assert "bpy.ops.mesh" in result["modules"]
    assert result["count"] == 3


def test_resolve_bpy_ops_submodule_found() -> None:
    bpy = make_mock_bpy()
    mesh_mod = SimpleNamespace(
        primitive_cube_add=MagicMock(), extrude_faces=MagicMock()
    )
    bpy.ops = SimpleNamespace(mesh=mesh_mod)
    result = _inner._resolve(bpy, "bpy.ops.mesh", "4.3")
    assert result["found"] is True
    assert result["symbol"] == "bpy.ops.mesh"
    assert "bpy.ops.mesh.primitive_cube_add" in result["operators"]


def test_resolve_bpy_ops_submodule_not_found() -> None:
    bpy = make_mock_bpy()
    bpy.ops = SimpleNamespace()
    result = _inner._resolve(bpy, "bpy.ops.nonexistent", "4.3")
    assert result["found"] is False


def test_resolve_bpy_op_found() -> None:
    bpy = make_mock_bpy()
    rna = MagicMock()
    rna.description = "Add a cube"
    size_prop = MagicMock()
    size_prop.identifier = "size"
    size_prop.type = "FLOAT"
    size_prop.description = "Cube size"
    rna.properties = [size_prop]
    op = MagicMock()
    op.get_rna_type.return_value = rna
    mesh_mod = SimpleNamespace(primitive_cube_add=op)
    bpy.ops = SimpleNamespace(mesh=mesh_mod)
    result = _inner._resolve(bpy, "bpy.ops.mesh.primitive_cube_add", "4.3")
    assert result["found"] is True
    assert result["description"] == "Add a cube"
    assert len(result["parameters"]) == 1
    assert result["parameters"][0]["name"] == "size"


def test_resolve_bpy_op_not_found_missing_module() -> None:
    bpy = make_mock_bpy()
    bpy.ops = SimpleNamespace()
    result = _inner._resolve(bpy, "bpy.ops.ghost.method", "4.3")
    assert result["found"] is False


def test_resolve_bpy_op_not_found_missing_op() -> None:
    bpy = make_mock_bpy()
    mesh_mod = SimpleNamespace()
    bpy.ops = SimpleNamespace(mesh=mesh_mod)
    result = _inner._resolve(bpy, "bpy.ops.mesh.nonexistent_op", "4.3")
    assert result["found"] is False


# ---------------------------------------------------------------------------
# _resolve — bpy.props
# ---------------------------------------------------------------------------


def test_resolve_bpy_props_module_returns_member_list() -> None:
    bpy = make_mock_bpy()

    def FloatProperty(**kw: object) -> None:
        pass

    def IntProperty(**kw: object) -> None:
        pass

    bpy.props = SimpleNamespace(FloatProperty=FloatProperty, IntProperty=IntProperty)
    result = _inner._resolve(bpy, "bpy.props", "4.3")
    assert result["found"] is True
    assert "bpy.props.FloatProperty" in result["members"]


def test_resolve_bpy_prop_found() -> None:
    bpy = make_mock_bpy()

    def FloatProperty(**kw: object) -> None:
        """A float"""

    bpy.props = SimpleNamespace(FloatProperty=FloatProperty)
    result = _inner._resolve(bpy, "bpy.props.FloatProperty", "4.3")
    assert result["found"] is True
    assert "signature" in result
    assert result["description"] == "A float"


def test_resolve_bpy_prop_not_found() -> None:
    bpy = make_mock_bpy()
    bpy.props = SimpleNamespace()
    result = _inner._resolve(bpy, "bpy.props.Ghost", "4.3")
    assert result["found"] is False


# ---------------------------------------------------------------------------
# _resolve — bpy.utils
# ---------------------------------------------------------------------------


def test_resolve_bpy_utils_module_returns_callable_members_only() -> None:
    bpy = make_mock_bpy()
    bpy.utils = SimpleNamespace(register_class=MagicMock(), NOT_CALLABLE=42)
    result = _inner._resolve(bpy, "bpy.utils", "4.3")
    assert result["found"] is True
    assert "bpy.utils.register_class" in result["members"]
    assert not any(m.endswith("NOT_CALLABLE") for m in result["members"])


def test_resolve_bpy_util_found() -> None:
    bpy = make_mock_bpy()
    bpy.utils = SimpleNamespace(register_class=MagicMock())
    result = _inner._resolve(bpy, "bpy.utils.register_class", "4.3")
    assert result["found"] is True
    assert "signature" in result


# ---------------------------------------------------------------------------
# _resolve — non-bpy prefix and truncation
# ---------------------------------------------------------------------------


def test_resolve_non_bpy_prefix_returns_not_found() -> None:
    bpy = make_mock_bpy()
    result = _inner._resolve(bpy, "numpy.array", "4.3")
    assert result["found"] is False


def test_resolve_members_truncated_at_max() -> None:
    bpy = make_mock_bpy()
    type_attrs = {f"Type{i}": MagicMock() for i in range(150)}
    bpy.types = SimpleNamespace(**type_attrs)
    result = _inner._resolve(bpy, "bpy.types", "4.3")
    assert result["count"] == 150
    assert len(result["members"]) == 100
    assert result["truncated"] is True
