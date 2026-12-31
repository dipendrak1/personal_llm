"""Read-only MFCentral holdings and transactions from a configured XLSX report."""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.utils.datetime import from_excel


MF_CAS_PATH_ENV = "MF_CAS_XLSX"
PORTFOLIO_SHEET = "Portfolio Details"
TRANSACTION_SHEET = "Transaction Details"
HEADER_SEARCH_ROWS = 50
MAX_TRANSACTION_PAGE_SIZE = 500

_HOLDING_COLUMNS = {
    "scheme_name": "schemename",
    "amc_name": "amcname",
    "category": "category",
    "folio_no": "foliono",
    "invested_value": "investedvalue",
    "current_value": "currentvalue",
    "returns": "returns",
    "units": "units",
}
_TRANSACTION_COLUMNS = {
    "scheme_name": "schemename",
    "description": "transactiondescription",
    "date": "date",
    "nav": "nav",
    "units": "units",
    "amount": "amount",
}
_CONTRIBUTION_TERMS = (
    "purchase",
    "sip",
    "subscription",
    "systematic",
    "contribution",
    "lump sum",
    "lumpsum",
)
_NON_CONTRIBUTION_TERMS = (
    "switch",
    "stp",
    "dividend",
    "reinvest",
    "redemption",
    "sell",
    "reversal",
    "refund",
    "withdraw",
)


class MFCasError(ValueError):
    """Raised when the configured MFCentral workbook is missing or invalid."""


def _normalize_header(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _find_header_row(
    sheet: Any,
    required_columns: dict[str, str],
    sheet_name: str,
) -> tuple[int, dict[str, int]]:
    max_row = min(sheet.max_row or HEADER_SEARCH_ROWS, HEADER_SEARCH_ROWS)
    for row_number, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=max_row, values_only=True),
        start=1,
    ):
        columns = {
            _normalize_header(value): index
            for index, value in enumerate(row)
            if _normalize_header(value)
        }
        if all(column in columns for column in required_columns.values()):
            return row_number, {
                field: columns[column] for field, column in required_columns.items()
            }
    raise MFCasError(
        f"The '{sheet_name}' sheet is missing the expected headers."
    )


def _parse_number(
    value: object,
    field: str,
    row_number: int,
    sheet_name: str,
) -> int | float:
    try:
        if isinstance(value, bool) or value is None:
            raise InvalidOperation
        amount = Decimal(str(value).strip().replace(",", "").replace("₹", ""))
    except (InvalidOperation, AttributeError) as exc:
        raise MFCasError(
            f"Invalid {field} in the '{sheet_name}' sheet, row {row_number}."
        ) from exc
    if not amount.is_finite():
        raise MFCasError(
            f"Invalid {field} in the '{sheet_name}' sheet, row {row_number}."
        )
    if amount == amount.to_integral_value():
        return int(amount)
    return float(amount)


def _open_configured_workbook() -> Any:
    path_value = os.environ.get(MF_CAS_PATH_ENV, "").strip()
    if not path_value:
        raise MFCasError(
            f"{MF_CAS_PATH_ENV} is not set. Configure it to your MFCentral "
            "detailed-report XLSX file."
        )

    path = Path(path_value).expanduser()
    if not path.is_file():
        raise MFCasError(
            f"The workbook configured by {MF_CAS_PATH_ENV} does not exist "
            "or is not a file."
        )

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, OSError, ValueError) as exc:
        raise MFCasError(
            f"Could not open the workbook configured by {MF_CAS_PATH_ENV} "
            "as a valid XLSX file."
        ) from exc
    return workbook


def _get_sheet(workbook: Any, sheet_name: str) -> Any:
    if sheet_name not in workbook.sheetnames:
        raise MFCasError(f"The configured workbook has no '{sheet_name}' sheet.")
    return workbook[sheet_name]


