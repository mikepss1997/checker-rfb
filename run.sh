#!/usr/bin/env bash
cd "$(dirname "$0")"
exec uvicorn app.main:app --host "${API_HOST:-0.0.0.0}" --port "${API_PORT:-8000}"
