"""Local MCP stdio server for weather, quotes, and read-only portfolio data."""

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
    from .mf_holdings import (
        MFCasError,
        get_mf_holdings as lookup_mf_holdings,
        get_mf_latest_contribution as lookup_latest_mf_contribution,
        get_mf_transactions as lookup_mf_transactions,
    )
    from .mf_valuation import (
        MFValuationError,
        get_mf_current_valuation as lookup_mf_current_valuation,
        get_mf_historical_nav as lookup_mf_historical_nav,
        get_mf_latest_nav as lookup_mf_latest_nav,
        search_mf_schemes as lookup_mf_schemes,
    )
    from .stocks import StockQuoteError, get_stock_quote as lookup_stock_quote
    from .weather import WeatherLookupError, get_current_weather as lookup_weather
    from .web_search import TavilySearchError, search_web as lookup_web_search
except ImportError:
    from kite_tradebook import (
        TradebookError,
        get_kite_trade_history as lookup_trade_history,
    )
    from mf_holdings import (
        MFCasError,
        get_mf_holdings as lookup_mf_holdings,
        get_mf_latest_contribution as lookup_latest_mf_contribution,
        get_mf_transactions as lookup_mf_transactions,
    )
    from mf_valuation import (
        MFValuationError,
        get_mf_current_valuation as lookup_mf_current_valuation,
        get_mf_historical_nav as lookup_mf_historical_nav,
        get_mf_latest_nav as lookup_mf_latest_nav,
        search_mf_schemes as lookup_mf_schemes,
    )
    from stocks import StockQuoteError, get_stock_quote as lookup_stock_quote
    from weather import WeatherLookupError, get_current_weather as lookup_weather
    from web_search import TavilySearchError, search_web as lookup_web_search


load_dotenv(Path(__file__).with_name(".env"), override=False)
mcp = MCPServer(
    "Personal Market Chat Local Tools",
    instructions=(
        "Provides weather, read-only U.S. stock quotes, public web search, and "
        "read-only Kite tradebook CSV and MFCentral holdings/transaction "
        "workbook queries, MFAPI scheme search, and current/historical NAV "
        "lookup and valuation."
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
    """Search configured Kite tradebook CSV exports by symbol/date with pagination.

    A single file or a folder of CSVs is configured locally, never by the model.
    """
    try:
        return lookup_trade_history(symbol, from_date, to_date, offset, limit)
    except TradebookError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_mf_holdings() -> dict[str, Any]:
    """Read mutual fund holdings from the locally configured MFCentral XLSX."""
    try:
        return lookup_mf_holdings()
    except MFCasError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_mf_current_valuation() -> dict[str, Any]:
    """Estimate mutual-fund values from MFCentral units and MFAPI's latest NAV.

    Results include NAV dates and explicitly report ambiguous or unmatched
    schemes; they are estimates, not live prices.
    """
    try:
        return lookup_mf_current_valuation()
    except MFValuationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def search_mf_schemes(query: str) -> dict[str, Any]:
    """Search MFAPI for official mutual-fund names and their scheme codes."""
    try:
        return lookup_mf_schemes(query)
    except MFValuationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_mf_latest_nav(scheme_code: int) -> dict[str, Any]:
    """Get the latest published MFAPI NAV using a confirmed scheme code."""
    try:
        return lookup_mf_latest_nav(scheme_code)
    except MFValuationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_mf_historical_nav(
    scheme_code: int,
    from_date: str,
    to_date: str = "",
) -> dict[str, Any]:
    """Get historical NAV for a confirmed scheme code and date or date range.

    Dates use YYYY-MM-DD; if to_date is omitted, only from_date is queried.
    """
    try:
        return lookup_mf_historical_nav(scheme_code, from_date, to_date)
    except MFValuationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_mf_latest_contribution() -> dict[str, Any]:
    """Get the latest purchase/SIP contribution in the configured MFCentral report."""
    try:
        return lookup_latest_mf_contribution()
    except MFCasError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def get_mf_transactions(
    scheme_name: str = "",
    description: str = "",
    from_date: str = "",
    to_date: str = "",
    offset: int = 0,
    limit: int = 500,
) -> dict[str, Any]:
    """Search all transaction columns in the configured MFCentral report."""
    try:
        return lookup_mf_transactions(
            scheme_name, description, from_date, to_date, offset, limit
        )
    except MFCasError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def search_web(query: str) -> dict[str, Any]:
    """Search public web sources for current news and online discussion.

    Returns a small set of source titles, URLs, and excerpts; it is not a full
    social-media feed or representative sentiment measurement.
    """
    try:
        return lookup_web_search(query)
    except TavilySearchError as exc:
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    mcp.run()
