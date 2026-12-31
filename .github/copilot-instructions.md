# Project Instructions

## Context

- At the start of a new task, read `PROJECT_CONTEXT.md` for the app overview,
  configuration, architecture, and validation status. This file is the durable
  project context; chat history may not carry over to a new conversation.
- Update `PROJECT_CONTEXT.md` when architecture, setup, safety behavior, or
  validation status materially changes.

## Architecture

- Keep `main.py` focused on startup, terminal interaction, and orchestration.
- Put MCP discovery, tool schema conversion, argument validation, and routing in
  `mcp_tools.py`.
- Put Gemini streaming-event parsing in `gemini_stream.py`.
- Put Kite OAuth storage and OS credential-store handling in `kite_auth.py`.
- Keep local MCP tools registered in `mcp_server.py`; provider lookups belong in
  `weather.py` and `stocks.py`.
- Add explanatory docstrings and comments for non-obvious behavior. Avoid
  comments that merely repeat what a line of code already says.

## Security and external services

- Never read, print, search, or modify a local `.env`. Use `.env.example` only
  for documenting variable names, with empty values.
- Never ask the user to paste API keys, OAuth tokens, or encryption keys.
- Keep market tools read-only. Gemini may receive only Kite's `market` tool;
  never expose order, GTT, portfolio, or other Kite tools.
- Keep OAuth tokens encrypted with a key stored in the OS credential store.
  Fail clearly if a secure credential backend is unavailable; never fall back
  to plaintext OAuth storage.
- Do not make live Gemini, Alpha Vantage, Open-Meteo, or Kite requests during
  tests. Mock external responses and credentials.

## Validation

Run these checks after Python changes:

```powershell
.\.venv\Scripts\python.exe -m py_compile main.py mcp_server.py weather.py stocks.py mcp_tools.py gemini_stream.py kite_auth.py
.\.venv\Scripts\python.exe -m unittest -v
```

Preserve the streaming terminal UX, server-side conversation context via
`previous_interaction_id`, Gemini function-result call IDs/error status, and
the completed-event fallback for function calls.
