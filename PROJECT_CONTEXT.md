# Personal Market Chat — Project Context

Last updated: 2026-12-31

This file is the durable handoff for future work in this workspace. A new chat
does not inherit this chat's full history, so read this file before changing
the application. Workspace-specific coding guidance is in
[`.github/copilot-instructions.md`](./.github/copilot-instructions.md).

## What the app does

This is a Python 3.11+ terminal chat application. It streams replies from
Google Gemini using the Interactions API and lets Gemini call MCP tools for:

- Current weather from Open-Meteo (no API key).
- Read-only U.S. stock quotes from Alpha Vantage `GLOBAL_QUOTE`.
- Indian market quotes through Zerodha's hosted Kite MCP server.

The configured Gemini model is `gemini-3.5-flash-lite`, set by `MODEL` in
`main.py`. It can be changed to another Gemini model that supports the
Interactions API and function calling and is enabled for the user's API key.
Changing to a non-Gemini provider requires adapting that provider's SDK,
stream events, tool-call/result format, and conversation-state handling; MCP
does not make the model layer provider-independent by itself.

## How one chat turn works

1. `main.py` starts the local stdio MCP server and connects to Kite with
   browser OAuth.
2. `mcp_tools.py` discovers local tools and Kite tools, then exposes only
   Kite's `market` tool to Gemini.
3. Gemini receives the user message, tool declarations, and (after the first
   turn) `previous_interaction_id`.
4. `gemini_stream.py` prints streamed text and assembles streamed function
   argument fragments. It also reads function calls from the completed event
   as a fallback.
5. `mcp_tools.py` validates each call against its MCP input schema, sends it
   to the owning MCP client, and packages the result with the original call ID
   and error status.
6. `main.py` sends the function result back to Gemini, then streams the final
   response.

Conversation state is retained with `previous_interaction_id` only while the
current process is running. It is not saved locally between application runs.
Tool declarations and the system instruction are passed with each model
request. The tool loop is limited by `MAX_TOOL_ROUNDS` in `main.py`.

The app intentionally does **not** send `stream_function_call_arguments`:
Gemini rejected that parameter as unknown. The stream parser still supports
argument-delta events if returned, and the completed-event fallback is the
normal path for models that return complete function-call arguments.

## Source layout

- `main.py` — application entry point, Gemini configuration, terminal UI,
  MCP client lifecycles, and orchestration of the chat/tool loop.
- `mcp_tools.py` — MCP tool discovery, Gemini function declaration conversion,
  Kite allowlist, argument validation, MCP routing, and result normalization.
- `gemini_stream.py` — extraction of streamed Gemini text, function argument
  deltas, call IDs, and completed-event fallback.
- `kite_auth.py` — per-user OAuth directory selection and secure OS keyring
  validation/key creation.
- `mcp_server.py` — local stdio `MCPServer` exposing exactly
  `get_current_weather` and `get_stock_quote`.
- `weather.py` — Open-Meteo geocoding/current conditions and weather-code
  descriptions. `Bangalore` and `Banglore` normalize to Bengaluru.
- `stocks.py` — Alpha Vantage U.S. ticker validation, quote lookup, and
  provider/rate-limit/network error handling.
- `test_app.py` — standard-library `unittest` cases; external APIs are mocked.
- `requirements.txt` — runtime dependency constraints.
- `.env.example` — variable names with empty values only.

## Adding or changing functionality

### Add a local read-only data tool

1. Put the provider request and provider-specific validation/errors in the
   matching module (or a new provider module).
2. Register a typed, documented function with `@mcp.tool()` in
   `mcp_server.py`; wrap expected provider errors as MCP `ToolError`s.
3. Add a mocked provider-response test and an in-memory MCP discovery/call test
   in `test_app.py`.
4. Update this context if module responsibilities, configuration, or safety
   behavior changes.

Local tools are discovered automatically. Do not put credentials in the
function schema or tool description.

### Change Kite tools

Kite's hosted server may advertise account and account-changing tools.
`mcp_tools.discover_tools` is the security boundary: it must expose only the
remote tool whose exact name is `market`. Do not pass through order, GTT,
portfolio, holdings, or other Kite tools to Gemini. For Indian quotes, guide
Gemini to use `market` with `mode="quote"` and exchange-qualified instruments
such as `NSE:INFY`. Use only the returned price and timestamp; do not infer or
invent market values.

### Change Gemini behavior

Keep the system instruction, streaming request, tool declarations, function
result call IDs/error status, and conversation chaining consistent. If
changing model providers, add and test a deliberate adapter rather than
assuming another SDK has Gemini's event shapes or `previous_interaction_id`.

## Configuration and running on Windows

Requirements are Python 3.11 or newer. The dependency ranges are declared in
`requirements.txt`:

- `google-genai>=3.12.0`
- `keyring>=25.6.0,<27.0.0`
- `mcp>=2.0.0,<3.0.0`
- `python-dotenv>=1.0.0,<2.0.0`
- `colorama>=0.4.6,<1.0.0`

Create a local `.env` yourself with `GEMINI_API_KEY` and
`ALPHA_VANTAGE_API_KEY`. The app loads it without replacing already-set
environment variables. `.env` is ignored by Git; `.env.example` is safe to
edit and must contain only empty placeholders.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\main.py
```

The terminal shows typed user input in cyan and Gemini output in green.
Connection/tool progress uses stderr; routine HTTP request logs are suppressed.
Type `/exit` to leave the chat.

## Security and data behavior

- Never read, print, search, or modify a local `.env` while working in this
  project. Never ask the user to paste keys, access tokens, or encryption keys.
- Kite OAuth uses MCP `BrowserAuth` and `FileOAuthStore`. OAuth data is stored
  under the per-user app-data directory, not the repository, and is encrypted
  with a random key in the OS credential store. Windows requires Windows
  Credential Manager. If a usable secure OS credential backend is unavailable,
  startup fails; there is no unencrypted fallback.
- `kite_auth.py` performs a disposable credential-store round-trip check and
  deletes the test entry. The actual encryption key remains in the OS
  credential store. Kite OAuth may require browser authorization again after
  expiry or revocation.
- Alpha Vantage quotes may be delayed. The app reports the latest trading day
  and does not call the quote real-time.
- Weather and stock provider failures, missing data, and timeouts are returned
  as tool errors rather than fabricated values.
- Market information is not personalized investment advice.
- Never copy `.env`, `.venv`, OAuth cache files, or credential-store contents
  from another machine.

## Validation

Automated tests must use mocked provider responses. Do not make live Gemini,
Alpha Vantage, Open-Meteo, or Kite requests during tests.

```powershell
.\.venv\Scripts\python.exe -m py_compile main.py mcp_server.py weather.py stocks.py mcp_tools.py gemini_stream.py kite_auth.py
.\.venv\Scripts\python.exe -m unittest -v
```

The tests cover local MCP discovery and mocked calls, mocked weather/quote
responses, read-only Kite-tool filtering, schema conversion, argument
validation, routing/results/errors, and Gemini stream parsing/fallback.
They do not test live OAuth or live provider behavior.

### Last known verification

- Automated mocked suite: 12 tests passed after the module split and terminal
  formatting work; Python compilation and Pylance checks passed.
- User-reported manual run on 2026-12-31: Gemini answered a simple prompt,
  called the U.S. quote tool, and called the weather tool successfully.
- That manual run also connected to Kite and discovered its tools. An Indian
  Kite market quote was not shown, so that end-to-end path remains unconfirmed.
