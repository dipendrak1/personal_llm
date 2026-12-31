"""Local MCP stdio server for weather, quotes, and Kite tradebook CSV reads."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required.")

from dotenv import load_dotenv
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

try:
    from .kite_tradebook import (
        TradebookError,
        get_kite_trade_history as lookup_trade_history,
    )
    from .stocks import StockQuoteError, get_stock_quote as lookup_stock_quote
    from .weather import WeatherLookupError, get_current_weather as lookup_weather
except ImportError:
    from kite_tradebook import (
        TradebookError,
        get_kite_trade_history as lookup_trade_history,
    )
    from stocks import StockQuoteError, get_stock_quote as lookup_stock_quote
    from weather import WeatherLookupError, get_current_weather as lookup_weather


load_dotenv(Path(__file__).with_name(".env"), override=False)
mcp = MCPServer(
    "Personal Market Chat Local Tools",
    instructions=(
        "Provides weather, read-only U.S. stock quotes, and read-only queries "
        "against a user-configured Kite tradebook CSV."
    ),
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


@mcp.tool()
def get_kite_trade_history(
    symbol: str = "",
    from_date: str = "",
    to_date: str = "",
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """Search a configured Kite tradebook CSV by symbol/date with pagination.

    The file path is configured locally and is never supplied by the model.
    """
    try:
        return lookup_trade_history(symbol, from_date, to_date, offset, limit)
    except TradebookError as exc:
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    mcp.run()
