# Hallucination Check

`make eval-hallucination` runs a static analysis pass over the reference scripts in `eval/golden/`. It checks whether every `bpy.*` symbol used in a script actually exists in the API surface indexed during Phase 1 ingestion. No Blender process is launched; the check reads `introspected_chunks.json` from disk and parses scripts with Python's `ast` module.

## What the check covers

Every dotted `bpy.*` call in a script where the namespace is one of `bpy.ops`, `bpy.types`, `bpy.props`, or `bpy.utils` is looked up in the symbol index produced by `make introspect`. If the exact dotted name is absent from the index, it is reported as a hallucination with the symbol name and the source line it appeared on.

The check produces a structured per-script verdict — `clean` or `hallucinated` — alongside the full list of unknown symbols. This lets you compare hallucination rates across pipeline changes or model versions without running Blender.

## Limitations

The check catches name errors — calls to operators, types, or props that do not exist in the pinned Blender version. It does not catch semantic misuse of real symbols: passing wrong argument types, calling operators in invalid context, or using correct names with the wrong argument count.

The following namespaces are not checked because they are runtime attribute bags not walked by `scripts/_bpy_introspect_inner.py`: `bpy.data`, `bpy.context`, `bmesh`, `mathutils`, `gpu`. Symbols from these namespaces are extracted but silently skipped; they will not appear as hallucinations even if the names are invented.

## Rebuilding the symbol index

Run `make blender-check` first to confirm Blender is reachable, then run `make introspect`. This re-runs `scripts/_bpy_introspect_inner.py` inside headless Blender and writes `introspected_chunks.json` to the project root. Re-run `make eval-hallucination` after rebuilding the index.

If the index file is absent, `make eval-hallucination` prints a clear error message referencing `make introspect` and exits with code 2 (distinct from code 1, which means hallucinations were found).

## Output formats

By default the checker prints one line per task followed by any hallucinated symbols indented beneath, then a summary line of the form `N/M scripts clean`.

Pass `--output-format json` to get a JSON array of verdict objects, one per script, each with `task_id`, `status`, and a `hallucinations` list. This is suitable for downstream processing or diff tooling.
