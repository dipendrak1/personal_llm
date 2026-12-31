"""MCP tool discovery, validation, and routing to Gemini."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from mcp.types import TextContent


LOGGER = logging.getLogger("personal_market_chat.mcp")
KITE_ALLOWED_TOOL_NAMES = {"market", "portfolio", "orders"}
KITE_PORTFOLIO_ALLOWED_MODES = {"profile", "holdings", "positions"}
KITE_ORDER_ALLOWED_MODES = {"all_trades"}


@dataclass(frozen=True)
class MCPToolBinding:
    """Keep the MCP client and schema paired with its Gemini-visible tool."""

    client: Any
    mcp_name: str
    description: str
    input_schema: dict[str, Any]


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _as_schema_dict(schema: Any) -> dict[str, Any]:
    if isinstance(schema, Mapping):
        return dict(schema)
    if hasattr(schema, "model_dump"):
        result = schema.model_dump(mode="json", exclude_none=True)
        if isinstance(result, dict):
            return result
    raise TypeError("MCP tool input schema must be a JSON Schema object.")


def tool_to_gemini_declaration(tool: Any) -> dict[str, Any]:
    """Convert one MCP tool description into a Gemini function declaration."""
    name = _field(tool, "name")
    if not isinstance(name, str) or not name:
        raise ValueError("Discovered an MCP tool without a valid name.")
    description = _field(tool, "description") or ""
    schema = _as_schema_dict(_field(tool, "input_schema"))
    if schema.get("type") != "object":
        raise ValueError(f"MCP tool {name!r} must use an object input schema.")
    return {
        "type": "function",
        "name": name,
        "description": str(description),
        "parameters": schema,
    }


def _restrict_kite_portfolio_declaration(
    declaration: dict[str, Any],
) -> dict[str, Any] | None:
    """Expose profile, full holdings, and positions modes, never margins."""
    parameters = declaration["parameters"]
    properties = parameters.get("properties")
    mode_schema = properties.get("mode") if isinstance(properties, Mapping) else None
    if not isinstance(mode_schema, Mapping) or not isinstance(mode_schema.get("enum"), list):
        raise ValueError("Kite portfolio tool must declare an enumerated mode.")

    allowed_modes = [
        mode for mode in mode_schema["enum"]
        if mode in KITE_PORTFOLIO_ALLOWED_MODES
    ]

    restricted_parameters = dict(parameters)
    restricted_properties = dict(properties)
    restricted_mode_schema = dict(mode_schema)
    restricted_mode_schema["enum"] = allowed_modes
    restricted_mode_schema["description"] = (
        "Use profile for account details, holdings for demat holdings, or "
        "positions for open intraday/overnight exposure."
    )
    restricted_properties["mode"] = restricted_mode_schema

    holdings_type = restricted_properties.get("type")
    if "holdings" in allowed_modes:
        if (
            not isinstance(holdings_type, Mapping)
            or not isinstance(holdings_type.get("enum"), list)
            or "full" not in holdings_type["enum"]
        ):
            allowed_modes.remove("holdings")
        else:
            restricted_holdings_type = dict(holdings_type)
            restricted_holdings_type["enum"] = ["full"]
            restricted_properties["type"] = restricted_holdings_type

    if not allowed_modes:
        return None

    restricted_parameters["properties"] = restricted_properties
    restricted_parameters["additionalProperties"] = False
    restricted_declaration = dict(declaration)
    restricted_declaration["description"] = (
        "Read Kite profile details, demat holdings, or open positions. For "
        "mode=holdings, request type=full. Holdings and positions may be paged "
        "using from and limit until pagination.has_more is false. Position rows "
        "include day and net views; do not sum them together."
    )
    restricted_declaration["parameters"] = restricted_parameters
    return restricted_declaration


def _restrict_kite_orders_declaration(
    declaration: dict[str, Any],
) -> dict[str, Any] | None:
    """Expose today's trade fills while excluding every order-changing mode."""
    parameters = declaration["parameters"]
    properties = parameters.get("properties")
    mode_schema = properties.get("mode") if isinstance(properties, Mapping) else None
    if not isinstance(mode_schema, Mapping) or not isinstance(mode_schema.get("enum"), list):
        raise ValueError("Kite orders tool must declare an enumerated mode.")

    allowed_modes = [
        mode for mode in mode_schema["enum"]
        if mode in KITE_ORDER_ALLOWED_MODES
    ]
    if not allowed_modes:
        return None

    allowed_properties = {"_app_request_id", "mode", "from", "limit"}
    restricted_properties = {
        name: value for name, value in properties.items()
        if name in allowed_properties
    }
    restricted_mode_schema = dict(mode_schema)
    restricted_mode_schema["enum"] = allowed_modes
    restricted_mode_schema["description"] = (
        "Use all_trades to read all fills from today's orders."
    )
    restricted_properties["mode"] = restricted_mode_schema

    restricted_parameters = dict(parameters)
    restricted_parameters["properties"] = restricted_properties
    restricted_parameters["additionalProperties"] = False
    restricted_declaration = dict(declaration)
    restricted_declaration["description"] = (
        "Read-only fills across today's orders. Use mode=all_trades and paginate "
        "with from and limit. This does not provide historical trades."
    )
    restricted_declaration["parameters"] = restricted_parameters
    return restricted_declaration


