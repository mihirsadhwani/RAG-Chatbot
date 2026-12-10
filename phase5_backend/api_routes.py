import os
import json
import time
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Response
from phase5_backend.schemas import ChatRequest, ChatResponse, FeedbackRequest, EventRequest
from phase5_backend.guardrails import validate_query
from phase5_backend.rag_service import RAGService, GENERATION_MODELS
from phase5_backend import analytics, knowledge_base as kb, live_data

router = APIRouter()

# Initialize the RAG service once at module load
rag_service = RAGService()
analytics.init_db()


def _funds_path():
    return kb.get_funds_path()


@router.get("/api/funds")
def get_funds(response: Response, live: bool = False):
    """All schemes. ``?live=1`` first pulls the latest numbers (cached for a few minutes)."""
    if not os.path.exists(_funds_path()):
        raise HTTPException(status_code=404, detail="Knowledge base funds file not found.")
    if live:
        kb.refresh_live(deadline=3.0)
    # Public, non-user-specific fund data. Both routes can reuse a recent CDN response.
    response.headers["Cache-Control"] = "public, s-maxage=120, stale-while-revalidate=600"
    return list(kb.load_funds().values())


@router.get("/api/refresh")
def refresh_data(response: Response):
    """Force-refresh every scheme from the live sources (used by schedulers / manual checks)."""
    response.headers["Cache-Control"] = "no-store"
    report = live_data.refresh_many(
        [
            (rec["source_url"], (rec.get("scheme_info") or {}).get("amfi_scheme_code"))
            for rec in kb.load_base_funds().values()
            if rec.get("source_url")
        ],
        ttl=0,
        deadline=20.0,
    )
    return {"report": report, **kb.data_freshness()}


@router.get("/api/status")
def get_status():
    """Data freshness and knowledge-base health for the UI."""
    path = _funds_path()
    last_sync = (
        datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc).isoformat()
        if os.path.exists(path)
        else None
    )
    funds = kb.load_funds()
    fresh = kb.data_freshness()
    return {
        "funds_indexed": len(funds),
        "chunks_indexed": len(rag_service.store_data) or sum(1 + len(f.get("holdings") or []) for f in funds.values()),
        "latest_nav_date": fresh["latest_nav_date"],
        "oldest_nav_date": fresh["oldest_nav_date"],
        "last_data_sync": last_sync,
        "last_live_fetch": fresh["last_live_fetch"],
        "data_sources": fresh["sources"],
        "generator_model": " -> ".join(GENERATION_MODELS) + " -> kb_fallback",
        "embedding_model": rag_service.embedding_model,
    }


@router.get("/api/analytics")
def get_analytics():
    return analytics.summary()


@router.get("/api/eval")
def get_eval():
    """Return latest Golden Eval benchmark summary for the in-app scorecard."""
    eval_path = os.path.join(rag_service.project_root, "eval", "results.json")
    if not os.path.exists(eval_path):
        return {"available": False, "summary": {}, "total": 0, "passed": 0}
    with open(eval_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    results = data.get("results") or []
    passed = sum(1 for r in results if r.get("passed"))
    return {
        "available": True,
        "summary": data.get("summary") or {},
        "total": len(results),
        "passed": passed,
        "pass_rate": round(100 * passed / len(results), 1) if results else 0,
    }


@router.post("/api/feedback")
def post_feedback(req: FeedbackRequest):
    if req.value not in (1, -1):
        raise HTTPException(status_code=422, detail="value must be 1 or -1")
    if not analytics.set_feedback(req.query_id, req.value):
        raise HTTPException(status_code=404, detail="query_id not found")
    return {"ok": True}


@router.post("/api/event")
def post_event(req: EventRequest):
    analytics.log_event(req.event_name, req.detail)
    return {"ok": True}


@router.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    query = request.query.strip()
    fund = request.fund.strip() if request.fund else None
    history = [t.model_dump() for t in request.history] if request.history else None
    source_ui = request.source_ui or "chat_input"
    started = time.perf_counter()
    print(f"[API] chat endpoint called: query='{query}', fund='{fund}', source_ui='{source_ui}'")

    def elapsed():
        return int((time.perf_counter() - started) * 1000)

    # Step 1: Validate with guardrails
    validation = validate_query(query, history=history)
    if not validation["valid"]:
        ms = elapsed()
        qid = analytics.log_query(
            query, fund, ms, None, "blocked", engine="guardrail", source_ui=source_ui
        )
        return ChatResponse(
            answer=validation["rejection_message"],
            sources=[],
            timestamp=datetime.now(timezone.utc),
            query_id=qid,
            latency_ms=ms,
            outcome="blocked",
            engine="guardrail",
        )

    # Step 2: Run RAG pipeline
    try:
        result = rag_service.ask(query, fund=fund, history=history)
    except Exception as e:
        print(f"[API] RAG pipeline error: {e}")
        ms = elapsed()
        qid = analytics.log_query(
            query, fund, ms, None, "error", engine="error", source_ui=source_ui
        )
        return ChatResponse(
            answer="Sorry, an error occurred while processing your question. Please try again.",
            sources=[],
            timestamp=datetime.now(timezone.utc),
            query_id=qid,
            latency_ms=ms,
            outcome="error",
            engine="error",
        )

    ms = elapsed()
    outcome = analytics.classify_outcome(result["answer"], result["sources"])
    engine = result.get("engine") or "gemini"
    qid = analytics.log_query(
        query,
        result.get("fund") or fund,
        ms,
        result.get("top_score"),
        outcome,
        len(result["sources"]),
        engine=engine,
        source_ui=source_ui,
    )
    return ChatResponse(
        answer=result["answer"],
        sources=result["sources"],
        timestamp=datetime.now(timezone.utc),
        query_id=qid,
        latency_ms=ms,
        outcome=outcome,
        engine=engine,
        data_as_of=result.get("data_as_of"),
        data_source=result.get("data_source"),
    )
