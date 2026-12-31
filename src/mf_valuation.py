"""Read-only mutual-fund valuation using MFCentral units and MFAPI NAVs."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from typing import Any

try:
    from .mf_holdings import MFCasError, get_mf_holdings
except ImportError:
    from mf_holdings import MFCasError, get_mf_holdings


MFAPI_BASE_URL = "https://api.mfapi.in/mf"
TIMEOUT_SECONDS = 10
_CENT = Decimal("0.01")
_IGNORED_SCHEME_WORDS = {"plan", "option"}


class MFValuationError(ValueError):
    """Raised when MFAPI cannot provide valid NAV data."""


def _read_json(url: str) -> Any:
    try:
        with urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 429:
            raise MFValuationError("MFAPI rate limit reached. Try again later.") from exc
        raise MFValuationError(f"MFAPI returned HTTP {exc.code}.") from exc
    except TimeoutError as exc:
        raise MFValuationError("MFAPI request timed out.") from exc
    except (URLError, OSError) as exc:
        raise MFValuationError(
            f"MFAPI network request failed ({type(exc).__name__})."
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MFValuationError("MFAPI returned an invalid response.") from exc


def _scheme_key(name: str) -> tuple[str, ...]:
    words = re.findall(r"[a-z0-9]+", name.casefold())
    return tuple(sorted(word for word in words if word not in _IGNORED_SCHEME_WORDS))


def _parse_decimal(
    value: object,
    field: str,
    *,
    source: str,
    allow_zero: bool = False,
) -> Decimal:
    try:
        if isinstance(value, bool) or value is None:
            raise InvalidOperation
        parsed = Decimal(str(value).strip().replace(",", ""))
    except (InvalidOperation, AttributeError) as exc:
        raise MFValuationError(f"{source} returned an invalid {field}.") from exc
    if not parsed.is_finite() or parsed < 0 or (parsed == 0 and not allow_zero):
        raise MFValuationError(f"{source} returned an invalid {field}.")
    return parsed


def _parse_scheme_code(value: object) -> int:
    if isinstance(value, bool) or not (
        isinstance(value, int)
        or isinstance(value, str)
        and re.fullmatch(r"\d+", value)
    ):
        raise MFValuationError("MFAPI returned an invalid scheme code.")
    try:
        scheme_code = int(value)
    except (TypeError, ValueError) as exc:
        raise MFValuationError("MFAPI returned an invalid scheme code.") from exc
    if scheme_code <= 0:
        raise MFValuationError("MFAPI returned an invalid scheme code.")
    return scheme_code


def search_mf_schemes(query: str) -> dict[str, Any]:
    """Search MFAPI scheme names and return official names with scheme codes."""
    if not isinstance(query, str) or not query.strip():
        raise MFValuationError("Enter a mutual-fund name to search.")
    normalized_query = query.strip()
    payload = _read_json(
        f"{MFAPI_BASE_URL}/search?{urlencode({'q': normalized_query})}"
    )
    if not isinstance(payload, list) or any(
        not isinstance(item, dict) for item in payload
    ):
        raise MFValuationError("MFAPI returned invalid scheme-search results.")

    matches: list[dict[str, Any]] = []
    for item in payload:
        name = item.get("schemeName")
        if not isinstance(name, str) or not name.strip():
            raise MFValuationError("MFAPI returned an invalid scheme name.")
        matches.append(
            {
                "scheme_code": _parse_scheme_code(item.get("schemeCode")),
                "scheme_name": name.strip(),
            }
        )
    max_matches = 20
    return {
        "query": normalized_query,
        "matches": matches[:max_matches],
        "match_count": len(matches),
        "truncated": len(matches) > max_matches,
        "source": "MFAPI",
    }


def _fetch_latest_nav(scheme_code: int) -> tuple[Decimal, str, str | None]:
    payload = _read_json(f"{MFAPI_BASE_URL}/{scheme_code}/latest")
    if not isinstance(payload, dict):
        raise MFValuationError("MFAPI returned an invalid latest-NAV response.")
    records = payload.get("data")
    if not isinstance(records, list) or not records or not isinstance(records[0], dict):
        raise MFValuationError("MFAPI returned no latest NAV.")

    record = records[0]
    nav = _parse_decimal(record.get("nav"), "NAV", source="MFAPI")
    nav_date = record.get("date")
    if not isinstance(nav_date, str):
        raise MFValuationError("MFAPI returned an invalid NAV date.")
    try:
        datetime.strptime(nav_date, "%d-%m-%Y")
    except ValueError as exc:
        raise MFValuationError("MFAPI returned an invalid NAV date.") from exc
    metadata = payload.get("meta")
    scheme_name = (
        metadata.get("scheme_name")
        if isinstance(metadata, dict)
        and isinstance(metadata.get("scheme_name"), str)
        else None
    )
    return nav, nav_date, scheme_name


def get_mf_latest_nav(scheme_code: int) -> dict[str, Any]:
    """Get MFAPI's latest published NAV by its numeric scheme code."""
    if isinstance(scheme_code, bool) or not isinstance(scheme_code, int):
        raise MFValuationError("Scheme code must be a positive integer.")
    if scheme_code <= 0:
        raise MFValuationError("Scheme code must be a positive integer.")

    nav, nav_date, scheme_name = _fetch_latest_nav(scheme_code)
    return {
        "scheme_code": scheme_code,
        "scheme_name": scheme_name,
        "nav": float(nav),
        "nav_date": nav_date,
        "source": "MFAPI",
        "note": "Latest published NAV; this is not a live price.",
    }