def _parse_transaction_date(value: object, row_number: int) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        parsed = from_excel(value)
        if isinstance(parsed, datetime):
            return parsed.date()
        if isinstance(parsed, date):
            return parsed
    if isinstance(value, str):
        normalized = value.strip()
        for date_format in (
            "%Y-%m-%d",
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%d-%b-%Y",
            "%d-%b-%y",
            "%d %b %Y",
            "%d/%b/%Y",
        ):
            try:
                return datetime.strptime(normalized, date_format).date()
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(normalized).date()
        except ValueError:
            pass
    raise MFCasError(
        f"Invalid transaction date in the '{TRANSACTION_SHEET}' sheet, "
        f"row {row_number}."
    )


def _parse_filter_date(value: str, field: str) -> date | None:
    if not isinstance(value, str):
        raise MFCasError(f"{field} must use YYYY-MM-DD format.")
    if not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise MFCasError(f"{field} must use YYYY-MM-DD format.") from exc


def _is_contribution(description: str) -> bool:
    normalized = description.casefold()
    if any(term in normalized for term in _NON_CONTRIBUTION_TERMS):
        return False
    return any(term in normalized for term in _CONTRIBUTION_TERMS)


def _read_transaction_records(
    sheet: Any,
) -> tuple[list[tuple[date, int, dict[str, Any]]], dict[str, str] | None]:
    header_row, columns = _find_header_row(
        sheet, _TRANSACTION_COLUMNS, TRANSACTION_SHEET
    )
    records: list[tuple[date, int, dict[str, Any]]] = []
    transaction_dates: list[date] = []
    for row_number, row in enumerate(
        sheet.iter_rows(min_row=header_row + 1, values_only=True),
        start=header_row + 1,
    ):
        description_value = row[columns["description"]]
        if description_value is None or description_value == "":
            continue
        if not isinstance(description_value, str):
            raise MFCasError(
                f"Invalid transaction description in the '{TRANSACTION_SHEET}' "
                f"sheet, row {row_number}."
            )
        description = description_value.strip()
        if not description:
            continue

        transaction_date = _parse_transaction_date(row[columns["date"]], row_number)
        scheme_value = row[columns["scheme_name"]]
        scheme_name = scheme_value.strip() if isinstance(scheme_value, str) else ""
        if not scheme_name:
            raise MFCasError(
                f"Missing scheme name in the '{TRANSACTION_SHEET}' sheet, "
                f"row {row_number}."
            )

        transaction: dict[str, Any] = {
            "scheme_name": scheme_name,
            "transaction_description": description,
            "date": transaction_date.isoformat(),
        }
        for field in ("nav", "units", "amount"):
            transaction[field] = _parse_number(
                row[columns[field]],
                field,
                row_number,
                TRANSACTION_SHEET,
            )
        records.append((transaction_date, row_number, transaction))
        transaction_dates.append(transaction_date)

    date_range = (
        {
            "from": min(transaction_dates).isoformat(),
            "to": max(transaction_dates).isoformat(),
        }
        if transaction_dates
        else None
    )
    return records, date_range


def get_mf_holdings() -> dict[str, Any]:
    """Read all current scheme-level fields from the configured MFCentral report.

    The workbook path is configured locally with MF_CAS_XLSX and is never
    supplied by the model.
    """
    workbook = _open_configured_workbook()
    try:
        sheet = _get_sheet(workbook, PORTFOLIO_SHEET)
        header_row, columns = _find_header_row(
            sheet, _HOLDING_COLUMNS, PORTFOLIO_SHEET
        )
        holdings: list[dict[str, Any]] = []
        for row_number, row in enumerate(
            sheet.iter_rows(min_row=header_row + 1, values_only=True),
            start=header_row + 1,
        ):
            scheme_value = row[columns["scheme_name"]]
            scheme_name = scheme_value.strip() if isinstance(scheme_value, str) else ""
            if not scheme_name:
                continue
            if _normalize_header(scheme_name) in {
                "total",
                "grandtotal",
                "overalltotal",
                "subtotal",
            }:
                continue

            text_fields: dict[str, str] = {}
            for field in ("amc_name", "category"):
                value = row[columns[field]]
                if not isinstance(value, str) or not value.strip():
                    raise MFCasError(
                        f"Missing {field.replace('_', ' ')} in the "
                        f"'{PORTFOLIO_SHEET}' sheet, row {row_number}."
                    )
                text_fields[field] = value.strip()

            folio_value = row[columns["folio_no"]]
            holding: dict[str, Any] = {
                "scheme_name": scheme_name,
                "folio_no": (
                    folio_value.strip()
                    if isinstance(folio_value, str)
                    else str(folio_value) if folio_value is not None else ""
                ),
                **text_fields,
            }
            for field in ("invested_value", "current_value", "returns", "units"):
                holding[field] = _parse_number(
                    row[columns[field]],
                    field.replace("_", " "),
                    row_number,
                    PORTFOLIO_SHEET,
                )
            holdings.append(holding)

        return {"holdings": holdings, "count": len(holdings)}
    finally:
        workbook.close()


