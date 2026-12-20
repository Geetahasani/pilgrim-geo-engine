# Pilgrim GEO/AEO Visibility Engine

A weekly, scheduled system that tracks what people ask about **hair fall and hair growth**, what content Pilgrim should create, and how often AI assistants mention Pilgrim compared with competitors.

**Live dashboard:** https://web-wine-rho-86.vercel.app (no login needed)

> Work in progress: the full README (architecture, setup, adding a model, live link, limitations) is written in Phase 8.

## Quick start (local)

```bash
uv venv --python 3.11 .venv && source .venv/bin/activate
uv pip install -r requirements.txt -e .
cp .env.example .env        # add free API keys; leave DATABASE_URL empty to use SQLite
python -m geo.run --all     # migrate + every pipeline step
python scripts/check_grounding.py   # one grounded Gemini call (free-tier check)
pytest
```
