// L6 API client. Everything is loopback (ADR-0009).
import type { JasonEvent } from "./generated/events.js";

export interface TraceRow {
  request_id: string; thread_id: string | null; started_at: string; ended_at: string;
  path: string | null; request_class: string | null; outcome: string; percept: string | null;
  preview: string | null; event_count: number;
  metrics: { ttfp_ms?: number; ttft_ms?: number; ttc_ms?: number; tokens?: number; model_calls?: number;
             tool_calls?: number; revisions?: number; escalated?: boolean; errors?: number; flags?: string[] };
}

export interface Status {
  layers: Record<string, { name: string; health: string; last_event_at: string | null; events: number }>;
  active_requests: { request_id: string; since: string; stage: string; path: string | null; percept: string; stage_since: string }[];
  pending_confirmations: { tool_request_id: string; prompt: string; since: string; request_id: string }[];
  hardware: { profile?: string; gpu_name?: string; vram_gb?: number; ram_gb?: number; disk_free_gb?: number; min_cuda?: string; notes?: string[] };
  config: { fake_brain?: boolean };
  persona_version: number;
  egress_blocked: number;
  disk_low: { free_gb: number; threshold_gb: number } | null;
  data_usage?: { used_bytes: number; cap_bytes: number; pct: number } | null;
  ingest: { invalid?: number; seq_gaps?: number; lag_ms?: number };
  counts: { events: number; traces: number };
  core_up_at: string | null;
  core_down: boolean;
  brain?: "real" | "fake" | "none";
  missing?: string[];
  models?: Record<string, { state: string; model?: string; device?: string; load_ms?: number; reason?: string }>;
}

export interface Metrics {
  fast: PathMetrics; deliberate: PathMetrics; escalation_rate: number | null;
}
export interface PathMetrics {
  n: number;
  ttfp_ms: { p50: number | null; p95: number | null };
  ttft_ms: { p50: number | null; p95: number | null };
  ttc_ms: { p50: number | null; p95: number | null };
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return (await r.json()) as T;
}

export const api = {
  status: () => get<Status>("/api/status"),
  metrics: () => get<Metrics>("/api/metrics"),
  traces: (q = "", limit = 60) => get<TraceRow[]>(`/api/traces?limit=${limit}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
  trace: (id: string) => get<{ trace: TraceRow; events: JasonEvent[] }>(`/api/traces/${id}`),
  artifact: async (hash: string) => {
    const r = await fetch(`/api/artifacts/${hash}`);
    return r.ok ? r.text() : `(artifact ${hash} not found)`;
  },
};

export function stream(onEvent: (e: JasonEvent) => void, onState: (connected: boolean) => void): void {
  let es: EventSource | null = null;
  const open = () => {
    es = new EventSource("/api/events/stream");
    es.onopen = () => onState(true);
    es.onmessage = (m) => {
      try { onEvent(JSON.parse(m.data) as JasonEvent); } catch { /* ignore malformed */ }
    };
    es.onerror = () => {
      onState(false);
      es?.close();
      setTimeout(open, 1500);
    };
  };
  open();
}
