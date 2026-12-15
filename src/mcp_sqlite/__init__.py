"""SQLite MCP server with named databases and read-only access by default."""

from importlib.metadata import version

__version__ = version("mcp-sqlite-fm")

from .server import create_server

__all__ = ["__version__", "create_server"]
