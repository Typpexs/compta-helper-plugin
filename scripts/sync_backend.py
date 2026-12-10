"""Copie dans l'extension le code natif de backend-compta-helper.

Usage : uv run python scripts/sync_backend.py [--backend CHEMIN]

Le backend n'est jamais modifié. Les fichiers listés dans FILES sont copiés
tels quels sous src/compta_helper_mcp/backend/, imports réécrits. Quelques
fichiers sont écrits par le script lui-même (GENERATED) : des __init__.py
vides, à la place de ceux qui importent l'OCR par effet de bord, et
acd_lines.py, extrait de statement_exports/csv.py.
"""

from __future__ import annotations

import argparse
import ast
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "src" / "compta_helper_mcp" / "backend"
DEFAULT_BACKEND = Path("C:/Users/MARTIN/Work/backend-compta-helper")
OLD = "backend_compta_helper"
NEW = "compta_helper_mcp.backend"

FILES = [
    "services/bank_statement_native_parsing/**/*.py",
    "services/native_bank_statement_service.py",
    "services/bank_statement_parsing/models.py",
    "services/bank_statement_parsing/reconciliation.py",
    "services/bank_statement_parsing/amount_anchored_geometry.py",
    "services/bank_statement_parsing/text_normalization.py",
    "services/bank_statement_parsing/normalizer.py",
    "services/lcr_native_parsing/**/*.py",
    "services/native_lcr_service.py",
    "services/lcr_parsing/models.py",
    "services/lcr_parsing/settlement_adapter.py",
    "services/settlement_parsing/*.py",
    "services/statement_exports/models.py",
]

EMPTY_INITS = [
    "__init__.py",
    "services/__init__.py",
    "services/bank_statement_parsing/__init__.py",
    "services/lcr_parsing/__init__.py",
    "services/statement_exports/__init__.py",
]


def header(commit: str) -> str:
    return (
        f"# Copié de backend-compta-helper {commit} — ne pas modifier à la main,\n"
        "# relancer scripts/sync_backend.py\n"
    )


def rewrite(source: str) -> str:
    return source.replace(f"{OLD}.", f"{NEW}.").replace(f"import {OLD}", f"import {NEW}")


def extract_acd_lines(csv_source: str) -> str:
    """generic_accounting_lines_for_operation et les fonctions de csv.py dont elle dépend."""
    tree = ast.parse(csv_source)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    wanted: list[str] = []
    todo = ["generic_accounting_lines_for_operation"]
    while todo:
        name = todo.pop()
        if name in wanted:
            continue
        wanted.append(name)
        for node in ast.walk(functions[name]):
            if isinstance(node, ast.Name) and node.id in functions and node.id not in wanted:
                todo.append(node.id)
    lines = csv_source.splitlines()
    bodies = []
    for name in sorted(wanted, key=lambda n: functions[n].lineno):
        node = functions[name]
        bodies.append("\n".join(lines[node.lineno - 1 : node.end_lineno]))
    return (
        '"""Écritures d\'une opération de relevé, extraites de statement_exports/csv.py."""\n\n'
        "from __future__ import annotations\n\n"
        "from decimal import Decimal\n\n"
        f"from {NEW}.services.bank_statement_parsing.models import (\n"
        "    ParsedBankStatement,\n"
        "    ParsedBankStatementOperation,\n"
        ")\n"
        f"from {NEW}.services.statement_exports.models import (\n"
        "    AccountingEntryLine,\n"
        "    StatementExportOptions,\n"
        ")\n\n\n"
        "class ValidationError(ValueError):\n"
        '    """Remplace core.errors.ValidationError du backend."""\n\n\n'
        + "\n\n\n".join(bodies)
        + "\n"
    )


def imported_modules(source: str) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return {m for m in modules if m.startswith(NEW) or m.startswith(OLD)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", type=Path, default=DEFAULT_BACKEND)
    backend = parser.parse_args().backend
    package = backend / "src" / OLD
    if not package.is_dir():
        print(f"Backend introuvable : {package}")
        return 1
    commit = subprocess.run(
        ["git", "-C", str(backend), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, check=False,
    ).stdout.strip() or "inconnu"

    if TARGET.exists():
        shutil.rmtree(TARGET)
    written: dict[Path, str] = {}
    for pattern in FILES:
        matches = sorted(package.glob(pattern))
        if not matches:
            print(f"Aucun fichier pour {pattern}")
            return 1
        for path in matches:
            if "__pycache__" in path.parts:
                continue
            relative = path.relative_to(package)
            written[relative] = header(commit) + rewrite(path.read_text(encoding="utf-8-sig"))
    for relative in EMPTY_INITS:
        written[Path(relative)] = header(commit) + '"""Copié de backend-compta-helper."""\n'
    csv_source = (package / "services/statement_exports/csv.py").read_text(encoding="utf-8-sig")
    written[Path("services/statement_exports/acd_lines.py")] = header(commit) + extract_acd_lines(
        csv_source
    )

    available = {
        NEW + "." + ".".join(p.with_suffix("").parts).removesuffix(".__init__")
        for p in written
    } | {NEW}
    problems = []
    for relative, source in written.items():
        for module in imported_modules(source):
            if module.startswith(OLD) or module not in available:
                problems.append(f"{relative} importe {module}")
    if problems:
        print("Imports hors de la copie :\n  " + "\n  ".join(sorted(problems)))
        return 1

    for relative, source in sorted(written.items()):
        target = TARGET / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
        print(relative.as_posix())
    print(f"{len(written)} fichiers, backend {commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
