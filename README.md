# Personal Market Chat

A Python terminal chat app powered by Gemini and MCP. Ask about current
weather, U.S. stock quotes, or Indian market quotes through Zerodha's hosted
Kite MCP server.

## Features

- Streaming Gemini replies with conversation context while the app is running.
- Current weather from [Open-Meteo](https://open-meteo.com/) with no API key.
- U.S. ticker quotes from Alpha Vantage `GLOBAL_QUOTE`; quote data may be
  delayed and is not described as real-time.
- Indian market quotes through Zerodha's official Kite MCP server.
- Kite OAuth through a browser; Gemini receives only Kite's read-only `market`
  tool, not order, GTT, portfolio, or other account tools.
- Cyan user input, green Gemini output, and progress logs on stderr.

## Requirements

- Python 3.11 or newer.
- A Gemini API key.
- An Alpha Vantage API key for U.S. stock quotes.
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
```

Keep the real `.env` private and local. The checked-in
[`.env.example`](./.env.example) contains variable names with empty values
only. Never share credentials, OAuth tokens, or encryption keys.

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

For Indian quotes, the assistant uses Kite's `market` tool with quote mode and
an exchange-qualified symbol. It reports only values and timestamps returned
by Kite. If a listing is ambiguous, specify the exchange. This app provides
market information, not personalized investment advice.

## Project layout

- [`main.py`](./main.py) — terminal UI, Gemini client, MCP connections, and
  chat/tool orchestration.
- [`mcp_server.py`](./mcp_server.py) — local stdio MCP server and tool
  registrations.
- [`mcp_tools.py`](./mcp_tools.py) — tool discovery, Kite allowlist, schema
  validation, and MCP call routing.
- [`gemini_stream.py`](./gemini_stream.py) — streamed response and tool-call
  parsing.
- [`kite_auth.py`](./kite_auth.py) — secure OS keyring and OAuth storage setup.
- [`weather.py`](./weather.py) and [`stocks.py`](./stocks.py) — provider
  lookups for local MCP tools.
- [`test_app.py`](./test_app.py) — mocked unit and MCP integration tests.
- [`PROJECT_CONTEXT.md`](./PROJECT_CONTEXT.md) — architecture, extension
  guidance, safety rules, and validation status.
- [Workspace Copilot instructions](./.github/copilot-instructions.md) — coding
  and safety guidance for future work in this repository.

## Validation

Compile the application and helper modules:

```powershell
.\.venv\Scripts\python.exe -m py_compile main.py mcp_server.py weather.py stocks.py mcp_tools.py gemini_stream.py kite_auth.py
```

Run the mocked test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

Tests mock weather and stock provider responses and use in-memory/fake MCP
clients. They do not make live Gemini, Alpha Vantage, Open-Meteo, or Kite calls
and do not exercise browser OAuth. For further setup and security details, see
[`PROJECT_CONTEXT.md`](./PROJECT_CONTEXT.md).
