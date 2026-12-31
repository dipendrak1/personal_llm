# Project Instructions

## Context

- At the start of a new task, read `docs/PROJECT_CONTEXT.md` for the app overview,
  configuration, architecture, and validation status. This file is the durable
  project context; chat history may not carry over to a new conversation.
- Update `docs/PROJECT_CONTEXT.md` when architecture, setup, safety behavior, or
  validation status materially changes.

## Architecture

- Keep root `main.py` focused on startup, terminal interaction, and orchestration.
- Put MCP discovery, tool schema conversion, argument validation, and routing in
  `src/mcp_tools.py`.
- Put Gemini streaming-event parsing in `src/gemini_stream.py`.
- Put Kite OAuth storage and OS credential-store handling in `src/kite_auth.py`.
- Put read-only Kite tradebook CSV parsing in `src/kite_tradebook.py`.
- Keep local MCP tools registered in `src/mcp_server.py`; provider lookups
  belong in `src/weather.py`, `src/stocks.py`, and `src/mf_valuation.py`.
  Keep MFCentral workbook parsing in `src/mf_holdings.py`.
- Add explanatory docstrings and comments for non-obvious behavior. Avoid
  comments that merely repeat what a line of code already says.

## Security and external services

- Never read, print, search, or modify a local `.env`. Use `.env.example` only
  for documenting variable names, with empty values.
- Never ask the user to paste API keys, OAuth tokens, or encryption keys.
- Keep Kite access read-only. Gemini may receive only `market`, `portfolio`,
  and restricted `orders`; restrict `portfolio` to `profile`, full `holdings`,
  and `positions`, and `orders` to `all_trades` plus pagination fields. Never
  allow margins, GTT, or order-changing modes. Do not sum day/net position
  rows as if they were separate holdings.
- Historical Kite trade history must read from the configured CSV path in
  `src/kite_tradebook.py`. Never accept a file path from Gemini, and keep
  tradebook exports outside the repository.
- Keep OAuth tokens encrypted with a key stored in the OS credential store.
  Fail clearly if a secure credential backend is unavailable; never fall back
  to plaintext OAuth storage.
- Do not make live Gemini, Alpha Vantage, Open-Meteo, Tavily, MFAPI, or Kite
  requests during tests. Mock external responses and credentials.

## Validation

Run these checks after Python changes:

```powershell
.\.venv\Scripts\python.exe -m py_compile main.py src\mcp_server.py src\weather.py src\stocks.py src\mcp_tools.py src\gemini_stream.py src\kite_auth.py src\kite_tradebook.py src\mf_holdings.py src\mf_valuation.py src\web_search.py
.\.venv\Scripts\python.exe -m unittest -v
```

Preserve the streaming terminal UX, server-side conversation context via
`previous_interaction_id`, Gemini function-result call IDs/error status, and
the completed-event fallback for function calls.
