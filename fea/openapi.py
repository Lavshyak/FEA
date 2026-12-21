from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from .config import Settings


def generate_openapi_document(settings: Settings | None = None) -> dict[str, Any]:
    """Build the OpenAPI document without touching the configured database."""
    from .app import create_app

    if settings is None:
        base = Settings()
    else:
        base = settings
    isolated = replace(
        base,
        db_path=":memory:",
        audit_enabled=False,
        encryption_key=base.encryption_key or ("00" * 32),
        forgejo_token=None,
    )
    app = create_app(isolated, bootstrap_admin=False)
    try:
        return app.openapi()
    finally:
        try:
            app.state.fea.api.close()
        except Exception:
            pass


def write_openapi(path: str | Path, settings: Settings | None = None) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    document = generate_openapi_document(settings)
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return output
