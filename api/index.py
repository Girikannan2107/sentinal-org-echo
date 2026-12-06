"""Vercel Python function: serves the whole FastAPI app under /api/*."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))

from sentinel.main import app  # noqa: E402,F401
