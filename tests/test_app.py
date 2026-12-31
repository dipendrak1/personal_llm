"""Focused tests for local MCP tools and Gemini/MCP routing."""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from google.genai import interactions as genai_interactions
from mcp import Client
from mcp.types import TextContent

import main
import src.gemini_stream as gemini_stream
import src.mcp_tools as mcp_tools
import src.kite_tradebook as kite_tradebook
import src.mf_holdings as mf_holdings
import src.mf_valuation as mf_valuation
import src.stocks as stocks
import src.weather as weather
import src.web_search as web_search


class MockResponse:
    def __init__(self, value: Any) -> None:
        self.payload = json.dumps(value).encode("utf-8")

    def __enter__(self) -> MockResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


class WeatherAndStockTests(unittest.TestCase):
    def test_weather_normalizes_bangalore_and_formats_observations(self) -> None:
        geocoding = {"results": [{"name": "Bengaluru", "admin1": "Karnataka", "country": "India",
                                  "latitude": 12.97, "longitude": 77.59}]}
        forecast = {
            "current": {
                "time": "2026-12-31T12:00",
                "temperature_2m": 22.4,
                "apparent_temperature": 23.0,
                "relative_humidity_2m": 61,
                "precipitation": 0.0,
                "weather_code": 1,
                "wind_speed_10m": 7.2,
                "wind_direction_10m": 180,
            },
            "current_units": {"temperature_2m": "°C"},
        }
        with patch("src.weather.urlopen", side_effect=[MockResponse(geocoding), MockResponse(forecast)]) as open_url:
            result = weather.get_current_weather("Banglore")

        first_query = parse_qs(urlparse(open_url.call_args_list[0].args[0]).query)
        self.assertEqual(first_query["name"], ["Bengaluru"])
        self.assertIn("22.4 °C", result)
        self.assertIn("Open-Meteo", result)
        self.assertIn("2026-12-31T12:00", result)

    def test_weather_reports_empty_and_unknown_locations(self) -> None:
        with self.assertRaisesRegex(weather.WeatherLookupError, "cannot be empty"):
            weather.get_current_weather("   ")
        with patch("src.weather.urlopen", return_value=MockResponse({"results": []})):
            with self.assertRaisesRegex(weather.WeatherLookupError, "could not find"):
                weather.get_current_weather("Nowhere")
        with patch("src.weather.urlopen", side_effect=TimeoutError):
            with self.assertRaisesRegex(weather.WeatherLookupError, "timed out"):
                weather.get_current_weather("Boston")

    def test_us_quote_is_normalized_and_caveated(self) -> None:
        payload = {
            "Global Quote": {
                "01. symbol": "AAPL",
                "05. price": "250.00",
                "07. latest trading day": "2026-12-30",
            }
        }
        with patch.dict("os.environ", {"ALPHA_VANTAGE_API_KEY": "test-key"}):
            with patch("src.stocks.urlopen", return_value=MockResponse(payload)) as open_url:
                result = stocks.get_stock_quote(" aapl ")
        query = parse_qs(urlparse(open_url.call_args.args[0]).query)
        self.assertEqual(query["symbol"], ["AAPL"])
        self.assertIn("2026-12-30", result)
        self.assertIn("may be delayed", result)
        self.assertIn("does not establish real-time pricing", result)

    def test_us_quote_reports_missing_key_and_provider_rate_limit(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(stocks.StockQuoteError, "ALPHA_VANTAGE_API_KEY"):
                stocks.get_stock_quote("IBM")
        with patch.dict("os.environ", {"ALPHA_VANTAGE_API_KEY": "test-key"}):
            with patch("src.stocks.urlopen", return_value=MockResponse({"Note": "API call frequency exceeded"})):
                with self.assertRaisesRegex(stocks.StockQuoteError, "rate limit"):
                    stocks.get_stock_quote("IBM")
            with patch("src.stocks.urlopen", side_effect=TimeoutError):
                with self.assertRaisesRegex(stocks.StockQuoteError, "timed out"):
                    stocks.get_stock_quote("IBM")


class MFValuationTests(unittest.TestCase):
    def test_search_returns_official_scheme_names_and_codes(self) -> None:
        search_results = [
            {
                "schemeCode": 12345,
                "schemeName": "Example Equity Fund - Direct Plan - Growth",
            }
        ]
        with patch(
            "src.mf_valuation.urlopen",
            return_value=MockResponse(search_results),
        ) as open_url:
            result = mf_valuation.search_mf_schemes("  Example Equity  ")

        query = parse_qs(urlparse(open_url.call_args.args[0]).query)
        self.assertEqual(query["q"], ["Example Equity"])
        self.assertEqual(
            result["matches"],
            [
                {
                    "scheme_code": 12345,
                    "scheme_name": "Example Equity Fund - Direct Plan - Growth",
                }
            ],
        )
        self.assertFalse(result["truncated"])

    def test_latest_nav_can_be_looked_up_by_scheme_code(self) -> None:
        latest_nav = {
            "meta": {"scheme_name": "Example Equity Fund - Direct Plan - Growth"},
            "data": [{"date": "31-12-2026", "nav": "125.50000"}],
        }
        with patch(
            "src.mf_valuation.urlopen",
            return_value=MockResponse(latest_nav),
        ) as open_url:
            result = mf_valuation.get_mf_latest_nav(12345)

        self.assertEqual(
            open_url.call_args.args[0],
            f"{mf_valuation.MFAPI_BASE_URL}/12345/latest",
        )
        self.assertEqual(result["scheme_code"], 12345)
        self.assertEqual(
            result["scheme_name"],
            "Example Equity Fund - Direct Plan - Growth",
        )
        self.assertEqual(result["nav"], 125.5)
        self.assertEqual(result["nav_date"], "31-12-2026")

    def test_historical_nav_returns_sorted_records_for_requested_date_range(self) -> None:
        history = {
            "meta": {"scheme_name": "Example Equity Fund - Direct Plan - Growth"},
            "data": [
                {"date": "31-12-2026", "nav": "125.50000"},
                {"date": "30-12-2026", "nav": "124.25000"},
            ],
        }
        with patch(
            "src.mf_valuation.urlopen",
            return_value=MockResponse(history),
        ) as open_url:
            result = mf_valuation.get_mf_historical_nav(
                12345, "2026-12-30", "2026-12-31"
            )

        query = parse_qs(urlparse(open_url.call_args.args[0]).query)
        self.assertEqual(query["startDate"], ["2026-12-30"])
        self.assertEqual(query["endDate"], ["2026-12-31"])
        self.assertEqual(
            result["nav_history"],
            [
                {"date": "2026-12-30", "nav": 124.25},
                {"date": "2026-12-31", "nav": 125.5},
            ],
        )
        self.assertEqual(result["count"], 2)

        with self.assertRaisesRegex(mf_valuation.MFValuationError, "on or after"):
            mf_valuation.get_mf_historical_nav(
                12345, "2026-12-31", "2026-12-30"
            )

    def test_values_units_with_unique_latest_nav_and_reports_date(self) -> None:
        holdings = {
            "holdings": [
                {
                    "scheme_name": (
                        "Example Equity Fund - Growth Option - Direct Plan"
                    ),
                    "units": 10.25,
                }
            ]
        }
        search_results = [
            {
                "schemeCode": 12345,
                "schemeName": "Example Equity Fund - Direct Plan - Growth",
            }
        ]
        latest_nav = {
            "status": "SUCCESS",
            "data": [{"date": "31-12-2026", "nav": "125.50000"}],
        }
        with patch("src.mf_valuation.get_mf_holdings", return_value=holdings):
            with patch(
                "src.mf_valuation.urlopen",
                side_effect=[MockResponse(search_results), MockResponse(latest_nav)],
            ) as open_url:
                result = mf_valuation.get_mf_current_valuation()

        self.assertEqual(len(open_url.call_args_list), 2)
        self.assertEqual(
            result["valuations"][0]["estimated_current_value"], 1286.38
        )
        self.assertEqual(result["valuations"][0]["nav_date"], "31-12-2026")
        self.assertEqual(result["valuation_status"], "complete")
        self.assertIn("not a live price", result["valuation_note"])

    def test_unmatched_schemes_are_explicit_and_not_guessed(self) -> None:
        holdings = {"holdings": [{"scheme_name": "Unknown Fund", "units": 2}]}
        with patch("src.mf_valuation.get_mf_holdings", return_value=holdings):
            with patch(
                "src.mf_valuation.urlopen", return_value=MockResponse([])
            ):
                result = mf_valuation.get_mf_current_valuation()

        self.assertEqual(result["valuation_status"], "partial")
        self.assertEqual(result["valuations"], [])
        self.assertEqual(
            result["unresolved_schemes"][0]["reason"], "No exact scheme match"
        )
        self.assertEqual(result["total_estimated_current_value"], 0)

    def test_reports_mfapi_provider_errors(self) -> None:
        from urllib.error import HTTPError

        with patch("src.mf_valuation.get_mf_holdings", return_value={"holdings": []}):
            # An empty portfolio needs no network requests.
            self.assertEqual(
                mf_valuation.get_mf_current_valuation()["valuation_status"],
                "complete",
            )
        with patch(
            "src.mf_valuation.get_mf_holdings",
            return_value={"holdings": [{"scheme_name": "Example Fund", "units": 1}]},
        ):
            with patch(
                "src.mf_valuation.urlopen",
                side_effect=HTTPError(
                    mf_valuation.MFAPI_BASE_URL,
                    429,
                    "rate limited",
                    {},
                    None,
                ),
            ):
                with self.assertRaisesRegex(
                    mf_valuation.MFValuationError, "rate limit"
                ):
                    mf_valuation.get_mf_current_valuation()


class WebSearchTests(unittest.TestCase):
    def test_tavily_search_uses_low_cost_request_and_returns_citations(self) -> None:
        payload = {
            "results": [
                {
                    "title": "Silver market discussion",
                    "url": "https://example.com/silver",
                    "content": "Recent silver commentary &amp; analysis.",
                    "published_date": "2026-12-30",
                }
            ]
        }
        with patch.dict("os.environ", {"TAVILY_API_KEY": "test-key"}, clear=True):
            with patch(
                "src.web_search.urlopen", return_value=MockResponse(payload)
            ) as open_url:
                result = web_search.search_web("  silver discussion  ")

        request = open_url.call_args.args[0]
        request_body = json.loads(request.data)
        self.assertEqual(request.full_url, web_search.TAVILY_SEARCH_URL)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request_body["query"], "silver discussion")
        self.assertEqual(request_body["search_depth"], "fast")
        self.assertEqual(request_body["max_results"], 5)
        self.assertFalse(request_body["include_answer"])
        self.assertFalse(request_body["include_raw_content"])
        self.assertEqual(result["results"][0]["url"], "https://example.com/silver")
        self.assertEqual(
            result["results"][0]["content"],
            "Recent silver commentary & analysis.",
        )
        self.assertEqual(result["results"][0]["published_date"], "2026-12-30")
        self.assertIn("not a complete", result["coverage_note"])

    def test_tavily_search_reports_missing_key_and_invalid_sources(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(
                web_search.TavilySearchError, "TAVILY_API_KEY"
            ):
                web_search.search_web("silver")

        invalid_response = {
            "results": [
                {
                    "title": "Invalid source",
                    "url": "javascript:alert(1)",
                    "content": "Untrusted snippet.",
                }
            ]
        }
        with patch.dict("os.environ", {"TAVILY_API_KEY": "test-key"}, clear=True):
            with patch(
                "src.web_search.urlopen",
                return_value=MockResponse(invalid_response),
            ):
                with self.assertRaisesRegex(
                    web_search.TavilySearchError, "invalid search result"
                ):
                    web_search.search_web("silver")

    def test_tavily_search_surfaces_rate_limit(self) -> None:
        from urllib.error import HTTPError

        error = HTTPError(
            web_search.TAVILY_SEARCH_URL, 429, "rate limited", {}, None
        )
        with patch.dict("os.environ", {"TAVILY_API_KEY": "test-key"}, clear=True):
            with patch("src.web_search.urlopen", side_effect=error):
                with self.assertRaisesRegex(
                    web_search.TavilySearchError, "rate limit"
                ):
                    web_search.search_web("silver")


class KiteTradebookTests(unittest.TestCase):
    CSV_CONTENT = (
        "Trade ID,Order ID,Exchange,Trading Symbol,Instrument Token,Product,"
        "Transaction Type,Quantity,Price,Trade Timestamp\n"
        "1,101,NSE,INFY,408065,CNC,BUY,2,100.5,2026-03-01T10:00:00+05:30\n"
        "2,102,NSE,TCS,295321,CNC,BUY,1,200.0,2026-03-02T10:00:00+05:30\n"
        "3,103,NSE,INFY,408065,CNC,SELL,1,150.0,2026-03-03T10:00:00+05:30\n"
    )
    KITE_EXPORT_CONTENT = (
        "symbol,isin,trade_date,exchange,segment,series,trade_type,auction,"
        "quantity,price,trade_id,order_id,order_execution_time\n"
        "FRACTAL,INE0L1Y01014,2026-03-01,NSE,EQ,EQ,BUY,False,3,200.5,"
        "trade-1,order-1,2026-03-01T10:00:00\n"
    )

    def test_tradebook_filters_by_symbol_and_paginates_in_time_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "tradebook.csv"
            path.write_text(self.CSV_CONTENT, encoding="utf-8")
            with patch.dict("os.environ", {"KITE_TRADEBOOK_CSV": str(path)}):
                first_page = kite_tradebook.get_kite_trade_history(
                    symbol="nse:infy",
                    from_date="2026-03-01",
                    to_date="2026-03-31",
                    limit=1,
                )
                second_page = kite_tradebook.get_kite_trade_history(
                    symbol="INFY",
                    from_date="2026-03-01",
                    to_date="2026-03-31",
                    offset=1,
                    limit=1,
                )

        self.assertEqual(first_page["trades"][0]["transaction_type"], "BUY")
        self.assertEqual(first_page["trades"][0]["quantity"], 2)
        self.assertTrue(first_page["pagination"]["has_more"])
        self.assertEqual(second_page["trades"][0]["transaction_type"], "SELL")
        self.assertFalse(second_page["pagination"]["has_more"])
        self.assertEqual(second_page["pagination"]["total"], 2)

    def test_tradebook_folder_combines_files_before_filtering_and_paging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            folder = Path(temporary_directory)
            rows = self.CSV_CONTENT.splitlines()
            older_trade = rows[1].replace("2026-03-01", "2024-03-01")
            newer_trade = rows[3].replace("2026-03-03", "2025-03-03")
            (folder / "2025.csv").write_text(
                f"{rows[0]}\n{newer_trade}\n", encoding="utf-8"
            )
            (folder / "2024.csv").write_text(
                f"{rows[0]}\n{older_trade}\n", encoding="utf-8"
            )
            (folder / "notes.txt").write_text("ignored", encoding="utf-8")

            with patch.dict("os.environ", {"KITE_TRADEBOOK_CSV": str(folder)}):
                first_page = kite_tradebook.get_kite_trade_history(
                    symbol="INFY", limit=1
                )
                second_page = kite_tradebook.get_kite_trade_history(
                    symbol="INFY", offset=1, limit=1
                )

        self.assertEqual(first_page["pagination"]["total"], 2)
        self.assertTrue(first_page["pagination"]["has_more"])
        self.assertTrue(
            first_page["trades"][0]["timestamp"].startswith("2024-03-01")
        )
        self.assertFalse(second_page["pagination"]["has_more"])
        self.assertTrue(
            second_page["trades"][0]["timestamp"].startswith("2025-03-03")
        )

    def test_reads_kite_console_export_column_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "kite-export.csv"
            path.write_text(self.KITE_EXPORT_CONTENT, encoding="utf-8")
            with patch.dict("os.environ", {"KITE_TRADEBOOK_CSV": str(path)}):
                result = kite_tradebook.get_kite_trade_history(symbol="FRACTAL")

        self.assertEqual(result["trades"][0]["transaction_type"], "BUY")
        self.assertEqual(result["trades"][0]["timestamp"], "2026-03-01T10:00:00")

    def test_tradebook_requires_configured_file_and_valid_columns(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(kite_tradebook.TradebookError, "KITE_TRADEBOOK_CSV"):
                kite_tradebook.get_kite_trade_history()

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "invalid.csv"
            path.write_text("symbol,price\nINFY,100\n", encoding="utf-8")
            with patch.dict("os.environ", {"KITE_TRADEBOOK_CSV": str(path)}):
                with self.assertRaisesRegex(kite_tradebook.TradebookError, "missing required columns"):
                    kite_tradebook.get_kite_trade_history()

        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch.dict(
                "os.environ", {"KITE_TRADEBOOK_CSV": temporary_directory}
            ):
                with self.assertRaisesRegex(
                    kite_tradebook.TradebookError, "No CSV files"
                ):
                    kite_tradebook.get_kite_trade_history()


class MFHoldingsTests(unittest.TestCase):
    HEADERS = (
        "Scheme Name",
        "AMC Name",
        "Category",
        "Folio No.",
        "Invested Value",
        "Current Value",
        "Returns",
        "Units",
    )

    @staticmethod
    def _write_report(path: Path, *, valid_headers: bool = True) -> None:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Portfolio Details"
        headers = (
            MFHoldingsTests.HEADERS
            if valid_headers
            else ("Scheme", "Current Value")
        )
        for column, value in enumerate(headers, start=1):
            sheet.cell(row=12, column=column, value=value)
        if valid_headers:
            sheet.append([])
            sheet.append(
                [
                    "Example Equity Fund",
                    "Example AMC",
                    "Equity",
                    "folio-private",
                    1000,
                    1250.5,
                    250.5,
                    10.25,
                ]
            )
            sheet.append(
                ["Grand Total", None, None, None, 1000, 1250.5, 250.5, 10.25]
            )
            transactions = workbook.create_sheet("Transaction Details")
            transaction_headers = (
                "Scheme Name",
                "Transaction Description",
                "Date",
                "NAV",
                "Units",
                "Amount",
            )
            for column, value in enumerate(transaction_headers, start=1):
                transactions.cell(row=9, column=column, value=value)
            transactions.append(
                [
                    "Example Equity Fund",
                    "Purchase",
                    "01-MAR-2026",
                    100,
                    2,
                    200,
                ]
            )
            transactions.append(
                [
                    "Example Growth Fund",
                    "Switch In",
                    "01-APR-2026",
                    150,
                    3,
                    450,
                ]
            )
            transactions.append(
                [
                    "Example SIP Fund",
                    "SIP Purchase",
                    "10-MAR-2026",
                    50,
                    10,
                    500,
                ]
            )
            transactions.append(
                [
                    "Example Debt Fund",
                    "Fresh Purchase",
                    "10-MAR-2026",
                    25,
                    20,
                    500,
                ]
            )
        workbook.save(path)
        workbook.close()

    def test_reads_scheme_holdings_without_returning_folio_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "mfc-report.xlsx"
            self._write_report(path)
            with patch.dict("os.environ", {"MF_CAS_XLSX": str(path)}):
                result = mf_holdings.get_mf_holdings()

        self.assertEqual(result["count"], 1)
        self.assertEqual(
            result["holdings"],
            [
                {
                    "scheme_name": "Example Equity Fund",
                    "folio_no": "folio-private",
                    "amc_name": "Example AMC",
                    "category": "Equity",
                    "invested_value": 1000,
                    "current_value": 1250.5,
                    "returns": 250.5,
                    "units": 10.25,
                }
            ],
        )
        self.assertEqual(result["holdings"][0]["folio_no"], "folio-private")

    def test_transaction_tool_returns_all_columns_and_pages_filtered_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "mfc-report.xlsx"
            self._write_report(path)
            with patch.dict("os.environ", {"MF_CAS_XLSX": str(path)}):
                first_page = mf_holdings.get_mf_transactions(limit=2)
                second_page = mf_holdings.get_mf_transactions(offset=2, limit=2)
                filtered = mf_holdings.get_mf_transactions(
                    scheme_name="sip",
                    description="purchase",
                    from_date="2026-03-01",
                    to_date="2026-03-31",
                )

        self.assertEqual(first_page["pagination"]["total"], 4)
        self.assertTrue(first_page["pagination"]["has_more"])
        self.assertEqual(len(first_page["transactions"]), 2)
        self.assertFalse(second_page["pagination"]["has_more"])
        self.assertEqual(len(second_page["transactions"]), 2)
        self.assertEqual(
            set(first_page["transactions"][0]),
            {
                "scheme_name",
                "transaction_description",
                "date",
                "nav",
                "units",
                "amount",
            },
        )
        self.assertEqual(filtered["pagination"]["total"], 1)
        self.assertEqual(
            filtered["transactions"][0]["scheme_name"], "Example SIP Fund"
        )
        self.assertEqual(
            first_page["transaction_date_range"],
            {"from": "2026-03-01", "to": "2026-04-01"},
        )

    def test_latest_contribution_uses_purchase_and_sip_rows_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "mfc-report.xlsx"
            self._write_report(path)
            with patch.dict("os.environ", {"MF_CAS_XLSX": str(path)}):
                result = mf_holdings.get_mf_latest_contribution()

        self.assertEqual(result["latest_contribution_date"], "2026-03-10")
        self.assertEqual(
            [item["scheme_name"] for item in result["latest_contributions"]],
            ["Example SIP Fund", "Example Debt Fund"],
        )
        self.assertEqual(
            result["transaction_date_range"],
            {"from": "2026-03-01", "to": "2026-04-01"},
        )
        self.assertNotIn("folio_no", result["latest_contributions"][0])

    def test_reports_missing_configuration_and_invalid_workbooks(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(mf_holdings.MFCasError, "MF_CAS_XLSX"):
                mf_holdings.get_mf_holdings()

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "bad.xlsx"
            path.write_text("not an xlsx", encoding="utf-8")
            with patch.dict("os.environ", {"MF_CAS_XLSX": str(path)}):
                with self.assertRaisesRegex(mf_holdings.MFCasError, "valid XLSX"):
                    mf_holdings.get_mf_holdings()

            self._write_report(path, valid_headers=False)
            with patch.dict("os.environ", {"MF_CAS_XLSX": str(path)}):
                with self.assertRaisesRegex(
                    mf_holdings.MFCasError, "missing the expected headers"
                ):
                    mf_holdings.get_mf_holdings()


class MCPIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Importing the server normally loads the user's local .env. Tests must not read it.
        with patch("dotenv.load_dotenv", return_value=False):
            cls.server = importlib.import_module("src.mcp_server")

    def test_tradebook_tool_is_registered_and_reads_configured_export(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "tradebook.csv"
            path.write_text(KiteTradebookTests.CSV_CONTENT, encoding="utf-8")

            async def exercise() -> tuple[list[str], object]:
                async with Client(self.server.mcp, raise_exceptions=True) as client:
                    tools = await client.list_tools()
                    result = await client.call_tool(
                        "get_kite_trade_history",
                        {"symbol": "INFY", "from_date": "2026-03-01"},
                    )
                    return [tool.name for tool in tools.tools], result

            with patch.dict("os.environ", {"KITE_TRADEBOOK_CSV": str(path)}):
                names, result = asyncio.run(exercise())

        self.assertIn("get_kite_trade_history", names)
        self.assertFalse(result.is_error)
        payload = json.loads(result.content[0].text)
        self.assertEqual(payload["trades"][0]["transaction_type"], "BUY")

    def test_mf_holdings_tool_is_registered_and_reads_configured_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "mfc-report.xlsx"
            MFHoldingsTests._write_report(path)

            async def exercise() -> tuple[
                list[str], object, object, object, object, object, object, object
            ]:
                async with Client(self.server.mcp, raise_exceptions=True) as client:
                    tools = await client.list_tools()
                    holdings_result = await client.call_tool("get_mf_holdings", {})
                    valuation_result = await client.call_tool(
                        "get_mf_current_valuation", {}
                    )
                    search_result = await client.call_tool(
                        "search_mf_schemes", {"query": "Example Equity"}
                    )
                    nav_result = await client.call_tool(
                        "get_mf_latest_nav", {"scheme_code": 12345}
                    )
                    history_result = await client.call_tool(
                        "get_mf_historical_nav",
                        {
                            "scheme_code": 12345,
                            "from_date": "2026-12-30",
                            "to_date": "2026-12-31",
                        },
                    )
                    contribution_result = await client.call_tool(
                        "get_mf_latest_contribution", {}
                    )
                    transactions_result = await client.call_tool(
                        "get_mf_transactions", {}
                    )
                    return (
                        [tool.name for tool in tools.tools],
                        holdings_result,
                        valuation_result,
                        search_result,
                        nav_result,
                        history_result,
                        contribution_result,
                        transactions_result,
                    )

            search_results = [
                {
                    "schemeCode": 12345,
                    "schemeName": "Example Equity Fund",
                }
            ]
            latest_nav = {
                "status": "SUCCESS",
                "data": [{"date": "31-12-2026", "nav": "125.5"}],
            }
            searched_schemes = [
                {
                    "schemeCode": 12345,
                    "schemeName": "Example Equity Fund",
                }
            ]
            nav_by_code = {
                "meta": {"scheme_name": "Example Equity Fund"},
                "data": [{"date": "31-12-2026", "nav": "125.5"}],
            }
            historical_nav = {
                "meta": {"scheme_name": "Example Equity Fund"},
                "data": [
                    {"date": "31-12-2026", "nav": "125.5"},
                    {"date": "30-12-2026", "nav": "124.25"},
                ],
            }
            with patch.dict("os.environ", {"MF_CAS_XLSX": str(path)}):
                with patch(
                    "src.mf_valuation.urlopen",
                    side_effect=[
                        MockResponse(search_results),
                        MockResponse(latest_nav),
                        MockResponse(searched_schemes),
                        MockResponse(nav_by_code),
                        MockResponse(historical_nav),
                    ],
                ):
                    (
                        names,
                        holdings_result,
                        valuation_result,
                        search_result,
                        nav_result,
                        history_result,
                        contribution_result,
                        transactions_result,
                    ) = asyncio.run(exercise())

        self.assertIn("get_mf_holdings", names)
        self.assertIn("get_mf_current_valuation", names)
        self.assertIn("search_mf_schemes", names)
        self.assertIn("get_mf_latest_nav", names)
        self.assertIn("get_mf_historical_nav", names)
        self.assertIn("get_mf_latest_contribution", names)
        self.assertIn("get_mf_transactions", names)
        self.assertFalse(holdings_result.is_error)
        self.assertFalse(valuation_result.is_error)
        self.assertFalse(search_result.is_error)
        self.assertFalse(nav_result.is_error)
        self.assertFalse(history_result.is_error)
        self.assertFalse(contribution_result.is_error)
        self.assertFalse(transactions_result.is_error)
        holdings_payload = json.loads(holdings_result.content[0].text)
        valuation_payload = json.loads(valuation_result.content[0].text)
        search_payload = json.loads(search_result.content[0].text)
        nav_payload = json.loads(nav_result.content[0].text)
        history_payload = json.loads(history_result.content[0].text)
        contribution_payload = json.loads(contribution_result.content[0].text)
        transactions_payload = json.loads(transactions_result.content[0].text)
        self.assertEqual(holdings_payload["count"], 1)
        self.assertEqual(
            valuation_payload["valuations"][0]["estimated_current_value"], 1286.38
        )
        self.assertEqual(search_payload["matches"][0]["scheme_code"], 12345)
        self.assertEqual(nav_payload["nav_date"], "31-12-2026")
        self.assertEqual(history_payload["count"], 2)
        self.assertEqual(
            contribution_payload["latest_contribution_date"], "2026-03-10"
        )
        self.assertEqual(holdings_payload["holdings"][0]["folio_no"], "folio-private")
        self.assertEqual(transactions_payload["pagination"]["total"], 4)

    def test_local_server_discovery_and_mocked_tool_calls(self) -> None:
        geocoding = {"results": [{"name": "Boston", "country": "United States",
                                  "latitude": 42.36, "longitude": -71.06}]}
        forecast = {"current": {"time": "2026-12-31T10:00", "temperature_2m": 3,
                                "apparent_temperature": 1, "relative_humidity_2m": 50,
                                "precipitation": 0, "weather_code": 0,
                                "wind_speed_10m": 4, "wind_direction_10m": 90}}
        quote = {"Global Quote": {"01. symbol": "IBM", "05. price": "300.00",
                                  "07. latest trading day": "2026-12-30"}}
        search = {
            "results": [
                {
                    "title": "Silver news",
                    "url": "https://example.com/silver",
                    "content": "Public discussion excerpt.",
                }
            ]
        }
        with patch("src.weather.urlopen", side_effect=[MockResponse(geocoding), MockResponse(forecast)]):
            with patch.dict(
                "os.environ",
                {
                    "ALPHA_VANTAGE_API_KEY": "test-key",
                    "TAVILY_API_KEY": "test-key",
                },
            ):
                with patch("src.stocks.urlopen", return_value=MockResponse(quote)):
                    with patch(
                        "src.web_search.urlopen", return_value=MockResponse(search)
                    ):
                        async def exercise() -> tuple[list[str], object, object, object]:
                            async with Client(self.server.mcp, raise_exceptions=True) as client:
                                tools = await client.list_tools()
                                weather_result = await client.call_tool(
                                    "get_current_weather", {"location": "Boston"}
                                )
                                quote_result = await client.call_tool(
                                    "get_stock_quote", {"symbol": "IBM"}
                                )
                                search_result = await client.call_tool(
                                    "search_web", {"query": "silver"}
                                )
                                return (
                                    [tool.name for tool in tools.tools],
                                    weather_result,
                                    quote_result,
                                    search_result,
                                )

                        names, weather_result, quote_result, search_result = asyncio.run(
                            exercise()
                        )

        self.assertCountEqual(
            names,
            [
                "get_current_weather",
                "get_stock_quote",
                "get_kite_trade_history",
                "get_mf_holdings",
                "get_mf_current_valuation",
                "search_mf_schemes",
                "get_mf_latest_nav",
                "get_mf_historical_nav",
                "get_mf_latest_contribution",
                "get_mf_transactions",
                "search_web",
            ],
        )
        self.assertFalse(weather_result.is_error)
        self.assertIn("Open-Meteo", weather_result.content[0].text)
        self.assertFalse(quote_result.is_error)
        self.assertIn("may be delayed", quote_result.content[0].text)
        self.assertFalse(search_result.is_error)
        self.assertIn("https://example.com/silver", search_result.content[0].text)


class RoutingTests(unittest.TestCase):
    def test_gemini_stream_request_omits_unsupported_option_and_keeps_context(self) -> None:
        first_time = datetime.fromisoformat("2026-12-31T17:15:00+05:30")
        follow_up_time = datetime.fromisoformat("2026-12-31T17:16:00+05:30")
        with patch("main.datetime") as clock:
            clock.now.side_effect = [first_time, follow_up_time]
            first_request = main.gemini_request_options("hi", [], None)
            follow_up = main.gemini_request_options(
                [{"type": "function_result"}], [], "interaction-123"
            )

        self.assertEqual(first_request["model"], "gemini-3.5-flash-lite")
        self.assertTrue(first_request["stream"])
        self.assertNotIn("extra_body", first_request)
        self.assertNotIn("stream_function_call_arguments", first_request)
        self.assertNotIn("previous_interaction_id", first_request)
        self.assertEqual(follow_up["previous_interaction_id"], "interaction-123")
        self.assertIn(
            "Current date/time in Bengaluru, India (IST): "
            "2026-12-31T17:15:00+05:30",
            first_request["system_instruction"],
        )
        self.assertIn(
            "Current date/time in Bengaluru, India (IST): "
            "2026-12-31T17:16:00+05:30",
            follow_up["system_instruction"],
        )
        normalized_instruction = " ".join(
            first_request["system_instruction"].split()
        )
        self.assertIn(
            "Do not call weather or web-search tools just to determine",
            normalized_instruction,
        )
        for safeguard in (
            "Never use margins.",
            "ask the user to confirm the exact scheme before fetching any NAV",
            "never fetch unbounded history",
            'mode="all_trades"',
            "only for today's fills",
            "Reveal folio numbers only when specifically asked.",
        ):
            self.assertIn(safeguard, normalized_instruction)

    def test_nested_api_error_message_is_reported_instead_of_taskgroup_summary(self) -> None:
        api_error = RuntimeError("Invalid JSON payload received. Unknown name.")
        api_error.status_code = 400
        error = ExceptionGroup("unhandled errors in a TaskGroup", [api_error])
        rendered = main.describe_exception(error)
        self.assertIn("HTTP 400", rendered)
        self.assertIn("Invalid JSON payload", rendered)
        self.assertNotIn("unhandled errors in a TaskGroup", rendered)

    def test_kite_portfolio_tool_exposes_profile_holdings_and_positions_only(self) -> None:
        class FakeClient:
            def __init__(self, tools: list[object]) -> None:
                self.tools = tools
                self.calls: list[tuple[str, dict]] = []

            async def list_tools(self) -> object:
                return SimpleNamespace(tools=self.tools)

            async def call_tool(self, name: str, arguments: dict) -> object:
                self.calls.append((name, arguments))
                return SimpleNamespace(
                    structured_content={"mode": arguments["mode"]},
                    content=[],
                    is_error=False,
                )

        local_client = FakeClient(
            [SimpleNamespace(name="get_stock_quote", description="U.S. quote",
                             input_schema={"type": "object", "properties": {
                                 "symbol": {"type": "string"}}, "required": ["symbol"]})]
        )
        kite_client = FakeClient(
            [
                SimpleNamespace(name="market", description="Read market quotes",
                                input_schema={"type": "object", "properties": {
                                    "mode": {"type": "string"},
                                    "instruments": {"type": "array", "items": {"type": "string"}},
                                }, "required": ["mode", "instruments"]}),
                SimpleNamespace(name="profile", description="Read Kite profile information",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="holdings", description="Read Kite holdings",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="place_order", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="create_gtt", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="get_portfolio", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="positions", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="portfolio", description="Profile, margins, holdings, positions",
                                input_schema={
                                    "type": "object",
                                    "properties": {
                                        "mode": {"type": "string", "enum": [
                                            "profile", "margins", "holdings", "positions"
                                        ]},
                                        "type": {"type": "string", "enum": [
                                            "full", "summary", "compact"
                                        ]},
                                        "from": {"type": "integer"},
                                        "limit": {"type": "integer"},
                                    },
                                    "required": ["mode"],
                                }),
            ]
        )
        declarations, bindings = asyncio.run(
            mcp_tools.discover_tools(local_client, kite_client)
        )
        self.assertEqual({tool["name"] for tool in declarations},
                         {"get_stock_quote", "market", "portfolio"})
        self.assertEqual(bindings["market"].client, kite_client)
        portfolio = bindings["portfolio"]
        self.assertEqual(
            portfolio.input_schema["properties"]["mode"]["enum"],
            ["profile", "holdings", "positions"],
        )
        self.assertEqual(
            portfolio.input_schema["properties"]["type"]["enum"],
            ["full"],
        )

        async def route_modes() -> tuple[list[dict], list[dict]]:
            allowed = [
                await mcp_tools.route_tool_call(
                    "portfolio",
                    {
                        "mode": mode,
                        **({"type": "full"} if mode == "holdings" else {}),
                    },
                    f"call-{mode}",
                    {"portfolio": portfolio},
                )
                for mode in ("profile", "holdings", "positions")
            ]
            rejected = []
            for arguments in (
                {"mode": "margins"},
                {"mode": "holdings"},
                {"mode": "holdings", "type": "summary"},
            ):
                rejected.append(
                    await mcp_tools.route_tool_call(
                        "portfolio",
                        arguments,
                        f"call-{len(rejected)}",
                        {"portfolio": portfolio},
                    )
                )
            return allowed, rejected

        allowed, rejected = asyncio.run(route_modes())
        self.assertTrue(all(not result["is_error"] for result in allowed))
        self.assertEqual(
            [call[1]["mode"] for call in kite_client.calls],
            ["profile", "holdings", "positions"],
        )
        self.assertTrue(all(result["is_error"] for result in rejected))
        self.assertTrue(
            "allowed values" in rejected[0]["result"]["error"]
        )
        self.assertIn("must be 'full'", rejected[1]["result"]["error"])
        self.assertIn(
            "allowed values",
            rejected[2]["result"]["error"],
        )

    def test_kite_portfolio_hides_holdings_if_full_type_is_unsupported(self) -> None:
        declaration = {
            "type": "function",
            "name": "portfolio",
            "description": "Kite portfolio",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["profile", "holdings", "positions"],
                    },
                    "type": {"type": "string", "enum": ["summary", "compact"]},
                },
            },
        }

        restricted = mcp_tools._restrict_kite_portfolio_declaration(declaration)

        self.assertIsNotNone(restricted)
        assert restricted is not None
        self.assertEqual(
            restricted["parameters"]["properties"]["mode"]["enum"],
            ["profile", "positions"],
        )

    def test_kite_orders_tool_exposes_only_today_all_trades_mode(self) -> None:
        class FakeClient:
            def __init__(self, tools: list[object]) -> None:
                self.tools = tools
                self.calls: list[tuple[str, dict]] = []

            async def list_tools(self) -> object:
                return SimpleNamespace(tools=self.tools)

            async def call_tool(self, name: str, arguments: dict) -> object:
                self.calls.append((name, arguments))
                return SimpleNamespace(
                    structured_content={"mode": arguments["mode"]},
                    content=[],
                    is_error=False,
                )

        local_client = FakeClient([])
        kite_client = FakeClient(
            [
                SimpleNamespace(
                    name="market",
                    description="Market data",
                    input_schema={
                        "type": "object",
                        "properties": {"mode": {"type": "string"}},
                        "required": ["mode"],
                    },
                ),
                SimpleNamespace(
                    name="orders",
                    description="List, read, and change orders",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "_app_request_id": {"type": "string"},
                            "mode": {
                                "type": "string",
                                "enum": [
                                    "list", "history", "trades", "all_trades",
                                    "place", "modify", "cancel",
                                ],
                            },
                            "from": {"type": "integer"},
                            "limit": {"type": "integer"},
                            "exchange": {"type": "string"},
                            "transaction_type": {"type": "string"},
                            "quantity": {"type": "integer"},
                        },
                        "required": ["mode"],
                    },
                ),
            ]
        )
        _, bindings = asyncio.run(
            mcp_tools.discover_tools(local_client, kite_client)
        )
        orders = bindings["orders"]
        self.assertEqual(
            orders.input_schema["properties"]["mode"]["enum"],
            ["all_trades"],
        )
        self.assertEqual(
            set(orders.input_schema["properties"]),
            {"_app_request_id", "mode", "from", "limit"},
        )
        self.assertFalse(orders.input_schema["additionalProperties"])

        async def route_orders() -> tuple[dict, dict, dict]:
            allowed = await mcp_tools.route_tool_call(
                "orders",
                {"mode": "all_trades", "from": 0, "limit": 500},
                "call-all-trades",
                {"orders": orders},
            )
            blocked_mode = await mcp_tools.route_tool_call(
                "orders",
                {"mode": "place"},
                "call-place",
                {"orders": orders},
            )
            blocked_argument = await mcp_tools.route_tool_call(
                "orders",
                {"mode": "all_trades", "transaction_type": "BUY"},
                "call-extra-argument",
                {"orders": orders},
            )
            return allowed, blocked_mode, blocked_argument

        allowed, blocked_mode, blocked_argument = asyncio.run(route_orders())
        self.assertFalse(allowed["is_error"])
        self.assertTrue(blocked_mode["is_error"])
        self.assertTrue(blocked_argument["is_error"])
        self.assertEqual([call[1]["mode"] for call in kite_client.calls], ["all_trades"])

    def test_routing_validates_arguments_and_preserves_call_ids_and_errors(self) -> None:
        class FakeClient:
            async def call_tool(self, name: str, arguments: dict) -> object:
                self.last_call = (name, arguments)
                return SimpleNamespace(
                    structured_content={"price": "123.45", "timestamp": "2026-12-30"},
                    content=[],
                    is_error=False,
                )

        client = FakeClient()
        binding = mcp_tools.MCPToolBinding(
            client=client,
            mcp_name="market",
            description="Market quotes",
            input_schema={
                "type": "object",
                "properties": {"mode": {"type": "string"}, "instruments": {
                    "type": "array", "items": {"type": "string"}}},
                "required": ["mode", "instruments"],
            },
        )
        bindings = {"market": binding}

        async def route() -> tuple[dict, dict]:
            success = await mcp_tools.route_tool_call(
                "market", {"mode": "quote", "instruments": ["NSE:INFY"]}, "call-123", bindings
            )
            invalid = await mcp_tools.route_tool_call(
                "market", {"mode": "quote"}, "call-456", bindings
            )
            return success, invalid

        success, invalid = asyncio.run(route())
        self.assertEqual(success["call_id"], "call-123")
        self.assertEqual(success["result"]["price"], "123.45")
        self.assertFalse(success["is_error"])
        self.assertEqual(invalid["call_id"], "call-456")
        self.assertTrue(invalid["is_error"])
        self.assertIn("Missing required argument", invalid["result"]["error"])

    def test_routing_parses_json_text_and_preserves_mcp_error_status(self) -> None:
        class FakeClient:
            async def call_tool(self, _name: str, _arguments: dict) -> object:
                return SimpleNamespace(
                    structured_content=None,
                    content=[TextContent(type="text", text='{"price":"123.45"}')],
                    is_error=True,
                )

        binding = mcp_tools.MCPToolBinding(
            client=FakeClient(),
            mcp_name="market",
            description="Market quotes",
            input_schema={"type": "object", "properties": {}, "required": []},
        )
        result = asyncio.run(
            mcp_tools.route_tool_call("market", {}, "call-text", {"market": binding})
        )
        self.assertEqual(result["result"], {"price": "123.45"})
        self.assertEqual(result["call_id"], "call-text")
        self.assertTrue(result["is_error"])

    def test_stream_argument_delta_and_completed_event_fallback(self) -> None:
        delta_events = [
            genai_interactions.StepStart.model_validate({
                "event_type": "step.start",
                "index": 0,
                "step": {"type": "function_call", "id": "call-1",
                         "name": "get_stock_quote", "arguments": {}},
            }),
            genai_interactions.StepDelta.model_validate({
                "event_type": "step.delta", "index": 0,
                "delta": {"type": "arguments_delta", "arguments": '{"symbol":"'},
            }),
            genai_interactions.StepDelta.model_validate({
                "event_type": "step.delta", "index": 0,
                "delta": {"type": "arguments_delta", "arguments": 'IBM"}'},
            }),
            genai_interactions.InteractionCompletedEvent.model_validate({
                "event_type": "interaction.completed",
                "interaction": {"id": "interaction-1", "status": "completed", "steps": []},
            }),
        ]
        with redirect_stdout(io.StringIO()):
            interaction_id, _, calls = gemini_stream.collect_stream_response(delta_events)
        self.assertEqual(interaction_id, "interaction-1")
        self.assertEqual(calls[0]["arguments"], {"symbol": "IBM"})

        completed_events = [genai_interactions.InteractionCompletedEvent.model_validate({
            "event_type": "interaction.completed",
            "interaction": {
                "id": "interaction-2",
                "status": "completed",
                "steps": [{
                    "type": "function_call", "id": "call-2",
                    "name": "market", "arguments": {"mode": "quote", "instruments": ["NSE:INFY"]},
                }],
            },
        })]
        with redirect_stdout(io.StringIO()):
            interaction_id, _, calls = gemini_stream.collect_stream_response(
                completed_events
            )
        self.assertEqual(interaction_id, "interaction-2")
        self.assertEqual(calls[0]["call_id"], "call-2")
        self.assertEqual(calls[0]["arguments"]["instruments"], ["NSE:INFY"])

    def test_streamed_gemini_text_has_a_clear_speaker_label(self) -> None:
        text_events = [
            genai_interactions.StepDelta.model_validate({
                "event_type": "step.delta",
                "index": 0,
                "delta": {"type": "text", "text": "Hello"},
            }),
            genai_interactions.InteractionCompletedEvent.model_validate({
                "event_type": "interaction.completed",
                "interaction": {"id": "interaction-text", "status": "completed", "steps": []},
            }),
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            gemini_stream.collect_stream_response(text_events)
        self.assertIn("Gemini>", output.getvalue())
        self.assertIn("Hello", output.getvalue())

    def test_streamed_gemini_markdown_is_rendered_for_readability(self) -> None:
        text_events = [
            genai_interactions.StepDelta.model_validate({
                "event_type": "step.delta",
                "index": 0,
                "delta": {"type": "text", "text": "## Summary\n\n- **Clear**"},
            }),
            genai_interactions.InteractionCompletedEvent.model_validate({
                "event_type": "interaction.completed",
                "interaction": {"id": "interaction-markdown", "status": "completed", "steps": []},
            }),
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            gemini_stream.collect_stream_response(text_events)

        rendered = output.getvalue()
        self.assertIn("Summary", rendered)
        self.assertIn("Clear", rendered)
        self.assertIn("COMPLETE", rendered)
        self.assertNotIn("## Summary", rendered)
        self.assertNotIn("**Clear**", rendered)


if __name__ == "__main__":
    unittest.main()
