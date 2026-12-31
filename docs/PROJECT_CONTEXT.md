# Personal Market Chat — Project Context

Last updated: 2026-12-31

This file is the durable handoff for future work in this workspace. A new chat
does not inherit this chat's full history, so read this file before changing
the application. Workspace-specific coding guidance is in
[`.github/copilot-instructions.md`](../.github/copilot-instructions.md).

## What the app does

This is a Python 3.11+ terminal chat application. It streams replies from
Google Gemini using the Interactions API and lets Gemini call MCP tools for:

- Current weather from Open-Meteo (no API key).
- Read-only U.S. stock quotes from Alpha Vantage `GLOBAL_QUOTE`.
- Public web search through Tavily for current news and indexed online
  discussion. Results are source excerpts, not a representative social feed.
- Indian market quotes, profile, holdings, positions, and current-day fills
  through Zerodha's hosted Kite MCP server. Historical executions can be
  searched from a locally configured tradebook CSV or folder of annual exports.
- Read-only MFCentral scheme holdings and complete transaction queries from a
  locally configured detailed-report XLSX workbook, with current value
  estimates and historical NAV queries using MFAPI.

The configured Gemini model is `gemini-3.5-flash-lite`, set by `MODEL` in
`main.py` for lower latency. It supports function calling and is described by
Google as its fastest general-purpose model. It can be changed to another
Gemini model that supports the Interactions API and function calling and is
enabled for the user's API key.
Changing to a non-Gemini provider requires adapting that provider's SDK,
stream events, tool-call/result format, and conversation-state handling; MCP
does not make the model layer provider-independent by itself.

## How one chat turn works

1. `main.py` starts the local stdio MCP server and connects to Kite with
   browser OAuth. The local server reads only user-configured files for Kite
   trade history and MFCentral holdings.
2. `src/mcp_tools.py` discovers local tools and Kite tools, then exposes only
   Kite's read-only `market`, restricted `portfolio`, and restricted `orders`
   tools to Gemini. Local tools include weather, U.S. quotes, Kite tradebook
   history, MFCentral holdings/transactions, MFAPI scheme search, current and
   historical NAV lookup/valuation, and Tavily web search.
   The `portfolio` schema permits only `profile`, full `holdings`, and
   `positions` modes; margins is rejected before routing.
3. Gemini receives the user message, tool declarations, and (after the first
   turn) `previous_interaction_id`.
4. `src/gemini_stream.py` renders streamed text as Markdown in a live terminal
   panel and assembles streamed function argument fragments. It also reads
   function calls from the completed event as a fallback.
5. `src/mcp_tools.py` validates each call against its MCP input schema, sends it
   to the owning MCP client, and packages the result with the original call ID
   and error status.
6. `main.py` sends the function result back to Gemini, then streams the final
   response.

Conversation state is retained with `previous_interaction_id` only while the
current process is running. It is not saved locally between application runs.
Tool declarations and the system instruction are passed with each model
request. Each request's system instruction includes the current date/time in
Bengaluru (IST), calculated from the application system clock. The assistant is
instructed to use that timestamp for temporal context rather than calling
weather or web search just to determine the time, and to default unspecified
weather locations to Bengaluru. The concise system instruction groups routing
and safety guidance by tool domain; implementation-specific parsing rules live
in the tool descriptions and modules. The tool loop is limited by
`MAX_TOOL_ROUNDS` in `main.py`.

The app intentionally does **not** send `stream_function_call_arguments`:
Gemini rejected that parameter as unknown. The stream parser still supports
argument-delta events if returned, and the completed-event fallback is the
normal path for models that return complete function-call arguments.

## Source layout

- `main.py` — application entry point, Gemini configuration, terminal UI,
  MCP client lifecycles, and orchestration of the chat/tool loop.
- `src/mcp_tools.py` — MCP tool discovery, Gemini function declaration conversion,
  Kite allowlist, argument validation, MCP routing, and result normalization.
