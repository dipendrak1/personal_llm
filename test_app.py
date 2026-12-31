"""Focused tests for local MCP tools and Gemini/MCP routing."""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from google.genai import interactions as genai_interactions
from mcp import Client
from mcp.types import TextContent

import main
import gemini_stream
import mcp_tools
import stocks
import weather


class MockResponse:
    def __init__(self, value: dict) -> None:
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
        with patch("weather.urlopen", side_effect=[MockResponse(geocoding), MockResponse(forecast)]) as open_url:
            result = weather.get_current_weather("Banglore")

        first_query = parse_qs(urlparse(open_url.call_args_list[0].args[0]).query)
        self.assertEqual(first_query["name"], ["Bengaluru"])
        self.assertIn("22.4 °C", result)
        self.assertIn("Open-Meteo", result)
        self.assertIn("2026-12-31T12:00", result)

    def test_weather_reports_empty_and_unknown_locations(self) -> None:
        with self.assertRaisesRegex(weather.WeatherLookupError, "cannot be empty"):
            weather.get_current_weather("   ")
        with patch("weather.urlopen", return_value=MockResponse({"results": []})):
            with self.assertRaisesRegex(weather.WeatherLookupError, "could not find"):
                weather.get_current_weather("Nowhere")
        with patch("weather.urlopen", side_effect=TimeoutError):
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
            with patch("stocks.urlopen", return_value=MockResponse(payload)) as open_url:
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
            with patch("stocks.urlopen", return_value=MockResponse({"Note": "API call frequency exceeded"})):
                with self.assertRaisesRegex(stocks.StockQuoteError, "rate limit"):
                    stocks.get_stock_quote("IBM")
            with patch("stocks.urlopen", side_effect=TimeoutError):
                with self.assertRaisesRegex(stocks.StockQuoteError, "timed out"):
                    stocks.get_stock_quote("IBM")


class MCPIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Importing the server normally loads the user's local .env. Tests must not read it.
        with patch("dotenv.load_dotenv", return_value=False):
            cls.server = importlib.import_module("mcp_server")

    def test_local_server_discovery_and_mocked_tool_calls(self) -> None:
        geocoding = {"results": [{"name": "Boston", "country": "United States",
                                  "latitude": 42.36, "longitude": -71.06}]}
        forecast = {"current": {"time": "2026-12-31T10:00", "temperature_2m": 3,
                                "apparent_temperature": 1, "relative_humidity_2m": 50,
                                "precipitation": 0, "weather_code": 0,
                                "wind_speed_10m": 4, "wind_direction_10m": 90}}
        quote = {"Global Quote": {"01. symbol": "IBM", "05. price": "300.00",
                                  "07. latest trading day": "2026-12-30"}}
        with patch("weather.urlopen", side_effect=[MockResponse(geocoding), MockResponse(forecast)]):
            with patch.dict("os.environ", {"ALPHA_VANTAGE_API_KEY": "test-key"}):
                with patch("stocks.urlopen", return_value=MockResponse(quote)):
                    async def exercise() -> tuple[list[str], object, object]:
                        async with Client(self.server.mcp, raise_exceptions=True) as client:
                            tools = await client.list_tools()
                            weather_result = await client.call_tool(
                                "get_current_weather", {"location": "Boston"}
                            )
                            quote_result = await client.call_tool(
                                "get_stock_quote", {"symbol": "IBM"}
                            )
                            return [tool.name for tool in tools.tools], weather_result, quote_result

                    names, weather_result, quote_result = asyncio.run(exercise())

        self.assertCountEqual(names, ["get_current_weather", "get_stock_quote"])
        self.assertFalse(weather_result.is_error)
        self.assertIn("Open-Meteo", weather_result.content[0].text)
        self.assertFalse(quote_result.is_error)
        self.assertIn("may be delayed", quote_result.content[0].text)


class RoutingTests(unittest.TestCase):
    def test_gemini_stream_request_omits_unsupported_option_and_keeps_context(self) -> None:
        first_request = main.gemini_request_options("hi", [], None)
        self.assertTrue(first_request["stream"])
        self.assertNotIn("extra_body", first_request)
        self.assertNotIn("stream_function_call_arguments", first_request)
        self.assertNotIn("previous_interaction_id", first_request)

        follow_up = main.gemini_request_options(
            [{"type": "function_result"}], [], "interaction-123"
        )
        self.assertEqual(follow_up["previous_interaction_id"], "interaction-123")

    def test_nested_api_error_message_is_reported_instead_of_taskgroup_summary(self) -> None:
        api_error = RuntimeError("Invalid JSON payload received. Unknown name.")
        api_error.status_code = 400
        error = ExceptionGroup("unhandled errors in a TaskGroup", [api_error])
        rendered = main.describe_exception(error)
        self.assertIn("HTTP 400", rendered)
        self.assertIn("Invalid JSON payload", rendered)
        self.assertNotIn("unhandled errors in a TaskGroup", rendered)

    def test_only_market_tool_is_declared_and_schema_is_converted(self) -> None:
        class FakeClient:
            def __init__(self, tools: list[object]) -> None:
                self.tools = tools

            async def list_tools(self) -> object:
                return SimpleNamespace(tools=self.tools)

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
                SimpleNamespace(name="place_order", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="create_gtt", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
                SimpleNamespace(name="get_portfolio", description="Not allowed",
                                input_schema={"type": "object", "properties": {}}),
            ]
        )
        declarations, bindings = asyncio.run(
            mcp_tools.discover_tools(local_client, kite_client)
        )
        self.assertEqual({tool["name"] for tool in declarations},
                         {"get_stock_quote", "market"})
        self.assertEqual(bindings["market"].client, kite_client)
        self.assertEqual(declarations[1]["parameters"]["required"], ["mode", "instruments"])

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


if __name__ == "__main__":
    unittest.main()
