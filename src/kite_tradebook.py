"""Read-only queries over user-configured Kite tradebook CSV exports."""

from __future__ import annotations

import csv
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


TRADEBOOK_PATH_ENV = "KITE_TRADEBOOK_CSV"
MAX_PAGE_SIZE = 500

_COLUMN_ALIASES = {
    "exchange": ("exchange",),
    "symbol": ("tradingsymbol", "symbol"),
    "side": ("transactiontype", "tradetype", "side", "buysell", "transaction"),
    "quantity": ("quantity", "qty"),
    "price": ("price",),
    "timestamp": (
        "tradetimestamp",
        "filltimestamp",
        "exchangetimestamp",
        "orderexecutiontime",
        "orderexecutiontimestamp",
        "timestamp",
        "datetime",
        "executedat",
    ),
    "trade_date": ("tradedate", "date"),
    "trade_time": ("tradetime", "time"),
    "product": ("product",),
}


class TradebookError(ValueError):
    """Raised when the configured tradebook is missing or invalid."""


def _normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _resolve_columns(headers: list[str] | None) -> dict[str, str]:
    if not headers:
        raise TradebookError("The configured tradebook CSV has no header row.")

    normalized = {_normalize_header(header): header for header in headers if header}
    columns = {
        field: next(
            (normalized[alias] for alias in aliases if alias in normalized),
            "",
        )
        for field, aliases in _COLUMN_ALIASES.items()
    }
    required = ("exchange", "symbol", "side", "quantity", "price")
    missing = [field for field in required if not columns[field]]
    if not columns["timestamp"] and not columns["trade_date"]:
        missing.append("trade timestamp/date")
    if missing:
        raise TradebookError(
            "Tradebook CSV is missing required columns: " + ", ".join(missing) + "."
        )
    return columns


def _parse_timestamp(value: str, row_number: int) -> datetime:
    normalized = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        for date_format in (
            "%d-%m-%Y %H:%M:%S",
            "%d/%m/%Y %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%Y-%m-%d",
        ):
            try:
                return datetime.strptime(normalized, date_format)
            except ValueError:
                continue
    raise TradebookError(f"Invalid trade timestamp on CSV row {row_number}.")


def _parse_amount(value: str, field: str, row_number: int) -> int | float:
    try:
        amount = Decimal(value.strip().replace(",", ""))
    except (InvalidOperation, AttributeError) as exc:
        raise TradebookError(
            f"Invalid {field} on CSV row {row_number}."
        ) from exc
    if not amount.is_finite():
        raise TradebookError(f"Invalid {field} on CSV row {row_number}.")
    if amount == amount.to_integral_value():
        return int(amount)
    return float(amount)


def _parse_date(value: str, field: str) -> date | None:
    if not isinstance(value, str):
        raise TradebookError(f"{field} must use YYYY-MM-DD format.")
    if not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise TradebookError(f"{field} must use YYYY-MM-DD format.") from exc


def get_kite_trade_history(
    symbol: str = "",
    from_date: str = "",
    to_date: str = "",
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """Filter and page trade executions from the configured Kite CSV export."""
    path_value = os.environ.get(TRADEBOOK_PATH_ENV, "").strip()
    if not path_value:
        raise TradebookError(
            f"{TRADEBOOK_PATH_ENV} is not set. Configure it to a Kite tradebook "
            "CSV or a folder of tradebook CSV exports."
        )
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise TradebookError("offset must be a non-negative integer.")
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_PAGE_SIZE
    ):
        raise TradebookError(f"limit must be between 1 and {MAX_PAGE_SIZE}.")
    if not isinstance(symbol, str):
        raise TradebookError("symbol must be text.")

    start_date = _parse_date(from_date, "from_date")
    end_date = _parse_date(to_date, "to_date")
    if start_date and end_date and end_date < start_date:
        raise TradebookError("to_date must be on or after from_date.")

    path = Path(path_value).expanduser()
    if path.is_dir():
        tradebook_paths = sorted(
            (candidate for candidate in path.glob("*.csv") if candidate.is_file()),
            key=lambda candidate: candidate.name.casefold(),
        )
        if not tradebook_paths:
            raise TradebookError(
                "No CSV files found in the configured tradebook folder."
            )
    else:
        tradebook_paths = [path]

    matching_trades: list[tuple[datetime, dict[str, Any]]] = []
    for tradebook_path in tradebook_paths:
        try:
            with tradebook_path.open(
                "r", encoding="utf-8-sig", newline=""
            ) as tradebook_file:
                reader = csv.DictReader(tradebook_file)
                columns = _resolve_columns(reader.fieldnames)
                for row_number, row in enumerate(reader, start=2):
                    if not any(
                        value and value.strip()
                        for value in row.values()
                        if isinstance(value, str)
                    ):
                        continue
                    timestamp_value = (
                        (row.get(columns["timestamp"]) or "")
                        if columns["timestamp"]
                        else ""
                    )
                    if not timestamp_value and columns["trade_date"]:
                        timestamp_value = row.get(columns["trade_date"]) or ""
                        if columns["trade_time"]:
                            time_value = row.get(columns["trade_time"], "") or ""
                            if time_value:
                                timestamp_value = (
                                    f"{timestamp_value.strip()} {time_value.strip()}"
                                )
                    timestamp = _parse_timestamp(timestamp_value, row_number)

                    exchange = (row.get(columns["exchange"]) or "").strip().upper()
                    tradingsymbol = (row.get(columns["symbol"]) or "").strip().upper()
                    side = (row.get(columns["side"]) or "").strip().upper()
                    if not exchange or not tradingsymbol or side not in {"BUY", "SELL"}:
                        raise TradebookError(
                            "Invalid exchange, symbol, or transaction type "
                            f"on CSV row {row_number}."
                        )

                    qualified_symbol = f"{exchange}:{tradingsymbol}"
                    requested_symbol = symbol.strip().upper()
                    if requested_symbol and requested_symbol not in {
                        tradingsymbol,
                        qualified_symbol,
                    }:
                        continue
                    if start_date and timestamp.date() < start_date:
                        continue
                    if end_date and timestamp.date() > end_date:
                        continue

                    trade = {
                        "exchange": exchange,
                        "symbol": tradingsymbol,
                        "transaction_type": side,
                        "quantity": _parse_amount(
                            row.get(columns["quantity"], ""), "quantity", row_number
                        ),
                        "price": _parse_amount(
                            row.get(columns["price"], ""), "price", row_number
                        ),
                        "timestamp": timestamp_value.strip(),
                    }
                    if columns["product"]:
                        product = (row.get(columns["product"]) or "").strip()
                        if product:
                            trade["product"] = product
                    matching_trades.append((timestamp, trade))
        except TradebookError as exc:
            raise TradebookError(f"{tradebook_path.name}: {exc}") from exc
        except OSError as exc:
            raise TradebookError(
                f"Could not read tradebook file '{tradebook_path.name}' configured "
                f"by {TRADEBOOK_PATH_ENV}."
            ) from exc
        except (csv.Error, UnicodeError) as exc:
            raise TradebookError(
                f"Could not parse tradebook file '{tradebook_path.name}'."
            ) from exc

    matching_trades.sort(key=lambda item: item[0].replace(tzinfo=None))
    total = len(matching_trades)
    page = matching_trades[offset : offset + limit]
    return {
        "trades": [trade for _, trade in page],
        "pagination": {
            "offset": offset,
            "limit": limit,
            "total": total,
            "has_more": offset + len(page) < total,
        },
    }