- `src/gemini_stream.py` — streamed Gemini Markdown display, extraction of
  function argument deltas and call IDs, and completed-event fallback.
- `src/kite_auth.py` — per-user OAuth directory selection and secure OS keyring
  validation/key creation.
- `src/kite_tradebook.py` — filters and pages a user-configured Kite tradebook
  CSV or folder of CSVs without accepting file paths from Gemini. Kite's
  `trade_type` and `order_execution_time` export columns are recognized.
- `src/mcp_server.py` — local stdio `MCPServer` exposing weather, U.S. quote,
  Kite trade history, MFCentral holdings/transaction queries, MFAPI valuations,
  and public web-search tools.
- `src/mf_holdings.py` — read-only parsing of the configured MFCentral
  detailed-report XLSX for all portfolio columns, transaction history with
  filters and pagination, and the latest purchase/SIP-like contribution.
- `src/mf_valuation.py` — MFAPI scheme-name search, code-based current and
  date-range historical NAV lookups, plus strict name matching to value
  configured MFCentral units.
- `src/weather.py` — Open-Meteo geocoding/current conditions and weather-code
  descriptions. `Bangalore` and `Banglore` normalize to Bengaluru.
- `src/stocks.py` — Alpha Vantage U.S. ticker validation, quote lookup, and
  provider/rate-limit/network error handling.
- `src/web_search.py` — Tavily Search API requests and source-result validation.
- `tests/test_app.py` — standard-library `unittest` cases; external APIs are mocked.
- `requirements.txt` — runtime dependency constraints.
- `.env.example` — variable names with empty values only.

## Adding or changing functionality

### Add a local read-only data tool

1. Put the provider request and provider-specific validation/errors in the
   matching module (or a new provider module).
2. Register a typed, documented function with `@mcp.tool()` in
   `mcp_server.py`; wrap expected provider errors as MCP `ToolError`s.
3. Add a mocked provider-response test and an in-memory MCP discovery/call test
   in `tests/test_app.py`.
4. Update this context if module responsibilities, configuration, or safety
   behavior changes.

Local tools are discovered automatically. Do not put credentials in the
function schema or tool description.

### Change Kite tools

Kite's hosted server may advertise account and account-changing tools.
`src/mcp_tools.discover_tools` is the security boundary: it exposes only Kite
tools named `market`, `portfolio`, and `orders`. The `portfolio` schema and routing
validation allow only `mode="profile"`, `mode="holdings"`, and `mode="positions"`;
holdings are restricted to `type="full"` and the mode is hidden if Kite's
schema cannot guarantee full holdings. Holdings and positions can be paged
with `from`/`limit`. Margins is rejected, as are order, GTT, and other tools.
Use profile, holdings, and positions only for explicit portfolio-analysis or
profile requests. These results are personal data sent to Gemini for the
requested analysis. Position data includes day and net views; do not sum them
together. Use net as current exposure and distinguish day activity when needed.
Do not surface unrelated identity details or recommend trades. For Indian
quotes, guide Gemini to use `market` with `mode="quote"` and exchange-qualified
instruments such as `NSE:INFY`. Use only returned values; do not infer or invent
profile, holdings, positions, or market information.

The `orders` tool is also restricted before it is declared to Gemini: only
`mode="all_trades"` and its pagination fields are exposed. This endpoint covers
today's fills, not historical trade dates. `src/kite_tradebook.py` serves
historical queries from the user-configured `KITE_TRADEBOOK_CSV` path, which
can be one CSV or a dedicated folder of yearly CSV exports. Folder searches
include top-level `.csv` files, combine them by timestamp, then filter and
paginate. The model cannot provide or change this path. Files remain local,
while matching execution rows are sent to Gemini when requested.

