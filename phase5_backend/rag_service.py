import os
import re
import time
import json
from datetime import datetime, timedelta, timezone
import requests
from dotenv import load_dotenv, find_dotenv
from phase5_backend import knowledge_base as kb
from phase5_backend.guardrails import output_guard

# Load .env from project root
load_dotenv(find_dotenv(usecwd=True))

def normalize_query(query: str) -> str:
    """Add the detected scheme name to the retrieval query without assuming an AMC."""
    detected = kb.detect_funds(query)
    if len(detected) != 1:
        return query
    q_lower = query.lower()
    if any(s.lower() in q_lower for s in kb.load_funds()):
        return query
    return f"{query} {detected[0]}"


# Per-call generation budget in seconds. Default 2.5s keeps the chat snappy and falls back to the deterministic
# KB engine; the eval harness raises it (GEN_TIMEOUT_S=25) to measure the full LLM path. See eval/RESULTS.md.
GEN_TIMEOUT_S = float(os.environ.get("GEN_TIMEOUT_S", "2.5"))

# Fast models only; called via direct HTTPS REST with a strict 6s timeout (no gRPC 60s hang)
GENERATION_MODELS = [
    "gemini-3-flash-preview",
    "gemini-flash-lite-latest",
]

NO_INFO_RESPONSE = (
    "I couldn't find that information in the knowledge base yet. "
    "Try asking about NAV, SIP amount, expense ratio, holdings, or sector allocation."
)

SYSTEM_INSTRUCTION = """You are a factual mutual fund data assistant for the indexed schemes in the knowledge base.
Answer the user's question using ONLY the Knowledge Base Context provided below.

Capabilities & Rules:
1. Return EXACT values (NAV, NAV date, expense ratio, minimum SIP, AUM, 1D/1Y/3Y/5Y/10Y/All returns, category averages, category ranks, portfolio composition equity/debt/cash/real estate, equity & debt sector allocations, exit load, stamp duty, tax rules, fund managers, and holdings with exact allocation %).
2. Handle indirect, roundabout, multi-step, comparative, or superlative questions across the schemes in context. Compare only schemes whose values are present in the context.
3. Understand English, Hindi, and Hinglish (including typos or casual phrasing). Respond clearly and concisely (1–4 sentences or clean bullet points).
4. Use conversation history if the user asks a follow-up question ("aur iska exit load?", "what about its manager?", "top 5 holdings?").
5. Never give subjective investment advice or tell the user which fund they should buy/sell. Factual comparisons and rankings from the data ARE allowed.
6. If the requested fact is genuinely absent from the context, state that it is not available in the provided context.
7. Always include the relevant source URL(s) from the context at the end of your answer.
8. FRESHNESS (most important): every scheme dossier has a "Data freshness" line. Values marked LIVE are the latest published numbers. Always quote the figures from the Knowledge Base Context and state the NAV date, e.g. "NAV is ₹128.58 as of 01 Dec '26". Never use numbers from memory, and if the conversation history contains different (older) numbers, the Knowledge Base Context wins. If freshness says STORED SNAPSHOT, say the live refresh was unavailable and give the as-of date.
9. Precision: give the exact fund name, value, unit and date. "Expense Ratio" is the figure shown on Groww (before GST and statutory charges); mention "Total expense ratio incl. GST" (in Scheme Info) only if the user asks for it. Annualised returns are % per year; trailing returns are point-to-point to the NAV date; SIP "would become" figures are from the SIP calculator tables.
10. If a value is missing from the context, reply "not available in the indexed sources" instead of guessing. Never invent numbers, dates, holdings or ranks.
11. Reply in the language of the question (English, Hindi or Hinglish)."""


def freshness_meta(used_funds: list) -> dict:
    """NAV date + live/snapshot status for the schemes an answer was built from."""
    funds = kb.load_funds()
    recs = [funds[n] for n in used_funds if n in funds]
    if not recs:
        return {"data_as_of": None, "data_source": None}
    srcs = {(r.get("live") or {}).get("source") for r in recs}
    if srcs == {"groww_live"}:
        source = "live"
    elif srcs <= {"groww_live", "amfi_nav_only"} and None not in srcs:
        source = "live_partial"
    elif srcs == {None}:
        source = "snapshot"
    else:
        source = "mixed"
    dates = [r.get("nav_date") for r in recs if r.get("nav_date")]
    latest = max(dates, key=kb._nav_sort_key) if dates else None
    return {"data_as_of": latest, "data_source": source}


