const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');

export async function sendChatQuery(query, fund = null, history = null, sourceUi = 'chat_input') {
  const response = await fetch(`${API_BASE}/api/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      query,
      ...(fund ? { fund } : {}),
      ...(history && history.length ? { history } : {}),
      source_ui: sourceUi,
    }),
  });

  if (!response.ok) {
    throw new Error(`API error: ${response.status}`);
  }

  return response.json();
}

// fetch() with a hard timeout so a cold / hanging backend can never block the UI.
async function fetchWithTimeout(url, ms = 8000, options = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    return await fetch(url, { ...options, signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
  }
}

// Bundled snapshot served by the CDN: instant, works even when the backend is cold or down.
export async function fetchStaticFunds() {
  try {
    const res = await fetchWithTimeout('/fund_data.json', 8000);
    return res.ok ? await res.json() : [];
  } catch {
    return [];
  }
}

// live=true asks the backend to pull the latest published numbers first (slower, ~1-3 s).
// Never throws: falls back to the bundled snapshot.
export async function fetchFunds(live = false) {
  try {
    const res = await fetchWithTimeout(`${API_BASE}/api/funds${live ? '?live=1' : ''}`, live ? 20000 : 8000);
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data) && data.length) return data;
    }
  } catch {
    // backend unavailable or slow: use the bundled snapshot
  }
  return fetchStaticFunds();
}

export async function healthCheck() {
  const response = await fetch(`${API_BASE}/health`);
  if (!response.ok) throw new Error('Health check failed');
  return response.json();
}

export async function fetchStatus() {
  const res = await fetch(`${API_BASE}/api/status`);
  if (!res.ok) throw new Error('Status failed');
  return res.json();
}

export async function fetchAnalytics() {
  const res = await fetch(`${API_BASE}/api/analytics`);
  if (!res.ok) throw new Error('Analytics failed');
  return res.json();
}

export async function fetchEvalSummary() {
  const res = await fetch(`${API_BASE}/api/eval`);
  if (!res.ok) throw new Error('Eval fetch failed');
  return res.json();
}

export async function sendFeedback(queryId, value) {
  const res = await fetch(`${API_BASE}/api/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query_id: queryId, value }),
  });
  if (!res.ok) throw new Error('Feedback failed');
  return res.json();
}

export function trackEvent(eventName, detail = null) {
  fetch(`${API_BASE}/api/event`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ event_name: eventName, detail }),
  }).catch(() => {});
}