def get_mf_historical_nav(
    scheme_code: int,
    from_date: str,
    to_date: str = "",
) -> dict[str, Any]:
    """Get MFAPI NAV records for one date or an inclusive ISO date range."""
    if isinstance(scheme_code, bool) or not isinstance(scheme_code, int):
        raise MFValuationError("Scheme code must be a positive integer.")
    if scheme_code <= 0:
        raise MFValuationError("Scheme code must be a positive integer.")
    if not isinstance(from_date, str):
        raise MFValuationError("from_date must use YYYY-MM-DD format.")
    try:
        start = date.fromisoformat(from_date)
    except ValueError as exc:
        raise MFValuationError("from_date must use YYYY-MM-DD format.") from exc
    if start.isoformat() != from_date:
        raise MFValuationError("from_date must use YYYY-MM-DD format.")

    if not isinstance(to_date, str):
        raise MFValuationError("to_date must use YYYY-MM-DD format.")
    end_text = to_date.strip() or from_date
    try:
        end = date.fromisoformat(end_text)
    except ValueError as exc:
        raise MFValuationError("to_date must use YYYY-MM-DD format.") from exc
    if end.isoformat() != end_text:
        raise MFValuationError("to_date must use YYYY-MM-DD format.")
    if end < start:
        raise MFValuationError("to_date must be on or after from_date.")

    query = urlencode({"startDate": start.isoformat(), "endDate": end.isoformat()})
    payload = _read_json(f"{MFAPI_BASE_URL}/{scheme_code}?{query}")
    if not isinstance(payload, dict):
        raise MFValuationError("MFAPI returned an invalid NAV-history response.")
    records = payload.get("data")
    if not isinstance(records, list):
        raise MFValuationError("MFAPI returned invalid historical NAV records.")

    historical_navs: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise MFValuationError("MFAPI returned an invalid historical NAV record.")
        raw_date = record.get("date")
        if not isinstance(raw_date, str):
            raise MFValuationError("MFAPI returned an invalid NAV date.")
        try:
            nav_date = datetime.strptime(raw_date, "%d-%m-%Y").date()
        except ValueError as exc:
            raise MFValuationError("MFAPI returned an invalid NAV date.") from exc
        if not start <= nav_date <= end:
            raise MFValuationError("MFAPI returned a NAV outside the requested dates.")
        nav = _parse_decimal(record.get("nav"), "NAV", source="MFAPI")
        historical_navs.append(
            {"date": nav_date.isoformat(), "nav": float(nav)}
        )
    historical_navs.sort(key=lambda item: item["date"])

    metadata = payload.get("meta")
    scheme_name = (
        metadata.get("scheme_name")
        if isinstance(metadata, dict)
        and isinstance(metadata.get("scheme_name"), str)
        else None
    )
    return {
        "scheme_code": scheme_code,
        "scheme_name": scheme_name,
        "from_date": start.isoformat(),
        "to_date": end.isoformat(),
        "nav_history": historical_navs,
        "count": len(historical_navs),
        "source": "MFAPI",
        "note": (
            "Published NAV history for the requested period; dates without "
            "a published NAV are not included."
        ),
    }


