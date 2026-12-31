"""Read-only U.S. stock quotes from Alpha Vantage."""

from __future__ import annotations

import json
import os
import re
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen


ALPHA_VANTAGE_URL = "https://www.alphavantage.co/query"
TIMEOUT_SECONDS = 10
SYMBOL_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,14}\Z")


class StockQuoteError(ValueError):
    """Raised when a quote cannot be looked up."""


def get_stock_quote(symbol: str) -> str:
    """Return an Alpha Vantage GLOBAL_QUOTE result for a U.S. ticker."""
    if not isinstance(symbol, str):
        raise StockQuoteError("Enter a U.S. ticker symbol, such as AAPL or IBM.")
    normalized = symbol.strip().upper()
    if not normalized or not SYMBOL_PATTERN.fullmatch(normalized):
        raise StockQuoteError("Enter a valid U.S. ticker symbol, such as AAPL or BRK.B.")

    api_key = os.environ.get("ALPHA_VANTAGE_API_KEY", "").strip()
    if not api_key:
        raise StockQuoteError(
            "ALPHA_VANTAGE_API_KEY is not set. Add your key to your local .env file."
        )

    url = f"{ALPHA_VANTAGE_URL}?{urlencode({'function': 'GLOBAL_QUOTE', 'symbol': normalized, 'apikey': api_key})}"
    try:
        with urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except TimeoutError as exc:
        raise StockQuoteError("Alpha Vantage request timed out.") from exc
    except (URLError, OSError) as exc:
        raise StockQuoteError(
            f"Alpha Vantage network request failed ({type(exc).__name__})."
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StockQuoteError("Alpha Vantage returned an invalid response.") from exc
    if not isinstance(payload, dict):
        raise StockQuoteError("Alpha Vantage returned an invalid response.")

    for key in ("Error Message", "Note", "Information"):
        if payload.get(key):
            message = str(payload[key]).strip()
            if key in {"Note", "Information"}:
                message = f"Provider rate limit or notice: {message}"
            raise StockQuoteError(f"Alpha Vantage: {message}")

    quote = payload.get("Global Quote")
    if not isinstance(quote, dict) or not quote:
        raise StockQuoteError(
            f"Alpha Vantage returned no quote for {normalized}. Check the symbol and try later."
        )

    price = quote.get("05. price")
    latest_day = quote.get("07. latest trading day")
    quoted_symbol = quote.get("01. symbol", normalized)
    if not price or not latest_day:
        raise StockQuoteError(f"Alpha Vantage returned an incomplete quote for {normalized}.")

    return (
        f"Alpha Vantage quote for {quoted_symbol}: {price} USD; latest trading day "
        f"{latest_day}. Data may be delayed; this response does not establish real-time pricing."
    )