def get_mf_transactions(
    scheme_name: str = "",
    description: str = "",
    from_date: str = "",
    to_date: str = "",
    offset: int = 0,
    limit: int = MAX_TRANSACTION_PAGE_SIZE,
) -> dict[str, Any]:
    """Search and page all transaction fields from the configured MFCentral XLSX."""
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise MFCasError("offset must be a non-negative integer.")
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_TRANSACTION_PAGE_SIZE
    ):
        raise MFCasError(
            f"limit must be between 1 and {MAX_TRANSACTION_PAGE_SIZE}."
        )
    if not isinstance(scheme_name, str):
        raise MFCasError("scheme_name must be text.")
    if not isinstance(description, str):
        raise MFCasError("description must be text.")

    start_date = _parse_filter_date(from_date, "from_date")
    end_date = _parse_filter_date(to_date, "to_date")
    if start_date and end_date and end_date < start_date:
        raise MFCasError("to_date must be on or after from_date.")

    requested_scheme = scheme_name.strip().casefold()
    requested_description = description.strip().casefold()
    workbook = _open_configured_workbook()
    try:
        sheet = _get_sheet(workbook, TRANSACTION_SHEET)
        records, date_range = _read_transaction_records(sheet)
        matching_records = [
            (transaction_date, row_number, transaction)
            for transaction_date, row_number, transaction in records
            if (
                not requested_scheme
                or requested_scheme in transaction["scheme_name"].casefold()
            )
            and (
                not requested_description
                or requested_description
                in transaction["transaction_description"].casefold()
            )
            and (start_date is None or transaction_date >= start_date)
            and (end_date is None or transaction_date <= end_date)
        ]
        matching_records.sort(key=lambda record: (record[0], record[1]))
        total = len(matching_records)
        page = matching_records[offset : offset + limit]
        return {
            "transactions": [transaction for _, _, transaction in page],
            "transaction_date_range": date_range,
            "pagination": {
                "offset": offset,
                "limit": limit,
                "total": total,
                "has_more": offset + len(page) < total,
            },
        }
    finally:
        workbook.close()


def get_mf_latest_contribution() -> dict[str, Any]:
    """Return the newest purchase/SIP-like contribution in the configured report.

    Internal switches, dividend reinvestments, redemptions, and reversals are
    excluded. If multiple contributions share the latest date, all are returned.
    """
    workbook = _open_configured_workbook()
    try:
        sheet = _get_sheet(workbook, TRANSACTION_SHEET)
        records, date_range = _read_transaction_records(sheet)
        contributions = [
            (transaction_date, transaction)
            for transaction_date, _, transaction in records
            if _is_contribution(transaction["transaction_description"])
        ]
        latest_date = max((item[0] for item in contributions), default=None)
        latest_contributions = [
            transaction
            for transaction_date, transaction in contributions
            if transaction_date == latest_date
        ]
        return {
            "latest_contribution_date": (
                latest_date.isoformat() if latest_date is not None else None
            ),
            "latest_contributions": latest_contributions,
            "transaction_date_range": date_range,
        }
    finally:
        workbook.close()
