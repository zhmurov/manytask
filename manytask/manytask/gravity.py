"""Load optional local frontend bundles without making Flask depend on Node."""

import json
from pathlib import Path
from typing import NamedTuple

from flask import current_app, url_for


class GravityAssets(NamedTuple):
    script: str
    styles: tuple[str, ...]


def gravity_assets(entry_point: str) -> GravityAssets | None:
    static_folder = current_app.static_folder
    if not static_folder:
        return None

    dist = Path(static_folder) / "dist"
    try:
        manifest = json.loads((dist / ".vite" / "manifest.json").read_text())
        entry = manifest[entry_point]
        script = entry["file"]
        styles = tuple(entry.get("css", ()))
        if not all(
            path.startswith("assets/") and ".." not in Path(path).parts and (dist / path).is_file()
            for path in (script, *styles)
        ):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None

    return GravityAssets(
        url_for("static", filename=f"dist/{script}"),
        tuple(url_for("static", filename=f"dist/{style}") for style in styles),
    )
