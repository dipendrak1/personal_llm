"""Read Gemini Interactions streaming events and assemble function calls."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any, Literal

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.status import Status
from rich.text import Text
from rich.theme import Theme


RESPONSE_THEME = Theme({
    "markdown.h1": "bold bright_cyan",
    "markdown.h2": "bold bright_blue",
    "markdown.h3": "bold cyan",
    "markdown.h4": "bold cyan",
    "markdown.code": "bold bright_yellow",
    "markdown.code_block": "bright_white",
    "markdown.block_quote": "italic bright_magenta",
    "markdown.link": "bright_blue underline",
    "markdown.link_url": "bright_magenta underline",
    "markdown.item": "bright_cyan",
    "markdown.table.border": "bright_blue",
    "markdown.table.header": "bold bright_cyan",
})


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _call_identity(call: Any) -> tuple[str | None, str | None]:
    # Some SDK versions expose the function result link as `call_id`, others as `id`.
    call_id = _field(call, "call_id") or _field(call, "id")
    name = _field(call, "name")
    return (
        str(call_id) if call_id is not None else None,
        str(name) if name is not None else None,
    )


def _is_function_call(value: Any) -> bool:
    return _field(value, "type") == "function_call" and bool(_field(value, "name"))


def _parse_arguments(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _interaction_steps(interaction: Any) -> Iterable[Any]:
    steps = _field(interaction, "steps", []) or []
    if isinstance(steps, Iterable) and not isinstance(steps, (str, bytes, dict)):
        return steps
    return []


def _text_from_interaction(interaction: Any) -> str:
    output_text = _field(interaction, "output_text")
    if isinstance(output_text, str) and output_text:
        return output_text
    parts: list[str] = []
    for step in _interaction_steps(interaction):
        if _field(step, "type") != "model_output":
            continue
        for content in _field(step, "content", []) or []:
            text = _field(content, "text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def _response_panel(
    text: str, state: Literal["STREAMING", "COMPLETE", "INTERRUPTED"]
) -> Panel:
    state_styles = {
        "STREAMING": "bold bright_green",
        "COMPLETE": "bold bright_cyan",
        "INTERRUPTED": "bold bright_red",
    }
    title = Text.assemble(("* ", "bold bright_magenta"), ("Gemini>", "bold white"))
    subtitle = Text(f"[{state}]", style=state_styles[state])
    return Panel(
        Markdown(text, code_theme="monokai"),
        title=title,
        subtitle=subtitle,
        subtitle_align="right",
        border_style="bright_cyan",
        padding=(1, 2),
    )


def collect_stream_response(
    events: Iterable[Any],
) -> tuple[str | None, str, list[dict[str, Any]]]:
    """Print streamed text and return its interaction ID and completed tool calls."""
    calls: dict[str, dict[str, Any]] = {}
    aliases: dict[str, str] = {}
    index_aliases: dict[int, str] = {}
    active_key: str | None = None
    interaction: Any = None
    interaction_id: str | None = None
    streamed_text: list[str] = []
    console = Console(theme=RESPONSE_THEME, highlight=False)
    status: Status | None = console.status(
        "[bold bright_cyan]Waiting for Gemini[/bold bright_cyan]",
        spinner="dots",
    )
    status.start()
    live: Live | None = None
    stream_completed = False

    def remember_call(call: Any, index: Any = None) -> str | None:
        nonlocal active_key
        if not _is_function_call(call):
            return None
        call_id, name = _call_identity(call)
        key = call_id or f"stream-call-{len(calls) + 1}"
        record = calls.setdefault(
            key, {"call_id": call_id, "name": name, "delta": ""}
        )
        record["call_id"] = call_id or record["call_id"]
        record["name"] = name or record["name"]
        active_key = key
        if call_id:
            aliases[call_id] = key
        step_id = _field(call, "id")
        if step_id is not None:
            aliases[str(step_id)] = key
        if isinstance(index, int):
            index_aliases[index] = key
        return key

    try:
        for event in events:
            event_type = str(_field(event, "event_type", _field(event, "type", "")))
            step = _field(event, "step") or _field(event, "item")
            if _is_function_call(step):
                remember_call(step, _field(event, "index"))

            delta = _field(event, "delta")
            delta_type = _field(delta, "type")
            text_delta = None
            if delta_type in {"text", "text_delta"}:
                text_delta = _field(delta, "text") or _field(delta, "text_delta")
            if text_delta is None:
                text_delta = _field(event, "text_delta")
            if isinstance(text_delta, str) and text_delta:
                streamed_text.append(text_delta)
                if live is None:
                    status.stop()
                    status = None
                    live = Live(
                        _response_panel("".join(streamed_text), "STREAMING"),
                        console=console,
                        refresh_per_second=10,
                        vertical_overflow="visible",
                    )
                    live.start()
                else:
                    live.update(
                        _response_panel("".join(streamed_text), "STREAMING")
                    )

            # Argument fragments may identify a call by ID or only by stream index.
            arguments_delta = _field(delta, "arguments_delta")
            if not isinstance(arguments_delta, str) and delta_type == "arguments_delta":
                arguments_delta = _field(delta, "arguments")
            if not isinstance(arguments_delta, str):
                arguments_delta = _field(event, "arguments_delta")
            if isinstance(arguments_delta, str):
                identity = (
                    _field(delta, "call_id")
                    or _field(event, "call_id")
                    or _field(event, "step_id")
                    or _field(step, "id")
                )
                key = aliases.get(str(identity)) if identity is not None else None
                if key is None:
                    index = _field(event, "index")
                    key = index_aliases.get(index) if isinstance(index, int) else None
                if key is None:
                    key = active_key
                if key is None:
                    key = f"stream-call-{len(calls) + 1}"
                    calls[key] = {"call_id": None, "name": None, "delta": ""}
                    active_key = key
                calls[key]["delta"] += arguments_delta
                delta_name = _field(delta, "name") or _field(event, "name")
                if delta_name:
                    calls[key]["name"] = str(delta_name)

            completed_interaction = _field(event, "interaction")
            if completed_interaction is not None:
                interaction = completed_interaction
            if "completed" in event_type and interaction is None:
                interaction = event
            if interaction is not None:
                found_id = _field(interaction, "id")
                if found_id is not None:
                    interaction_id = str(found_id)
        stream_completed = True
    finally:
        if live is not None:
            state = "COMPLETE" if stream_completed else "INTERRUPTED"
            live.update(_response_panel("".join(streamed_text), state))
            live.stop()
        if status is not None:
            status.stop()

    # Completed events are authoritative and also cover models that send no deltas.
    if interaction is not None:
        for step in _interaction_steps(interaction):
            if not _is_function_call(step):
                continue
            call_id, name = _call_identity(step)
            key = aliases.get(call_id or "") if call_id else None
            if key is None:
                key = remember_call(step)
            if key is None:
                continue
            record = calls[key]
            record["call_id"] = call_id or record["call_id"]
            record["name"] = name or record["name"]
            complete = _parse_arguments(_field(step, "arguments"))
            partial = _parse_arguments(record["delta"])
            record["arguments"] = complete or partial or {}

    normalized_calls = []
    for key, record in calls.items():
        if "arguments" not in record:
            record["arguments"] = _parse_arguments(record["delta"]) or {}
        if record["name"]:
            normalized_calls.append(
                {
                    "name": record["name"],
                    "call_id": record["call_id"] or key,
                    "arguments": record["arguments"],
                }
            )

    text = "".join(streamed_text)
    if not text and interaction is not None:
        text = _text_from_interaction(interaction)
        if text:
            console.print(_response_panel(text, "COMPLETE"))
    elif live is None and text:
        console.print(_response_panel(text, "COMPLETE"))
    return interaction_id, text, normalized_calls
