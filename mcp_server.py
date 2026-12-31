"""Local MCP stdio server for weather and U.S. stock quotes."""

from __future__ import annotations

import sys
from pathlib import Path

if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required.")

from dotenv import load_dotenv
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from stocks import StockQuoteError, get_stock_quote as lookup_stock_quote
from weather import WeatherLookupError, get_current_weather as lookup_weather


load_dotenv(Path(__file__).with_name(".env"), override=False)
mcp = MCPServer(
    "Personal Market Chat Local Tools",
    instructions="Provides current weather and read-only U.S. stock quotes.",
)


@mcp.tool()
def get_current_weather(location: str) -> str:
    """Get current weather observations for a city or place."""
    try:
        return lookup_weather(location)
    except WeatherLookupError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_stock_quote(symbol: str) -> str:
    """Get a read-only, potentially delayed U.S. stock quote by ticker."""
    try:
        return lookup_stock_quote(symbol)
    except StockQuoteError as exc:
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    mcp.run()
