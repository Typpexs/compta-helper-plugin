"""Point d'entrée : le serveur MCP sur stdio."""

from __future__ import annotations

from compta_helper_mcp.server import build


def main() -> int:
    build().run(transport="stdio")
    return 0
