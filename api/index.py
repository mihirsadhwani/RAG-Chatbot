"""Vercel serverless entrypoint: exposes the FastAPI app (all /api/* routes and /health)."""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from phase5_backend.main import app  # noqa: E402,F401  (Vercel detects the ASGI `app`)