def get_mf_current_valuation() -> dict[str, Any]:
    """Value configured MFCentral units using uniquely matched latest MFAPI NAVs.

    Exact scheme-name tokens are matched without regard to word order or the
    generic words "plan" and "option". Ambiguous or unmatched names are not
    guessed and are reported separately from successful valuations.
    """
    try:
        holdings = get_mf_holdings()["holdings"]
    except MFCasError as exc:
        raise MFValuationError(str(exc)) from exc

    valuations: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    search_cache: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    nav_cache: dict[int, tuple[Decimal, str, str | None]] = {}
    total = Decimal("0")

    for holding in holdings:
        name = holding["scheme_name"]
        key = _scheme_key(name)
        if key not in search_cache:
            query = urlencode({"q": name})
            results = _read_json(f"{MFAPI_BASE_URL}/search?{query}")
            if not isinstance(results, list) or any(
                not isinstance(item, dict) for item in results
            ):
                raise MFValuationError("MFAPI returned invalid scheme-search results.")
            search_cache[key] = results

        candidates = [
            item
            for item in search_cache[key]
            if isinstance(item.get("schemeName"), str)
            and _scheme_key(item["schemeName"]) == key
        ]
        if len(candidates) != 1:
            unresolved.append(
                {
                    "scheme_name": name,
                    "reason": (
                        "No exact scheme match"
                        if not candidates
                        else "Multiple exact scheme matches"
                    ),
                    "candidates": [
                        item["schemeName"]
                        for item in candidates
                        if isinstance(item.get("schemeName"), str)
                    ],
                }
            )
            continue

        scheme_code = _parse_scheme_code(candidates[0].get("schemeCode"))

        if scheme_code not in nav_cache:
            nav_cache[scheme_code] = _fetch_latest_nav(scheme_code)
        nav, nav_date, _api_scheme_name = nav_cache[scheme_code]
        units = _parse_decimal(
            holding.get("units"),
            "holding units",
            source="MFCentral report",
            allow_zero=True,
        )
        value = (units * nav).quantize(_CENT, rounding=ROUND_HALF_UP)
        total += value
        valuations.append(
            {
                "scheme_name": name,
                "matched_scheme_name": candidates[0]["schemeName"],
                "scheme_code": scheme_code,
                "units": float(units),
                "nav": float(nav),
                "nav_date": nav_date,
                "estimated_current_value": float(value),
            }
        )

    return {
        "valuations": valuations,
        "unresolved_schemes": unresolved,
        "total_estimated_current_value": float(
            total.quantize(_CENT, rounding=ROUND_HALF_UP)
        ),
        "valuation_status": "partial" if unresolved else "complete",
        "valuation_note": (
            "Estimate from MFCentral report units multiplied by MFAPI's latest "
            "published NAV; this is not a live price. Units may be outdated if "
            "the report predates purchases, redemptions, switches, or SIPs."
        ),
    }
