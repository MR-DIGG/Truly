async function get(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok)
        throw new Error(`${url}: ${r.status}`);
    return (await r.json());
}
export const api = {
    status: () => get("/api/status"),
    metrics: () => get("/api/metrics"),
    traces: (q = "", limit = 60) => get(`/api/traces?limit=${limit}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
    trace: (id) => get(`/api/traces/${id}`),
    artifact: async (hash) => {
        const r = await fetch(`/api/artifacts/${hash}`);
        return r.ok ? r.text() : `(artifact ${hash} not found)`;
    },
};
export function stream(onEvent, onState) {
    let es = null;
    const open = () => {
        es = new EventSource("/api/events/stream");
        es.onopen = () => onState(true);
        es.onmessage = (m) => {
            try {
                onEvent(JSON.parse(m.data));
            }
            catch { /* ignore malformed */ }
        };
        es.onerror = () => {
            onState(false);
            es?.close();
            setTimeout(open, 1500);
        };
    };
    open();
}