def relevant_sources(answer: str, used_funds: list, fallback_sources=None) -> tuple[list[str], list[str]]:
    """Return indexed URLs for funds actually mentioned; use the selected scope when names are absent."""
    funds = kb.load_funds()
    candidates = [n for n in used_funds if n in funds and funds[n].get("source_url")]
    def normalized(value):
        value = re.sub(r"\b(?:fund|direct|plan|growth)\b", " ", value.lower())
        value = re.sub(r"\b(flexi|multi|mid|small|large)\s*-?\s*cap\b", r"\1cap", value)
        return " ".join(re.sub(r"[^a-z0-9]+", " ", value).split())
    # Explicit citations are useful but must not suppress other named schemes.
    body = " " + normalized(re.sub(r"https?://[^\s)\]>]+", " ", answer or "")) + " "
    names = [n for n in candidates if " " + normalized(n) + " " in body or funds[n]["source_url"] in answer]
    if not names:
        allowed = set(fallback_sources or [])
        names = [n for n in candidates if funds[n]["source_url"] in allowed] or candidates
    return list(dict.fromkeys(funds[n]["source_url"] for n in names)), names


class RAGService:
    """Fast Hybrid Structured Knowledge Base + Chunk Retrieval + Gemini REST Generation service."""

    def __init__(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.embeddings_path = os.path.join(
            self.project_root, "phase3_embeddings", "output", "embeddings.json"
        )

        self.api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        if not self.api_key:
            # Do not crash the whole API (e.g. on a fresh Vercel deploy): the deterministic KB engine still answers.
            print("[RAGService] WARNING: GEMINI_API_KEY not set; using the deterministic KB engine only.")

        self.embedding_model = "models/gemini-embedding-001"
        self.system_instruction = SYSTEM_INSTRUCTION
        self.session = requests.Session()
        self.cooldown_until = {}

        self.store_data = []
        # The 50 MB embeddings file is only used for a lexical confidence score (never for answer text),
        # and its text predates live data, so it is opt-in (RAG_LOAD_CHUNKS=1) and skipped on serverless.
        if os.environ.get("RAG_LOAD_CHUNKS") == "1" and os.path.exists(self.embeddings_path):
            with open(self.embeddings_path, "r", encoding="utf-8") as f:
                raw_chunks = json.load(f)
            # Keep lightweight text metadata in memory (no need to iterate 3072-float arrays on CPU)
            self.store_data = [
                {
                    "text": r["text"],
                    "fund_name": r["fund_name"],
                    "source_url": r["source_url"],
                    "tokens": set(re.findall(r"[a-z0-9]+", r["text"].lower())),
                }
                for r in raw_chunks
            ]
            print(f"[RAGService] Loaded {len(self.store_data)} indexed chunks from {self.embeddings_path}")

        print(f"[RAGService] Fast Hybrid KB Generator initialized ({len(kb.load_funds())} funds).")

    def _retrieve_fast(self, query: str, fund: str | None = None, top_k: int = 5) -> list:
        """Instant (<1ms) local chunk retrieval without a blocking remote embedding network call."""
        if not self.store_data:
            return []
        q_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
        if not q_tokens:
            return []

        search_data = self.store_data
        if fund:
            filtered = [row for row in self.store_data if row["fund_name"].lower() == fund.lower()]
            if filtered:
                search_data = filtered

        scored = []
        for row in search_data:
            overlap = len(q_tokens & row["tokens"]) / max(len(q_tokens), 1)
            scored.append((overlap, row))
        scored.sort(key=lambda x: x[0], reverse=True)

        return [
            {
                "document_text": row["text"],
                "fund_name": row["fund_name"],
                "source_url": row["source_url"],
                "similarity_score": round(float(sc), 3),
            }
            for sc, row in scored[:top_k]
        ]

    def _call_gemini_rest(self, model_name: str, user_prompt: str, timeout: float = 5.5) -> str | None:
        """Direct REST call to Gemini with strict timeout and 429 cooldown tracking."""
        now = time.time()
        if not self.api_key or self.cooldown_until.get(model_name, 0) > now:
            return None

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": self.system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 450},
        }
        try:
            resp = self.session.post(
                url,
                params={"key": self.api_key},
                json=payload,
                timeout=timeout,
            )
            if resp.status_code == 429:
                print(f"[RAGService] {model_name} hit 429 rate limit; cooling down for 180s.")
                self.cooldown_until[model_name] = now + 180
                return None
            if not resp.ok:
                print(f"[RAGService] {model_name} HTTP {resp.status_code}: {resp.text[:120]}")
                self.cooldown_until[model_name] = now + 60
                return None
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return None
            candidate = candidates[0]
            # Never present a partial completion as a successful factual answer.
            if candidate.get("finishReason") != "STOP":
                return None
            parts = candidate.get("content", {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            return text or None
        except requests.Timeout:
            print(f"[RAGService] {model_name} timed out after {timeout}s; cooling down for 120s.")
            self.cooldown_until[model_name] = now + 120
            return None
        except Exception as e:
            print(f"[RAGService] {model_name} request error: {e}")
            return None

    _METRIC_RE = re.compile(
        r"\b(nav|expense|ratio|sip|aum|size|exit|load|return|returns|risk|manager|managers|holding|holdings|"
        r"performance|tax|benchmark|rank|category|kitna|kya|batao)\b",
        re.I,
    )
    _VAGUE_RE = re.compile(r"\b(it|its|them|those|these|that one|this one|second one|first one|large one|small one|the one)\b", re.I)

    def _clarification(self, query: str, fund: str | None, history: list | None) -> str | None:
        """Return a clarifying question when the query can't be tied to any scheme, else None.

        Skipped whenever there is context to lean on: a selected scheme, prior turns, a named scheme/AMC,
        a cross-scheme ask ("lowest expense ratio"), or a stock/holding search.
        """
        if fund or history:
            return None
        detected = kb.detect_funds(query)
        tokens = re.findall(r"[a-zA-Z]+", query)
        dangling_reference = not detected and bool(self._VAGUE_RE.search(query))  # "compare them", "the second one"
        if (kb.wants_all_funds(query) and not dangling_reference) or (detected and len(detected) < 5):
            return None
        has_metric = bool(self._METRIC_RE.search(query))
        if not detected:
            if kb.search_holdings_across_funds(query):
                return None
            if not (has_metric or len(tokens) <= 3 or self._VAGUE_RE.search(query)):
                return None
            return (
                "Which scheme do you mean? I cover 26 Direct Growth schemes across HDFC, ICICI Prudential, SBI, Axis "
                "and Bandhan (small, mid, large, flexi, multi cap and balanced advantage).\n\n"
                "Name the fund house and category, for example: \"What is the NAV of HDFC Mid Cap Fund Direct Growth?\" "
                "or \"icici flexi cap expense ratio\"."
            )
        # a whole fund house or category with no question attached ("Tell me about HDFC", "Axis")
        if not has_metric and len(tokens) <= 5:
            names = ", ".join(kb.short_name(n) for n in detected[:6])
            return (
                f"That covers several schemes ({names}). Which one, and what would you like to know "
                "(NAV, expense ratio, minimum SIP, exit load, returns, holdings, managers)?"
            )
        return None

    # Things people ask that the knowledge base does not hold. Answering with an unrelated fact dump (or today's
    # value for a past date) reads as a confident answer, which is worse than saying "I don't have that".
    _MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    _UNAVAILABLE_TOPICS = [
        (re.compile(r"\b(?:ceo|chief\s+executive|managing\s+director|chairman|chief\s+investment\s+officer|cio|trustees?|board\s+of\s+directors|head\s+office|phone\s+number|contact\s+number)\b", re.I),
         "who runs the fund house or how to contact it"),
        (re.compile(r"\block[\s-]?in\b", re.I), "lock-in periods"),
        (re.compile(r"\b(?:p\s?/\s?e|p\s?/\s?b|price[\s-]to[\s-](?:earnings?|book)|dividend\s+yield|tracking\s+(?:error|difference))\b", re.I),
         "valuation multiples or tracking error"),
        (re.compile(r"\b(?:1[1-9]|[2-9]\d)[\s-]*(?:years?|yrs?)\b.{0,30}\b(?:returns?|cagr|performance)\b|\b(?:returns?|cagr|performance)\b.{0,30}\b(?:1[1-9]|[2-9]\d)[\s-]*(?:years?|yrs?)\b|\b(?:2|4|6|7|8|9)[\s-]*(?:years?|yrs?)\s+(?:annuali[sz]ed\s+)?returns?\b", re.I),
         "returns for that period (I hold 1, 3, 5 and 10 year figures)"),
        (re.compile(r"\b(?:buy|bought|sell|sold|purchased|exited|added|trades?|trading|buying|selling)\b.{0,50}\b(?:last|this|past|previous|yesterday|today)\b.{0,12}\b(?:week|month|day|quarter|session)?\b|\bwhat\s+did\b.{0,40}\b(?:buy|sell|add|exit)\b", re.I),
         "day-to-day portfolio trades"),
    ]
    _HISTORICAL_VALUE = re.compile(
        r"\b(?:nav|expense\s+ratio|aum|fund\s+size|minimum\s+sip|exit\s+load|manager|managers?)\b.{0,60}?\b(?:on|in|as\s+of|during|back\s+in|for)\s+(?:\d{1,2}(?:st|nd|rd|th)?\s+)?(?:" + _MONTHS + r"\s*,?\s*)?(?:19\d\d|20(?:0\d|1\d|2[0-5]))\b",
        re.I,
    )

    def _unavailable_data(self, query: str) -> str | None:
        what = None
        for pattern, label in self._UNAVAILABLE_TOPICS:
            if pattern.search(query):
                what = label
                break
        if what is None and self._HISTORICAL_VALUE.search(query):
            what = "past values (I only hold the latest published figure, not a history)"
        if what is None:
            return None
        return (
            f"I don't have data on {what}, so I won't guess.\n\n"
            "What I do have for each of the 26 schemes: latest NAV with its date, expense ratio, minimum SIP, fund size, "
            "exit load, risk level, 1/3/5/10 year returns, category rank, holdings (as of the last monthly disclosure), "
            "sector allocation and fund managers.\n\n"
            "Try: \"What is the expense ratio of HDFC Mid Cap Fund Direct Growth?\""
        )

    def ask(self, query: str, fund: str | None = None, history: list | None = None) -> dict:
        t0 = time.perf_counter()
        print(f"[RAGService] Query received: {query}")

        greeting_re = re.compile(
            r"^(hi+|hello+|hey+|namaste|namaskar|hola|good\s+(morning|afternoon|evening)|greetings|kaise\s+ho|kya\s+haal)[\s!.,?]*$",
            re.IGNORECASE,
        )
        if greeting_re.match(query.strip()):
            return {
                "answer": (
                    "Hello! I am your mutual fund assistant backed by your indexed knowledge base. "
                    "You can ask me direct or indirect questions about NAV, expense ratio, minimum SIP, AUM, "
                    "1Y/3Y/5Y/10Y returns, category ranks, portfolio equity/debt/cash split, sector allocation, "
                    "exit loads, taxation, fund managers, or scheme holdings across HDFC, ICICI Prudential, SBI, Axis, and Bandhan (formerly IDFC)."
                ),
                "sources": [],
                "top_score": None,
                "fund": None,
                "engine": "greeting",
            }

        unavailable = self._unavailable_data(query)
        if unavailable:
            return {"answer": unavailable, "sources": [], "top_score": None, "fund": None, "engine": "not_available"}

        # Under-specified question with nothing to anchor it ("What's the NAV?", "Axis"): ask, don't guess or dump.
        clarify = self._clarification(query, fund, history)
        if clarify:
            return {"answer": clarify, "sources": [], "top_score": None, "fund": None, "engine": "clarify"}

        # Pull the latest published numbers for the schemes this question is about (cached, parallel, bounded).
        _, live_targets, _, _ = kb.resolve_targets(query, history, fund)
        live_report = kb.refresh_live(live_targets, deadline=3.0)
        print(f"[RAGService] Live refresh: {live_report}")

        kb_context, used_funds, primary_fund = kb.build_context(
            query, history=history, preferred_fund=fund
        )
        funds_map = kb.load_funds()
        sources = [
            funds_map[n]["source_url"]
            for n in used_funds
            if n in funds_map and funds_map[n].get("source_url")
        ]

        # Exact two-scheme expense comparisons are a structured lookup, not a
        # generation problem. Return both records even if one metric is absent.
        named = kb.detect_funds(query)
        metric_query = query.lower()
        if (
            len(named) == 2 and set(used_funds) == set(named)
            and re.search(r"\b(compare|comparison|versus|vs|difference|lower|higher)\b", metric_query)
            and re.search(r"\bexpense\s+ratio\b", metric_query)
            and not re.search(r"\b(nav|returns?|aum|sip|holdings?|tax|risk|manager|exit|sector|performance|gst|benchmark|fees?)\b", metric_query)
        ):
            lines = []
            for name in named:
                record = funds_map[name]
                value = record.get("expense_ratio") or "not available"
                lines.append(f"- {name}: expense ratio {value}. Data: {kb.live_data.freshness_label(record)}.")
            return {
                "answer": "\n".join(lines),
                "sources": list(dict.fromkeys(sources)),
                "top_score": None,
                "fund": None,
                "engine": "kb_lookup",
                **freshness_meta(named),
            }

        norm_q = normalize_query(query)
        chunks = self._retrieve_fast(norm_q, fund=primary_fund)
        top_score = chunks[0]["similarity_score"] if chunks else 1.0

        history_str = ""
        if history:
            recent_turns = history[-6:]
            formatted_turns = [
                f"{t.get('role', 'user').upper()}: {t.get('text', '')}"
                for t in recent_turns
                if isinstance(t, dict) and t.get("text")
            ]
            if formatted_turns:
                history_str = "Recent Conversation History:\n" + "\n".join(formatted_turns) + "\n\n"

        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %H:%M IST")
        user_prompt = (
            f"Current date/time: {ist_now}\n\n"
            f"Knowledge Base Context:\n{kb_context}\n\n"
            f"{history_str}"
            f"User Question:\n{query}\n\n"
            f"Answer (cite exact values from the Knowledge Base Context and include the Groww Source URL):"
        )

        answer = None
        engine_used = None
        generation_started = time.perf_counter()
        total_budget = max(GEN_TIMEOUT_S, 5.0)
        for model_name in GENERATION_MODELS:
            remaining = total_budget - (time.perf_counter() - generation_started)
            if remaining < 0.3:
                break
            text = self._call_gemini_rest(model_name, user_prompt, timeout=min(GEN_TIMEOUT_S, remaining))
            if text:
                answer = text
                engine_used = model_name
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                print(f"[RAGService] Answer generated via {model_name} in {elapsed_ms}ms")
                break

        if answer is None:
            fb = kb.deterministic_fallback_answer(query, used_funds, primary_fund)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            print(f"[RAGService] Answered via instant deterministic KB engine in {elapsed_ms}ms")
            fb_answer, fb_flag = output_guard(fb["answer"])
            fb_sources, cited_funds = relevant_sources(fb_answer, used_funds, fb["sources"]) if fb["sources"] and not fb_flag else ([], [])
            return {
                "answer": fb_answer,
                "sources": fb_sources,
                "top_score": top_score,
                "fund": primary_fund,
                "engine": "kb_fallback",
                **freshness_meta(cited_funds),
            }

        # Second line of defence: the input guardrail can miss a cleverly worded ask; never let advice or
        # internals reach the user from the model's side either.
        answer, guard_flag = output_guard(answer)
        if guard_flag:
            print(f"[RAGService] output_guard flagged: {guard_flag}")
            if guard_flag in ("recommendation_in_output", "secret_in_output"):
                sources = []

        not_avail_phrases = [
            "not available in the provided context",
            "not found in the provided context",
            "information is not available",
            "no information available",
            "not available in the indexed sources",
        ]
        if any(phrase in answer.lower() for phrase in not_avail_phrases):
            answer = NO_INFO_RESPONSE
            sources = []

        sources, cited_funds = relevant_sources(answer, used_funds, sources) if sources else ([], [])
        return {
            "answer": answer,
            "sources": sources,
            "top_score": top_score,
            "fund": primary_fund,
            "engine": engine_used,
            **freshness_meta(cited_funds),
        }
