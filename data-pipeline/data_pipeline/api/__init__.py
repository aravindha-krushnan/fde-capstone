"""Copilot API and analyst console (requirement 1: APIs, copilot chat, analyst console).

- app.py: routes, validation and error mapping; dispatch() takes plain values, no sockets.
- server.py: the HTTP transport (standard library). Binds to 127.0.0.1 by default.
- chat.py: deterministic intent routing to gateway tools, with case-scoped memory.
- static/: the analyst console (one HTML page, one script, one stylesheet, no build step).
- __main__.py: serve, grant, session and revoke commands for local use.
"""
