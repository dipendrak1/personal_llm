# Personal Market Chat

A Python terminal finance-analysis and chat app powered by Gemini and MCP. Ask
about current weather, U.S. stock quotes, or Indian market data, and request a
read-only summary of your Kite or MFCentral holdings and transaction history.

## Features

- Streaming Gemini replies with conversation context while the app is running.
- Current weather from [Open-Meteo](https://open-meteo.com/) with no API key.
- Public web search through Tavily for current news and indexed online
  discussion. Search results are not a complete social-media feed.
- U.S. ticker quotes from Alpha Vantage `GLOBAL_QUOTE`; quote data may be
  delayed and is not described as real-time.
- Indian market quotes through Zerodha's official Kite MCP server.
- Kite OAuth through a browser; Gemini receives the read-only `market` tool
  and restricted `portfolio`/`orders` tools. `portfolio` permits only
  `profile`, full `holdings`, and `positions`; `orders` permits only today's
  read-only `all_trades` mode. Margins, order placement/modification, GTT, and
  other modes remain blocked.
- Historical executions can be searched from one local Kite tradebook CSV or
  a dedicated folder of yearly CSV exports.
  Matching rows and Kite profile/portfolio data are sent to Gemini only when
  needed for the requested analysis.
- Read-only MFCentral holdings and transactions from a locally configured
  detailed-report XLSX workbook. The app can answer transaction questions from
  the exported date range, including the latest contribution.
- Streamed Gemini replies rendered in colorful Markdown panels with a live
  status indicator, cyan user input, and progress logs on stderr.

## Requirements

- Python 3.11 or newer.
- A Gemini API key.
- An Alpha Vantage API key for U.S. stock quotes.
- A Tavily API key for web search (optional).
- A secure OS credential store for encrypted Kite OAuth storage
  (Windows Credential Manager on Windows).

Weather works without any API key. Kite uses browser authorization; do not
create or paste Kite API keys or access tokens into this app.

## Setup on Windows

From the project directory, create a virtual environment and install the
dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create your own local `.env` file with your API keys:

```dotenv
GEMINI_API_KEY=your_gemini_key
ALPHA_VANTAGE_API_KEY=your_alpha_vantage_key
TAVILY_API_KEY=your_tavily_api_key
KITE_TRADEBOOK_CSV=
MF_CAS_XLSX=C:\path\to\your\mfc_detailed_report.xlsx
```

Keep the real `.env` private and local. The checked-in
[`.env.example`](./.env.example) contains variable names with empty values
only. Set `TAVILY_API_KEY` in your local `.env` to enable web search. Tavily
receives the search query, and its public result excerpts are sent to Gemini
to answer. The default fast search uses one credit per request; Tavily's free
plan currently includes 1,000 credits per month and does not require a credit
card. Search sources may not represent all online discussion.
To answer historical trade questions, set `KITE_TRADEBOOK_CSV` in your local
`.env` to either one Kite tradebook CSV or a dedicated folder containing
multiple yearly CSV exports. Folder searches include top-level `.csv` files
and combine them by trade timestamp. Keep the files outside the repository;
the model cannot choose a file or folder path.
The Kite export's `trade_type` and `order_execution_time` columns are supported.
To query mutual fund data, set `MF_CAS_XLSX` to the full path of your
MFCentral detailed-report `.xlsx` file. The workbook must contain the
`Portfolio Details` and `Transaction Details` sheets. MFCentral may limit the
history included in its export; answers cover only the workbook's date range.
The app reads the workbook locally, and sends relevant results to Gemini only
when you ask about your holdings or transactions. Folio numbers are not shown
unless specifically requested.

Start the app:

```powershell
.\.venv\Scripts\python.exe .\main.py
```

On its first Kite connection, the app may open a browser for authorization.
Kite authorization can need renewal after expiry or revocation. Type `/exit`
to end the chat.

## Example questions

- `What's the weather in Bangalore?`
- `What's the latest quote for IBM?`
- `Get an Indian market quote for NSE:INFY.`
- `Show me my Kite profile information.`
- `Analyze my Kite holdings and summarize concentration.`
- `Analyze my current Kite positions without double-counting day and net views.`
- `When did I buy and sell INFY?`
- `Show today's executed trades for INFY.`
- `What was my latest mutual fund contribution?`
- `Show my mutual fund transactions for 2025, grouped by scheme.`
- `How many units did I redeem from a specific fund?`
- `What's being discussed online about silver today?`

For Indian quotes, the assistant uses Kite's `market` tool with quote mode and
an exchange-qualified symbol. It reports only values and timestamps returned
by Kite. If a listing is ambiguous, specify the exchange. Portfolio summaries
are based on data returned by Kite and do not recommend trades or provide
personalized investment advice.
Historical trade dates come from the configured CSV export or folder of
exports; current-day fills come from Kite's read-only `all_trades` mode.
MFCentral holdings come from the configured XLSX portfolio sheet. Transaction
queries use the workbook's full transaction sheet and can be filtered by
scheme, description, or date; the available history is limited to the export.

## Project layout

- [`main.py`](./main.py) — terminal UI, Gemini client, MCP connections, and
  chat/tool orchestration.
- [`src/mcp_server.py`](./src/mcp_server.py) — local stdio MCP server and tool
  registrations.
- [`src/mcp_tools.py`](./src/mcp_tools.py) — tool discovery, Kite allowlist, schema
  validation, and MCP call routing.
- [`src/gemini_stream.py`](./src/gemini_stream.py) — streamed response and tool-call
  parsing.
- [`src/kite_auth.py`](./src/kite_auth.py) — secure OS keyring and OAuth storage setup.
- [`src/kite_tradebook.py`](./src/kite_tradebook.py) — filtered, paginated reads
  from the configured historical Kite tradebook CSV or CSV folder.
- [`src/mf_holdings.py`](./src/mf_holdings.py) — read-only parsing of MFCentral
  holdings and complete, filterable transaction history from XLSX.
- [`src/weather.py`](./src/weather.py) and [`src/stocks.py`](./src/stocks.py) — provider
  lookups for local MCP tools.
- [`src/web_search.py`](./src/web_search.py) — Tavily public-web context
  lookup with source links.
- [`tests/test_app.py`](./tests/test_app.py) — mocked unit and MCP integration tests.
- [`docs/PROJECT_CONTEXT.md`](./docs/PROJECT_CONTEXT.md) — architecture, extension
  guidance, safety rules, and validation status.
- [Workspace Copilot instructions](./.github/copilot-instructions.md) — coding
  and safety guidance for future work in this repository.

## Validation

Compile the application and helper modules:

```powershell
.\.venv\Scripts\python.exe -m py_compile main.py src\mcp_server.py src\weather.py src\stocks.py src\mcp_tools.py src\gemini_stream.py src\kite_auth.py src\kite_tradebook.py src\mf_holdings.py src\web_search.py
```

Run the mocked test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

Tests mock weather, stock, and Tavily Search provider responses and use
in-memory/fake MCP clients. They do not make live Gemini, Alpha Vantage,
Open-Meteo, Tavily, or Kite calls and do not exercise browser OAuth. For
further setup and security details, see
[`docs/PROJECT_CONTEXT.md`](./docs/PROJECT_CONTEXT.md).