MFCentral holdings use `MF_CAS_XLSX` to select one local detailed-report
workbook. The model cannot provide or change that path. The tool reads only the
`Portfolio Details` sheet for all current holdings columns. The
`get_mf_transactions` tool returns every `Transaction Details` column and
supports scheme, description, and date filters plus pagination (up to 500 rows
per page; the default returns up to 500). Fetch every page for whole-period
answers. `get_mf_latest_contribution` is a shortcut that matches
purchase/SIP/subscription/systematic/contribution/lump-sum descriptions and
excludes switches/STP, dividends and reinvestments, redemptions, reversals,
refunds, and withdrawals. It returns only transactions on the latest matching
date and the workbook's transaction date range. Folio numbers are available
for analysis but should not be surfaced unless requested. The export's date
coverage may be limited, so do not infer holdings or transactions outside it.

`get_mf_current_valuation` uses the units in that same workbook and MFAPI's
latest published NAV endpoint to estimate current scheme values. It matches
scheme names by their exact normalized tokens (ignoring word order and the
generic words `plan` and `option`), and reports unresolved or ambiguous schemes
instead of guessing. Each valuation includes its NAV date; this is a NAV-based
estimate, not a live price. The total is marked partial if any scheme could not
be matched. The workbook still needs refreshing after purchases, SIPs,
redemptions, or switches change units; refreshing NAVs alone does not update
unit balances. MFAPI is a public external dependency and may be unavailable or
rate-limited.

For standalone NAV requests, `search_mf_schemes` returns MFAPI's official
scheme names and codes for a typed or approximate name query. The assistant
must show the candidates and ask the user to confirm the exact scheme before
calling `get_mf_latest_nav`; when the user supplies a scheme code directly, it
can call `get_mf_latest_nav` without a name search. The NAV tool returns the
latest published NAV and its date, not an intraday price.
For historical queries, `get_mf_historical_nav` accepts a confirmed scheme code
and either one `from_date` or an inclusive `from_date`/`to_date` range in
`YYYY-MM-DD` format. It returns records in chronological order; non-trading
days or dates without a published NAV are absent. Ask the user for a period
instead of requesting unbounded full history.

### Change Gemini behavior

Keep the system instruction, streaming request, tool declarations, function
result call IDs/error status, and conversation chaining consistent. If
changing model providers, add and test a deliberate adapter rather than
assuming another SDK has Gemini's event shapes or `previous_interaction_id`.

## Configuration and running on Windows

Requirements are Python 3.11 or newer. The dependency ranges are declared in
`requirements.txt`:

- `google-genai>=3.12.0`
- `openpyxl>=3.1,<4.0`
- `keyring>=25.6.0,<27.0.0`
- `mcp>=2.0.0,<3.0.0`
- `python-dotenv>=1.0.0,<2.0.0`
- `colorama>=0.4.6,<1.0.0`
- `rich>=13.9.4,<15.0.0`

