"""mcp-sqlite — a read-only SQLite MCP server.

Exposes a SQLite database to MCP clients (Claude Desktop, Cursor, Perch, ...)
as a small set of tools: inspect the schema, sample rows, run read-only SQL,
and explain query plans.
"""

__version__ = "0.1.0"

from .server import create_server

__all__ = ["create_server", "__version__"]
