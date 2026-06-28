"""Unit tests for scripts/introspect.py.

Pure functions only — no Blender required, no filesystem I/O.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.introspect import (
    _extract_symbol_name,
    _format_op_entry,
    _format_props_entry,
    _format_type_entry,
    _format_utils_entry,
    _make_chunks,
    _render_report,
    _resolve_blender,
    main,
)
from scripts.inventory import BLENDER_VERSION

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _type_entry(**overrides: object) -> dict:
    entry: dict = {
        "section": "bpy.types",
        "name": "Mesh",
        "doc": "A triangulated mesh data-block. " * 5,
        "properties": [
            {"name": "vertices", "type": "MeshVertices", "description": "Mesh vertices"}
        ],
        "functions": [
            {
                "name": "calc_normals",
                "description": "Calculate face normals",
                "parameters": [],
            }
        ],
        "version": BLENDER_VERSION,
    }
    entry.update(overrides)
    return entry


def _op_entry(**overrides: object) -> dict:
    entry: dict = {
        "section": "bpy.ops",
        "name": "mesh.primitive_cube_add",
        "doc": "Add a cube mesh to the scene. " * 4,
        "parameters": [
            {"name": "size", "type": "FLOAT", "description": "Size of the cube"}
        ],
        "version": BLENDER_VERSION,
    }
    entry.update(overrides)
    return entry


def _props_entry(**overrides: object) -> dict:
    entry: dict = {
        "section": "bpy.props",
        "name": "BoolProperty",
        "signature": "(*, name='', description='', default=False)",
        "doc": "Returns a new boolean property definition. " * 3,
        "version": BLENDER_VERSION,
    }
    entry.update(overrides)
    return entry


def _utils_entry(**overrides: object) -> dict:
    entry: dict = {
        "section": "bpy.utils",
        "name": "blend_paths",
        "signature": "(absolute=False, packed=False, local=False)",
        "doc": "Returns a list of paths to external files referenced. " * 3,
        "version": BLENDER_VERSION,
    }
    entry.update(overrides)
    return entry


def _make_chunk_for_report(section_slug: str = "introspect-bpy-types") -> object:
    from scripts.chunk import Chunk

    return Chunk(
        chunk_id=f"{section_slug}-0000",
        filename="live_introspection",
        chunk_index=0,
        text="# bpy.types.Mesh\n\nA mesh.\n" * 10,
        token_estimate=30,
        symbol_name="bpy.types.Mesh",
        version=BLENDER_VERSION,
        source_url="",
        content_type="api_reference",
        section_slug=section_slug,
        chunked_at="2026-01-01T00:00:00Z",
    )


# ---------------------------------------------------------------------------
# _format_type_entry
# ---------------------------------------------------------------------------


def test_format_type_entry_heading() -> None:
    text = _format_type_entry(_type_entry())
    assert text.startswith("# bpy.types.Mesh")


def test_format_type_entry_contains_doc() -> None:
    text = _format_type_entry(_type_entry(doc="Unique doc text for mesh."))
    assert "Unique doc text for mesh." in text


def test_format_type_entry_contains_properties_section() -> None:
    text = _format_type_entry(_type_entry())
    assert "Properties:" in text
    assert "vertices" in text


def test_format_type_entry_contains_functions_section() -> None:
    text = _format_type_entry(_type_entry())
    assert "Functions:" in text
    assert "calc_normals" in text


def test_format_type_entry_no_properties_omits_section() -> None:
    text = _format_type_entry(_type_entry(properties=[]))
    assert "Properties:" not in text


def test_format_type_entry_no_functions_omits_section() -> None:
    text = _format_type_entry(_type_entry(functions=[]))
    assert "Functions:" not in text


def test_format_type_entry_property_includes_type_and_desc() -> None:
    entry = _type_entry(
        properties=[
            {"name": "verts", "type": "MeshVertices", "description": "All verts"}
        ]
    )
    text = _format_type_entry(entry)
    assert "MeshVertices" in text
    assert "All verts" in text


def test_format_type_entry_function_includes_params() -> None:
    entry = _type_entry(
        functions=[
            {
                "name": "transform",
                "description": "Apply a transform",
                "parameters": [
                    {"name": "matrix", "type": "FLOAT", "description": "Matrix"}
                ],
            }
        ]
    )
    text = _format_type_entry(entry)
    assert "transform(matrix)" in text


# ---------------------------------------------------------------------------
# _format_op_entry
# ---------------------------------------------------------------------------


def test_format_op_entry_heading() -> None:
    text = _format_op_entry(_op_entry())
    assert text.startswith("# bpy.ops.mesh.primitive_cube_add")


def test_format_op_entry_contains_doc() -> None:
    text = _format_op_entry(_op_entry(doc="Unique op description text."))
    assert "Unique op description text." in text


def test_format_op_entry_contains_parameters_section() -> None:
    text = _format_op_entry(_op_entry())
    assert "Parameters:" in text
    assert "size" in text


def test_format_op_entry_parameter_includes_type_and_desc() -> None:
    text = _format_op_entry(_op_entry())
    assert "FLOAT" in text
    assert "Size of the cube" in text


def test_format_op_entry_no_parameters_omits_section() -> None:
    text = _format_op_entry(_op_entry(parameters=[]))
    assert "Parameters:" not in text


# ---------------------------------------------------------------------------
# _format_props_entry
# ---------------------------------------------------------------------------


def test_format_props_entry_heading() -> None:
    text = _format_props_entry(_props_entry())
    assert text.startswith("# bpy.props.BoolProperty")


def test_format_props_entry_contains_signature() -> None:
    text = _format_props_entry(_props_entry())
    assert "Signature: bpy.props.BoolProperty" in text


def test_format_props_entry_contains_doc() -> None:
    text = _format_props_entry(_props_entry(doc="Unique props doc."))
    assert "Unique props doc." in text


# ---------------------------------------------------------------------------
# _format_utils_entry
# ---------------------------------------------------------------------------


def test_format_utils_entry_heading() -> None:
    text = _format_utils_entry(_utils_entry())
    assert text.startswith("# bpy.utils.blend_paths")


def test_format_utils_entry_contains_signature() -> None:
    text = _format_utils_entry(_utils_entry())
    assert "Signature: bpy.utils.blend_paths" in text


def test_format_utils_entry_contains_doc() -> None:
    text = _format_utils_entry(_utils_entry(doc="Unique utils doc."))
    assert "Unique utils doc." in text


# ---------------------------------------------------------------------------
# _extract_symbol_name
# ---------------------------------------------------------------------------


def test_extract_symbol_name_from_heading() -> None:
    assert _extract_symbol_name("# bpy.types.Mesh\n\nsome doc") == "bpy.types.Mesh"


def test_extract_symbol_name_from_op_heading() -> None:
    text = "# bpy.ops.mesh.primitive_cube_add\n\ndesc"
    assert _extract_symbol_name(text) == "bpy.ops.mesh.primitive_cube_add"


def test_extract_symbol_name_empty_text() -> None:
    assert _extract_symbol_name("") == ""


# ---------------------------------------------------------------------------
# _make_chunks — chunk ID and index
# ---------------------------------------------------------------------------


def test_make_chunks_chunk_id_format_bpy_types() -> None:
    chunks = _make_chunks([_type_entry()], min_tokens=1, max_tokens=800, timestamp="T")
    id_pattern = re.compile(r"^introspect-bpy-types-\d{4}$")
    for c in chunks:
        assert id_pattern.match(c.chunk_id), f"bad chunk_id: {c.chunk_id}"


def test_make_chunks_chunk_ids_unique_across_sections() -> None:
    entries = [
        _type_entry(name="Mesh"),
        _type_entry(name="Curve"),
        _op_entry(name="mesh.primitive_cube_add"),
        _op_entry(name="object.delete"),
        _props_entry(name="BoolProperty"),
        _utils_entry(name="blend_paths"),
    ]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids))


def test_make_chunks_chunk_index_zero_based_contiguous_per_section() -> None:
    entries = [_type_entry(name=f"Type{i}") for i in range(5)]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    type_chunks = [c for c in chunks if c.section_slug == "introspect-bpy-types"]
    indices = [c.chunk_index for c in type_chunks]
    assert indices == list(range(len(type_chunks)))


def test_make_chunks_chunk_index_resets_per_section() -> None:
    entries = [_type_entry(name="Mesh"), _op_entry(name="mesh.add")]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    for section_slug in {"introspect-bpy-types", "introspect-bpy-ops"}:
        section_chunks = [c for c in chunks if c.section_slug == section_slug]
        if section_chunks:
            assert section_chunks[0].chunk_index == 0


# ---------------------------------------------------------------------------
# _make_chunks — metadata fields
# ---------------------------------------------------------------------------


def test_make_chunks_all_entries_have_positive_token_estimate() -> None:
    entries = [_type_entry(), _op_entry(), _props_entry(), _utils_entry()]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    assert chunks
    for c in chunks:
        assert c.token_estimate > 0


def test_make_chunks_version_inherited_from_entries() -> None:
    chunks = _make_chunks(
        [_type_entry(version=BLENDER_VERSION)],
        min_tokens=1,
        max_tokens=800,
        timestamp="T",
    )
    for c in chunks:
        assert c.version == BLENDER_VERSION


def test_make_chunks_content_type_is_api_reference() -> None:
    entries = [_type_entry(), _op_entry()]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    for c in chunks:
        assert c.content_type == "api_reference"


def test_make_chunks_source_url_is_empty_string() -> None:
    entries = [_type_entry(), _op_entry(), _props_entry(), _utils_entry()]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    for c in chunks:
        assert c.source_url == ""


def test_make_chunks_section_slug_starts_with_introspect() -> None:
    entries = [_type_entry(), _op_entry(), _props_entry(), _utils_entry()]
    chunks = _make_chunks(entries, min_tokens=1, max_tokens=800, timestamp="T")
    for c in chunks:
        assert c.section_slug.startswith("introspect-")


def test_make_chunks_filename_is_live_introspection() -> None:
    chunks = _make_chunks([_type_entry()], min_tokens=1, max_tokens=800, timestamp="T")
    for c in chunks:
        assert c.filename == "live_introspection"


def test_make_chunks_symbol_name_set_from_heading() -> None:
    chunks = _make_chunks(
        [_type_entry(name="Mesh")], min_tokens=1, max_tokens=800, timestamp="T"
    )
    assert any("Mesh" in c.symbol_name for c in chunks)


def test_make_chunks_timestamp_propagated() -> None:
    ts = "2026-01-01T00:00:00Z"
    chunks = _make_chunks([_type_entry()], min_tokens=1, max_tokens=800, timestamp=ts)
    for c in chunks:
        assert c.chunked_at == ts


# ---------------------------------------------------------------------------
# _render_report
# ---------------------------------------------------------------------------


def test_render_report_includes_version_string() -> None:
    chunks = [_make_chunk_for_report("introspect-bpy-types")]
    report = _render_report(chunks, BLENDER_VERSION, Path("/tmp/out.json"))  # type: ignore[arg-type]
    assert BLENDER_VERSION in report


def test_render_report_includes_total_entry_count() -> None:
    chunks = [_make_chunk_for_report("introspect-bpy-types") for _ in range(7)]
    report = _render_report(chunks, BLENDER_VERSION, Path("/tmp/out.json"))  # type: ignore[arg-type]
    assert "Total introspected entries:" in report
    assert "7" in report


def test_render_report_includes_entries_by_section() -> None:
    chunks = [
        _make_chunk_for_report("introspect-bpy-types"),
        _make_chunk_for_report("introspect-bpy-ops"),
    ]
    report = _render_report(chunks, BLENDER_VERSION, Path("/tmp/out.json"))  # type: ignore[arg-type]
    assert "introspect-bpy-types" in report
    assert "introspect-bpy-ops" in report
    assert "Entries by section:" in report


def test_render_report_shows_token_distribution() -> None:
    chunks = [_make_chunk_for_report() for _ in range(3)]
    report = _render_report(chunks, BLENDER_VERSION, Path("/tmp/out.json"))  # type: ignore[arg-type]
    assert "Min:" in report
    assert "Median:" in report
    assert "Max:" in report


def test_render_report_no_chunks_returns_message() -> None:
    report = _render_report([], BLENDER_VERSION, Path("/tmp/out.json"))  # type: ignore[arg-type]
    assert "No entries produced" in report


# ---------------------------------------------------------------------------
# _resolve_blender
# ---------------------------------------------------------------------------


def test_resolve_blender_uses_blender_bin_env_var(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_blender = tmp_path / "blender"
    fake_blender.touch()
    monkeypatch.setenv("BLENDER_BIN", str(fake_blender))
    result = _resolve_blender(None)
    assert result == fake_blender


def test_resolve_blender_explicit_arg_takes_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_blender = tmp_path / "blender_explicit"
    fake_blender.touch()
    env_blender = tmp_path / "blender_env"
    env_blender.touch()
    monkeypatch.setenv("BLENDER_BIN", str(env_blender))
    result = _resolve_blender(str(fake_blender))
    assert result == fake_blender


def test_resolve_blender_returns_none_when_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    result = _resolve_blender(None)
    assert result is None


def test_main_exits_1_with_message_when_blender_not_found(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["introspect.py"])
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    monkeypatch.setattr("scripts.introspect._resolve_blender", lambda _arg: None)
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "not found" in captured.err
    assert "BLENDER_BIN" in captured.err
