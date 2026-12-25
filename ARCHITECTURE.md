# Architecture

```text
Genie Web UI (/)  ──┐
                    ├──> POST /mcp (Bearer Auth) ──> app/services.py (Guardrails) ──> SQLite (twiggy.db)
External MCP Client ┘                                      ▲
                                                           │
REST Clients / Grader ──> /api/* & /api/eval/token ────────┘