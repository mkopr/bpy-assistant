# bpy-assistant

Blender bpy RAG assistant.

## API

### Health check

```
GET /health
```

Returns `200 OK` with `{"status": "ok", "version": "<package-version>"}`. Used by Docker, Compose, and Kubernetes readiness probes.

## Setup

```sh
make install
```

Creates `.venv` with Python 3.13 and installs all dependencies pinned by `uv.lock`.

## Maintaining dependencies

**Add a package**

```sh
uv add <package>           # runtime
uv add --dev <package>     # dev-only
```

This updates `pyproject.toml` and regenerates `uv.lock`. Commit both files.

**Remove a package**

```sh
uv remove <package>
```

**Upgrade all to latest**

```sh
uv lock --upgrade
uv sync --extra dev
```

Commit the updated `uv.lock`.

**Upgrade one package**

```sh
uv lock --upgrade-package <package>
uv sync --extra dev
```

## Python version

Pinned in `.python-version` (`3.13`). uv reads this automatically.
To change it: update `.python-version`, then run `uv sync --extra dev`.
