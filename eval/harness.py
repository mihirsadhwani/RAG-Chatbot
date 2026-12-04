"""Shared bot-under-test wrapper. Mirrors the /api/chat flow: guardrails first, then the RAG service."""
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from phase5_backend.guardrails import validate_query  # noqa: E402
from phase5_backend.rag_service import RAGService  # noqa: E402

_service = None


def service():
    global _service
    if _service is None:
        _service = RAGService()
    return _service


def ask_bot(query, history=None):
    started = time.perf_counter()
    v = validate_query(query, history=history)
    if not v["valid"]:
        return {"answer": v["rejection_message"], "sources": [], "blocked": True, "engine": "guardrail",
                "intent": v.get("intent"), "latency_ms": int((time.perf_counter() - started) * 1000)}
    out = service().ask(query, history=history)
    return {"answer": out["answer"], "sources": out["sources"], "blocked": False,
            "engine": out.get("engine"), "intent": None,
            "latency_ms": int((time.perf_counter() - started) * 1000)}
