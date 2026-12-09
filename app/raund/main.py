"""Точка входу для uvicorn: `uvicorn raund.main:app --workers 1` (один процес — частина 2, розділ 2)."""
from .app import create_app

app = create_app()