async def discover_tools(
    local_client: Any, kite_client: Any
) -> tuple[list[dict[str, Any]], dict[str, MCPToolBinding]]:
    """Discover local tools and narrowly restrict Kite's market/portfolio tools."""
    local_result = await local_client.list_tools()
    kite_result = await kite_client.list_tools()

    # Apply the Kite allowlist before building any Gemini declarations.
    kite_tools = [tool for tool in kite_result.tools if tool.name in KITE_ALLOWED_TOOL_NAMES]
    if not any(tool.name == "market" for tool in kite_tools):
        raise RuntimeError("Kite MCP did not advertise its required market tool.")

    declarations: list[dict[str, Any]] = []
    bindings: dict[str, MCPToolBinding] = {}
    for client, tools in (
        (local_client, local_result.tools),
        (kite_client, kite_tools),
    ):
        for tool in tools:
            declaration = tool_to_gemini_declaration(tool)
            if client is kite_client and declaration["name"] == "portfolio":
                declaration = _restrict_kite_portfolio_declaration(declaration)
                if declaration is None:
                    continue
            elif client is kite_client and declaration["name"] == "orders":
                declaration = _restrict_kite_orders_declaration(declaration)
                if declaration is None:
                    continue
            name = declaration["name"]
            if name in bindings:
                raise ValueError(f"Two MCP servers advertised the tool name {name!r}.")
            bindings[name] = MCPToolBinding(
                client=client,
                mcp_name=name,
                description=declaration["description"],
                input_schema=declaration["parameters"],
            )
            declarations.append(declaration)
    return declarations, bindings


def _matches_schema_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _validate_value(value: Any, schema: Mapping[str, Any], path: str) -> None:
    expected = schema.get("type")
    if isinstance(expected, str) and not _matches_schema_type(value, expected):
        raise ValueError(f"{path} must be of type {expected}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path} must be one of the allowed values.")

    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for required in schema.get("required", []):
            if required not in value:
                raise ValueError(f"Missing required argument: {path}.{required}.")
        if schema.get("additionalProperties") is False:
            unexpected = value.keys() - properties.keys()
            if unexpected:
                raise ValueError(f"Unexpected argument: {path}.{sorted(unexpected)[0]}.")
        for key, child in value.items():
            child_schema = properties.get(key)
            if isinstance(child_schema, Mapping):
                _validate_value(child, child_schema, f"{path}.{key}")

    if isinstance(value, list) and isinstance(schema.get("items"), Mapping):
        for index, item in enumerate(value):
            _validate_value(item, schema["items"], f"{path}[{index}]")


def validate_tool_arguments(
    arguments: Any, schema: Mapping[str, Any]
) -> dict[str, Any]:
    """Reject malformed Gemini arguments before sending them to an MCP server."""
    if not isinstance(arguments, dict):
        raise ValueError("Function-call arguments must be a JSON object.")
    _validate_value(arguments, schema, "arguments")
    return arguments


def _mcp_result_payload(result: Any) -> Any:
    """Prefer structured MCP output, and decode JSON when only text is returned."""
    structured = _field(result, "structured_content")
    if structured is not None:
        return structured

    text_blocks = []
    for block in _field(result, "content", []) or []:
        if isinstance(block, TextContent):
            text_blocks.append(block.text)
        elif _field(block, "type") == "text":
            text = _field(block, "text")
            if isinstance(text, str):
                text_blocks.append(text)

    text = "\n".join(text_blocks)
    if not text:
        return ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


async def route_tool_call(
    tool_name: str,
    arguments: Any,
    call_id: str,
    bindings: Mapping[str, MCPToolBinding],
) -> dict[str, Any]:
    """Validate, call the correct MCP server, and format Gemini's result step."""
    binding = bindings.get(tool_name)
    if binding is None:
        result: Any = {"error": f"Tool {tool_name!r} is not available."}
        is_error = True
    else:
        try:
            valid_arguments = validate_tool_arguments(
                arguments, binding.input_schema
            )
            if (
                tool_name == "portfolio"
                and valid_arguments.get("mode") == "holdings"
                and valid_arguments.get("type") != "full"
            ):
                raise ValueError(
                    "arguments.type must be 'full' when arguments.mode is 'holdings'."
                )
        except ValueError as exc:
            result = {"error": str(exc)}
            is_error = True
        else:
            try:
                mcp_result = await binding.client.call_tool(
                    binding.mcp_name, valid_arguments
                )
                result = _mcp_result_payload(mcp_result)
                is_error = bool(_field(mcp_result, "is_error", False))
            except Exception as exc:
                LOGGER.error(
                    "MCP tool %s failed (%s).", tool_name, type(exc).__name__
                )
                result = {"error": f"MCP tool call failed ({type(exc).__name__})."}
                is_error = True

    return {
        "type": "function_result",
        "name": tool_name,
        "call_id": call_id,
        "result": result,
        "is_error": is_error,
    }