Create a local `.env` yourself with `GEMINI_API_KEY` and
`ALPHA_VANTAGE_API_KEY`, and optionally `TAVILY_API_KEY`,
`KITE_TRADEBOOK_CSV`, and `MF_CAS_XLSX`. Set `MF_CAS_XLSX` to the full path of
the MFCentral detailed-report workbook. MFAPI valuation needs no API key. The
app loads configuration without replacing already-set environment variables.
`.env` is ignored by Git; `.env.example` is safe to edit and must contain only
empty placeholders.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\main.py
```

The terminal shows typed user input in cyan and Gemini output in a colorful,
live Markdown panel. A spinner shows while Gemini is preparing a response, and
the panel indicates when a stream is active or complete. Connection/tool
progress uses stderr; routine HTTP request logs are suppressed.
Type `/exit` to leave the chat.

## Security and data behavior

- Never read, print, search, or modify a local `.env` while working in this
  project. Never ask the user to paste keys, access tokens, or encryption keys.
- Kite OAuth uses MCP `BrowserAuth` and `FileOAuthStore`. OAuth data is stored
  under the per-user app-data directory, not the repository, and is encrypted
  with a random key in the OS credential store. Windows requires Windows
  Credential Manager. If a usable secure OS credential backend is unavailable,
  startup fails; there is no unencrypted fallback.
- When requested for portfolio analysis, Kite `portfolio` results for profile,
  full holdings, and positions are included in Gemini's conversation context.
  The app restricts that tool to those modes; trading and margins remain
  unavailable.
- Trade history uses either the local configured CSV or folder of CSVs for
  historical dates, or Kite `orders` with `mode="all_trades"` for today's
  fills. No other orders modes are exposed. Keep all tradebook exports outside
  the repository; only matching paginated results are sent to Gemini when
  requested.
- MFCentral holdings are read from the locally configured `MF_CAS_XLSX`
  workbook. The tool returns scheme names, AMC/category, invested/current
  values, returns, units, and folio numbers. The transaction tool returns
  complete rows from the `Transaction Details` sheet when requested; the
  latest-contribution tool returns only its matching latest-date rows. Keep
  the workbook outside the repository; only requested tool results are sent
  to Gemini, and do not reveal folio numbers unless asked.
- MFAPI valuation uses local MFCentral units with the matched scheme's latest
  published NAV. Results are dated estimates, not live prices; unresolved
  scheme matches are explicit and make the total partial. Unit balances remain
  only as current as the configured workbook.
- `kite_auth.py` performs a disposable credential-store round-trip check and
  deletes the test entry. The actual encryption key remains in the OS
  credential store. Kite OAuth may require browser authorization again after
  expiry or revocation.
- Alpha Vantage quotes may be delayed. The app reports the latest trading day
  and does not call the quote real-time.
- Tavily receives the search query; only validated public-source titles,
  excerpts, and URLs are returned to Gemini. Search results are not a complete
  or representative measure of online discussion, and raw page content is not
  requested.
- Weather and stock provider failures, missing data, and timeouts are returned
  as tool errors rather than fabricated values.
- Market information is not personalized investment advice.
- Never copy `.env`, `.venv`, OAuth cache files, or credential-store contents
  from another machine.

## Validation

Automated tests use mocked provider responses and synthetic XLSX fixtures; do
not read the user's configured MFCentral workbook during tests. Do not make live
Gemini, Alpha Vantage, Open-Meteo, Tavily, MFAPI, or Kite requests during tests.

```powershell
.\.venv\Scripts\python.exe -m py_compile main.py src\mcp_server.py src\weather.py src\stocks.py src\mcp_tools.py src\gemini_stream.py src\kite_auth.py src\kite_tradebook.py src\mf_holdings.py src\mf_valuation.py src\web_search.py
.\.venv\Scripts\python.exe -m unittest -v
```

The tests cover local MCP discovery and mocked calls, mocked weather/quote
responses, Kite tradebook single-file and multi-file reads, MFCentral XLSX
holdings, mocked MFAPI name search, current and historical code-based NAV
lookups, scheme matching and valuation, full transaction filtering/pagination,
and contribution parsing, read-only Kite-tool filtering, schema conversion,
argument validation, routing/results/errors, and Gemini stream parsing/fallback.
They do not test live OAuth or live provider behavior.

### Last known verification

- Latest local check: Python compilation and all 34 mocked unit tests passed.
  Tests include per-request Bengaluru/IST timestamps, MFAPI scheme matching,
  approximate-name search, code-based NAV lookup, valuation, partial-match
  reporting, historical NAV range queries, prompt safeguards, and MCP tool
  registration. No live MFAPI requests or configured workbook reads were made
  during validation.
- User-reported manual run on 2026-12-31: Gemini answered a simple prompt,
  called the U.S. quote tool, and called the weather tool successfully.
- That manual run also connected to Kite and discovered its tools. An Indian
  Kite market quote was not shown, so that end-to-end path remains unconfirmed.
