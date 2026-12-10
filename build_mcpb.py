"""Construit l'extension Claude `compta-helper-<version>.mcpb` dans `dist/`.

Usage : uv run python build_mcpb.py
La version est celle de pyproject.toml.
"""

import json
import sys
import tomllib
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = ["pyproject.toml", "uv.lock", "src/main.py"]
FOLDERS = {"src/compta_helper_mcp": "**/*.py"}


def main() -> int:
    version = tomllib.loads((HERE / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    manifest = json.loads((HERE / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    manifest["version"] = version
    paths = [HERE / name for name in FILES]
    for folder, pattern in FOLDERS.items():
        paths += sorted(p for p in (HERE / folder).glob(pattern) if "__pycache__" not in p.parts)
    target = HERE / "dist" / f"compta-helper-{version}.mcpb"
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        for path in paths:
            bundle.write(path, path.relative_to(HERE).as_posix())
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
