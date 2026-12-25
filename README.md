# Twiggy Genie

AI-powered food ordering platform exposing a Commerce REST API, a remote MCP server (`/mcp`), and a web chat agent (`/`).

## Quick Setup (Local)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m app.seed
uvicorn app.main:app --reload --port 8000