// Truly dashboard (L6). Hash routes: #/ now, #/traces, #/trace/<id>, #/events, #/tools, #/voice
import { api, stream, type Metrics, type Status, type TraceRow } from "./api.js";
import type { JasonEvent } from "./generated/events.js";
import { buildPipeline, fmtMs, type PipeNode, type Pipeline } from "./model.js";
import { renderPipeline, type Selection } from "./pipeline.js";
import { Voice } from "./voice.js";

const $ = <T extends HTMLElement = HTMLElement>(sel: string, root: ParentNode = document) => root.querySelector(sel) as T;
const h = (tag: string, attrs: Record<string, any> = {}, ...kids: (Node | string | null | undefined)[]) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "class") n.className = v;
    else n.setAttribute(k, v === true ? "" : String(v));
  }
  for (const k of kids) if (k !== null && k !== undefined) n.append(k);
  return n;
};

// ------------------------------------------------------------------ state
const byRequest = new Map<string, JasonEvent[]>();
const order: string[] = [];          // request ids, oldest → newest
const firehose: JasonEvent[] = [];
let status: Status | null = null;
let metrics: Metrics | null = null;
let connected = false;
let following = true;
let pinned: string | null = null;     // request id shown on Now when not following
let selected: Selection | null = null;
let firehosePaused = false;
let firehoseFilter = "";
let traceRows: TraceRow[] = [];
let traceQuery = "";
let replay: { id: string; shown: JasonEvent[]; timer: number | null; speed: number } | null = null;

// ---- conversation (the chat channel lives in the core on :7342; the dashboard talks to it directly)
const CHANNEL = `${location.protocol}//${location.hostname}:7342`;
interface Reply { text: string; done: boolean; stage: string; detail: string; error: boolean; path?: string; ms?: number }
const replies = new Map<string, Reply>();
let channelUp = false;
let draftText = "";
let sending = false;
// permission questions (ADR-0017), reminders and notices (drives, connected apps) arrive on the chat channel
interface Ask { tid: string; rid: string; prompt: string; options: string[]; always: string; answering: boolean }
const asks = new Map<string, Ask>();
interface Notice { id: string; text: string; at: number; icon: string }
const notices: Notice[] = [];
let toolsData: any = null;
// voice (ADR-0012): created after `schedule` exists, see below
let toolsError = "";
// memory (ADR-0022): facts she keeps, past conversations; the Talk view hides bubbles from before New conversation
let memData: any = null;
let convoAfter: string | null = null;

function connectChannel(): void {
  const es = new EventSource(`${CHANNEL}/v1/stream?thread_id=main`);
  es.onopen = () => { channelUp = true; schedule(); };
  es.onerror = () => { channelUp = false; es.close(); schedule(); setTimeout(connectChannel, 2000); };
  es.onmessage = (m) => {
    let msg: any;
    try { msg = JSON.parse(m.data); } catch { return; }
    if (msg.type === "reminder") { remind(msg.reminder_id ?? String(Date.now()), msg.text); return; }
    if (msg.type === "notice") { remind(`n${Date.now()}${Math.random()}`, msg.text, "🔔 "); if (location.hash.startsWith("#/tools")) loadTools(); return; }
    if (msg.type === "voice_change") { if (location.hash.startsWith("#/voice")) loadVoiceCat(); return; }
    if (msg.type === "ask") {
      asks.set(msg.tool_request_id, { tid: msg.tool_request_id, rid: msg.request_id, prompt: msg.prompt,
        options: msg.options ?? ["once", "deny"], always: msg.always_words ?? "", answering: false });
      if (document.hidden) notify("Truly needs a yes or no", msg.prompt);
    }
    if (msg.type === "answered") asks.delete(msg.tool_request_id);
    const rid = msg.request_id as string;
    if (!rid) { schedule(); return; }
    const r = replies.get(rid) ?? { text: "", done: false, stage: "listening", detail: "", error: false };
    if (msg.type === "user") { r.stage = "listening"; following = true; pinned = null; selected = null; }
    if (msg.type === "status") {
      r.stage = msg.stage ?? r.stage;
      // each status replaces the last one's detail; nothing carries over between stages
      r.detail = msg.text ?? msg.step ?? (msg.steps ? msg.steps.join("; ") : "");
    }
    // msg.sep is the whitespace before this sentence (" ", "\n" or "\n\n"), so lists and code keep their lines
    if (msg.type === "delta") r.text = r.text ? `${r.text}${msg.sep ?? " "}${msg.text}` : msg.text;
    if (msg.type === "done") {
      for (const [k, a] of asks) if (a.rid === rid) asks.delete(k);
      r.done = true; r.error = !!msg.error || !!msg.cancelled; r.path = msg.path; r.ms = msg.ms;
      if (!r.text || r.error) r.text = msg.text ?? r.text;
    }
    replies.set(rid, r);
    if (replies.size > 60) replies.delete(replies.keys().next().value as string);
    schedule();
  };
}

function notify(title: string, body: string): void {
  try {
    if ("Notification" in window && Notification.permission === "granted") new Notification(title, { body, tag: "truly" });
  } catch { /* notifications are a nicety */ }
}

function chime(): void {
  try {
    const ctx = new AudioContext();
    [660, 880].forEach((f, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = f; o.connect(g); g.connect(ctx.destination);
      const t0 = ctx.currentTime + i * 0.18;
      g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(0.15, t0 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.35);
      o.start(t0); o.stop(t0 + 0.4);
    });
  } catch { /* no audio */ }
}

function remind(id: string, text: string, icon = "⏰ "): void {
  if (notices.some((n) => n.id === id)) return;
  notices.push({ id, text, at: Date.now(), icon });
  notify("Truly", text);
  chime();
  schedule();
}

async function answerAsk(a: Ask, answer: string): Promise<void> {
  a.answering = true;
  schedule();
  try {
    const r = await fetch(`${CHANNEL}/v1/answer`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool_request_id: a.tid, answer }) });
    if (r.ok || r.status === 409) asks.delete(a.tid);  // 409: already answered or timed out
  } catch { /* channel down */ }
  a.answering = false;
  schedule();
}

const ANSWER_LABELS: Record<string, string> = { once: "Yes, this once", always: "Always", deny: "No" };

function askingSig(): string {
  return [...asks.values()].map((a) => `${a.tid}${a.answering}`).join(",") + "|" + notices.map((n) => n.id).join(",");
}

function askingCard(): Node | null {
  const kids: Node[] = [];
  for (const n of notices) {
    kids.push(h("div", { class: "notice", role: "alert" }, h("strong", {}, n.icon), n.text,
      h("button", { class: "quiet", type: "button", onclick: () => { notices.splice(notices.indexOf(n), 1); schedule(); } }, "Dismiss")));
  }
  const a = [...asks.values()][0];
  if (a) {
    const btns = (["once", "always", "deny"] as const).filter((o) => a.options.includes(o)).map((o) =>
      h("button", { type: "button", class: o === "deny" ? "ask-no" : o === "once" ? "ask-yes" : "quiet",
        disabled: a.answering, onclick: () => answerAsk(a, o) }, o === "always" && a.always ? a.always : ANSWER_LABELS[o]));
    kids.push(h("div", { class: "asking", role: "alertdialog", "aria-label": "Truly is asking permission" },
      h("p", { class: "ask-q" }, h("strong", {}, "Truly is asking: "), a.prompt),
      h("div", { class: "ask-btns" }, ...btns),
      h("p", { class: "asking-note" }, "Or type yes, no, or always in the box.")));
  }
  return kids.length ? h("div", { class: "asking-stack" }, ...kids) : null;
}

async function sendToTruly(text: string): Promise<void> {
  if (!text.trim() || sending) return;
  sending = true;
  schedule();
  try { if ("Notification" in window && Notification.permission === "default") Notification.requestPermission(); } catch { /* */ }
  try {
    const r = await fetch(`${CHANNEL}/v1/say`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, thread_id: "main" }) });
    if (r.ok) { draftText = ""; following = true; pinned = null; selected = null; }
  } catch { /* channel down: the composer says so */ }
  sending = false;
  schedule();
}

const STAGE_WORDS: Record<string, string> = {
  listening: "Reading that", route: "Deciding how hard to think", plan: "Planning", reason: "Working through it",
  draft: "Writing the answer", critique: "Checking the draft", revise: "Fixing the draft", escalate: "Thinking it through properly",
  act: "Working on it", waiting: "Waiting for you",
};

function addEvent(e: JasonEvent): void {
  firehose.push(e);
  if (firehose.length > 600) firehose.splice(0, firehose.length - 600);
  const rid = e.request_id;
  if (!rid || e.layer === "L6") return;
  let list = byRequest.get(rid);
  if (!list) {
    list = [];
    byRequest.set(rid, list);
    order.push(rid);
    if (order.length > 40) byRequest.delete(order.shift()!);
  }
  if (!list.some((x) => x.id === e.id)) list.push(e);
}

let frame = 0;
function schedule(): void {
  if (frame) return;
  frame = requestAnimationFrame(() => { frame = 0; render(); });
}
const voice = new Voice(CHANNEL, () => schedule());
async function pollVoice(): Promise<void> {
  try { voice.setServer(await (await fetch(`${CHANNEL}/v1/voice/status`)).json()); }
  catch { voice.setServer(undefined); }
}

// ------------------------------------------------------------------ helpers
function ago(ts: string | null): string {
  if (!ts) return "no events yet";
  const s = Math.max(0, (Date.now() - Date.parse(ts)) / 1000);
  if (s < 2) return "just now";
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
const clock = (ts: string) => new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const classLabel = (c: string | null) => (c ?? "").replace(/_/g, " ");
const HEALTH_WORD: Record<string, string> = { ok: "working", idle: "quiet", warn: "warning", error: "error", down: "stopped" };

// ------------------------------------------------------------------ in-place updates
// The page is split into named slots. A slot is only rebuilt when its signature (a string of
// everything it shows) changes, and always synchronously, so nothing ever blinks out for a frame.
const sigs = new Map<string, string>();

function ensureView(main: HTMLElement, name: string, ids: string[]): void {
  if (main.dataset.view === name) return;
  main.dataset.view = name;
  sigs.clear();
  main.replaceChildren(...ids.map((id) => h("div", { "data-slot": id })));
}

function slotEl(main: HTMLElement, id: string): HTMLElement {
  return main.querySelector(`[data-slot="${id}"]`) as HTMLElement;
}

function patch(main: HTMLElement, id: string, sig: string, build: () => (Node | null)[] | Node | null): void {
  if (sigs.get(id) === sig) return;
  sigs.set(id, sig);
  const out = build();
  const nodes = (Array.isArray(out) ? out : [out]).filter((n): n is Node => n !== null);
  slotEl(main, id).replaceChildren(...nodes);
}

// ------------------------------------------------------------------ chrome
let headerSig = "";
function renderHeader(): void {
  const hw = status?.hardware ?? {};
  const right = $("#sys");
  const gpu = hw.gpu_name ? `${hw.gpu_name.replace("NVIDIA GeForce ", "")}${hw.vram_gb ? `, ${Math.round(hw.vram_gb)} GB` : ""}` : "no GPU detected";
  const du = status?.data_usage;   // L6 retention (ADR-0013 §9): Truly's data/ against its cap
  const sig = [gpu, hw.profile, hw.disk_free_gb, status?.egress_blocked, status?.disk_low ? 1 : 0, connected, status?.core_down,
    du ? Math.round(du.pct) : "",
    location.hash.split("/")[1] || "", status?.config?.fake_brain].join("|");
  if (sig === headerSig) return;
  headerSig = sig;
  right.replaceChildren(
    h("span", { class: "sys-item", title: `Hardware profile ${hw.profile ?? "?"}${hw.min_cuda ? `; needs CUDA ${hw.min_cuda}+` : ""}` },
      h("span", { class: "sys-k" }, "GPU "), gpu),
    h("span", { class: `sys-item ${status && status.egress_blocked ? "warn" : ""}`,
      title: "Truly blocks every connection that leaves this PC (ADR-0009)" },
      h("span", { class: "sys-k" }, "Network "), status && status.egress_blocked ? `offline, ${status.egress_blocked} blocked` : "offline"),
    h("span", { class: `sys-item ${status?.disk_low ? "warn" : ""}` }, h("span", { class: "sys-k" }, "Disk "),
      hw.disk_free_gb !== undefined ? `${Math.round(hw.disk_free_gb)} GB free` : "…"),
    du ? h("span", { class: `sys-item ${du.pct >= 80 ? "warn" : ""}`,
      title: "Truly's own data folder. Over the cap, the oldest traces are pruned; memory and the audit log never are." },
      h("span", { class: "sys-k" }, "Data "), `${(du.used_bytes / 1024 ** 3).toFixed(1)} of ${Math.round(du.cap_bytes / 1024 ** 3)} GB`) : "",
    h("span", { class: `sys-item conn ${connected ? "on" : "off"}` }, connected ? (status?.core_down ? "Truly stopped" : "Live") : "Reconnecting"),
  );
  const route = location.hash.split("/")[1] || "";
  document.querySelectorAll<HTMLAnchorElement>("nav a").forEach((a) => {
    const r = a.dataset.route!;
    a.toggleAttribute("aria-current", r === route || (r === "history" && (route === "trace" || route === "traces")));
  });
  const fake = $("#fake");
  const brainMode = status?.brain;
  fake.hidden = !(brainMode === "fake");
  fake.textContent = "No model is installed yet, so a stand-in brain is playing pretend requests to show how the dashboard works. Run install-jason.cmd to install Truly's brain.";
  const stop = $("#stop") as HTMLButtonElement;
  stop.hidden = !status || status.core_down;
  ($("#quit") as HTMLButtonElement).hidden = !status || status.core_down;
}

// ------------------------------------------------------------------ Now / trace hero
function currentRequest(): string | null {
  if (!following && pinned) return pinned;
  const active = status?.active_requests?.map((a) => a.request_id).filter((id) => byRequest.has(id)) ?? [];
  if (active.length) return active[active.length - 1];
  return order.length ? order[order.length - 1] : null;
}

function heroFor(pipe: Pipeline, live: boolean, quote = true): HTMLElement {
  const outcomeWord: Record<string, string> = { active: "thinking", committed: "answered", cancelled: "cancelled", waiting: "waiting for you" };
  const meta = h("p", { class: "hero-meta" },
    h("span", { class: `state-word ${pipe.outcome}` }, outcomeWord[pipe.outcome]),
    pipe.path ? h("span", {}, `${pipe.path} path`) : null,
    pipe.requestClass ? h("span", {}, classLabel(pipe.requestClass)) : null,
    pipe.ttftMs !== null ? h("span", {}, `first words in ${fmtMs(pipe.ttftMs)}`) : null,
    pipe.totalMs !== null ? h("span", {}, `done in ${fmtMs(pipe.totalMs)}`) : null,
  );
  const controls = h("div", { class: "hero-controls" });
  if (live) {
    controls.append(h("button", { class: `quiet ${following ? "on" : ""}`, onclick: () => { following = true; pinned = null; selected = null; render(); } },
      following ? "Following live" : "Follow live"));
  } else {
    controls.append(
      h("button", { class: "quiet", onclick: () => startReplay(pipe.requestId, 1) }, "Replay"),
      h("button", { class: "quiet", onclick: () => startReplay(pipe.requestId, 4) }, "Replay 4× speed"));
  }
  return h("section", { class: `hero ${quote ? "" : "compact"}` },
    quote ? h("blockquote", { class: "said" }, pipe.percept || "…") : null,
    meta, controls);
}

const openArtifacts = new Map<string, string | null>();  // "eventId:hash" -> loaded text (null while loading)

function detailSig(pipe: Pipeline): string {
  const r = replies.get(pipe.requestId);
  if (!selected && inTalk) return "hint";
  if (!selected && r) return `reply|${r.text.length}|${r.done}|${r.stage}|${r.detail}|${r.error}`;
  if (!selected) return "answer|" + (pipe.nodes.find((n) => n.stage === "commit")?.summary ?? "");
  const evs = selected.kind === "tool" ? selected.tool.events : selected.node.events;
  const key = selected.kind === "tool" ? selected.tool.key : selected.node.key;
  const summary = selected.kind === "tool" ? selected.tool.summary : selected.node.summary;
  return `${key}|${evs.length}|${summary}`;
}

function detailFor(pipe: Pipeline): HTMLElement {
  const box = h("section", { class: "detail", "aria-live": "polite" });
  const live = replies.get(pipe.requestId);
  if (!selected && inTalk) {
    box.classList.add("quiet-detail");
    box.append(h("p", { class: "hint" }, "Select any step above to see exactly what happened in it."));
    return box;
  }
  if (!selected && live) {
    const body = h("p", { class: `reply ${live.done ? "" : "streaming"} ${live.error ? "err" : ""}` });
    if (live.text) body.append(live.text);
    else body.append(h("span", { class: "reply-stage" }, `${STAGE_WORDS[live.stage] ?? live.stage}${live.detail ? `: ${live.detail}` : ""}`));
    box.append(h("p", { class: "answer-k" }, "Truly"), body);
    if (!live.done) box.append(h("p", { class: "hint" }, "Select any step to see exactly what happened in it."));
    return box;
  }
  if (!selected) {
    const answer = pipe.nodes.find((n) => n.stage === "commit");
    box.append(h("p", { class: "hint" }, answer ? h("span", {}, h("span", { class: "answer-k" }, "Truly said "), answer.summary)
      : "Select any step to see exactly what happened in it."));
    return box;
  }
  const evs = selected.kind === "tool" ? selected.tool.events : selected.node.events;
  const title = selected.kind === "tool" ? `${selected.tool.capability}` : selected.node.label;
  const summary = selected.kind === "tool" ? `${selected.tool.summary || "running"} — ${selected.tool.scope}` : selected.node.summary;
  box.append(h("h3", {}, title), h("p", { class: "detail-summary" }, summary));
  const t0 = evs.length ? Date.parse(evs[0].ts) : 0;
  const list = h("ol", { class: "ev-list" });
  for (const e of evs) {
    const arts = (e.artifacts ?? []).map((a) => {
      const k = `${e.id}:${a.hash}`;
      const kind = a.kind.replace("_", " ");
      const isOpen = openArtifacts.has(k);
      const pre = h("pre", { class: "artifact", hidden: !isOpen }, openArtifacts.get(k) ?? "");
      const btn = h("button", { class: "link", "aria-expanded": String(isOpen), onclick: async () => {
        if (openArtifacts.has(k)) {
          openArtifacts.delete(k);
          pre.hidden = true;
        } else {
          openArtifacts.set(k, null);
          pre.hidden = false;
          const text = await api.artifact(a.hash);
          if (openArtifacts.has(k)) { openArtifacts.set(k, text); pre.textContent = text; }
        }
        btn.textContent = pre.hidden ? `Show ${kind}` : `Hide ${kind}`;
        btn.setAttribute("aria-expanded", String(!pre.hidden));
      } }, isOpen ? `Hide ${kind}` : `Show ${kind}`);
      return h("div", { class: "art" }, btn, pre);
    });
    list.append(h("li", { class: `lvl-${e.level}` },
      h("span", { class: "ev-t" }, `+${fmtMs(Date.parse(e.ts) - t0) || "0 ms"}`),
      h("span", { class: "ev-type" }, e.type),
      h("span", { class: "ev-payload" }, compact(e.payload as Record<string, unknown>)),
      ...arts));
  }
  box.append(list);
  return box;
}

function compact(p: Record<string, unknown>): string {
  const skip = new Set(["request_id", "tool_request_id", "summary"]);
  return Object.entries(p).filter(([k]) => !skip.has(k)).map(([k, v]) => {
    let s = typeof v === "string" ? v : JSON.stringify(v);
    if (s.length > 90) s = s.slice(0, 88) + "…";
    return `${k.replace(/_/g, " ")}: ${s}`;
  }).join("   ");
}

function threadSig(pipe: Pipeline): string {
  const nodes = pipe.nodes.map((n) => `${n.key}:${n.state}:${n.label}:${n.durationMs === null ? "" : Math.round(n.durationMs / 10)}:` +
    n.tools.map((t) => `${t.key}${t.state}${t.decision}`).join(","));
  const sel = selected ? (selected.kind === "tool" ? selected.tool.key : selected.node.key) : "";
  return `${pipe.requestId}|${nodes.join(";")}|${pipe.loops.map((l) => l.fromKey + l.toKey).join(",")}|${sel}|${following}`;
}

function patchThread(main: HTMLElement, pipe: Pipeline | null, live: boolean): void {
  const host = slotEl(main, "thread");
  if (!pipe) { if (sigs.get("thread") !== "none") { sigs.set("thread", "none"); host.replaceChildren(); } return; }
  let wrap = host.querySelector<HTMLElement>(".thread-wrap");
  if (!wrap) { wrap = h("div", { class: "thread-wrap", tabindex: -1 }); host.replaceChildren(wrap); sigs.delete("thread"); }
  const sig = threadSig(pipe);
  if (sigs.get("thread") === sig) return;
  sigs.set("thread", sig);
  const selKey = selected ? (selected.kind === "tool" ? selected.tool.key : selected.node.key) : null;
  renderPipeline(wrap, pipe, selKey, (s) => {
    selected = s;
    if (!location.hash.startsWith("#/trace/")) { following = false; pinned = pipe.requestId; }
    render();
  }, live && following);
}

function heroSig(pipe: Pipeline, live: boolean): string {
  return [pipe.requestId, pipe.percept, pipe.outcome, pipe.path, pipe.requestClass, pipe.ttftMs, pipe.totalMs, live, following].join("|");
}

// The chat box is built ONCE and never replaced, so typing is never interrupted: the caret,
// selection, IME composition and undo history all live in the same <input> for the page's life.
// Status changes only touch its hint line and enabled state, in place.
let composerEl: HTMLElement | null = null;
let sayInput: HTMLInputElement | null = null;
let sayButton: HTMLButtonElement | null = null;
let sayNote: HTMLElement | null = null;
let vbar: HTMLElement | null = null;
const vel: Record<string, HTMLElement> = {};

function buildComposer(): HTMLElement {
  sayInput = h("input", { type: "text", class: "say-input", placeholder: "Say something to Truly",
    "aria-label": "Message to Truly", autocomplete: "off",
    oninput: (e: Event) => { draftText = (e.target as HTMLInputElement).value; } }) as HTMLInputElement;
  sayButton = h("button", { type: "submit", class: "say-send" }, "Send") as HTMLButtonElement;
  sayNote = h("p", { class: "say-note", hidden: true });
  const form = h("form", { class: "say", onsubmit: (e: Event) => {
    e.preventDefault();
    const text = sayInput!.value;
    if (!text.trim()) return;
    sendToTruly(text).then(() => { if (!draftText) sayInput!.value = ""; });
  } }, sayInput, sayButton);
  // New conversation (ADR-0022): she sums this one up for later and starts fresh.
  const fresh = h("button", { type: "button", class: "quiet new-convo", title: "Start fresh. She sums up this conversation and remembers it.",
    onclick: () => { convoAfter = order[order.length - 1] ?? convoAfter; post("/v1/memory/new", { thread_id: "main" }); render(); } },
    "New conversation");
  form.append(fresh);
  composerEl = h("div", { class: "say-wrap" }, form, buildVoiceBar(), sayNote);
  return composerEl;
}

function buildVoiceBar(): HTMLElement {
  const talk = h("button", { type: "button", class: "talk", title: "Hold to talk (or hold Space)",
    onpointerdown: (e: PointerEvent) => { e.preventDefault(); (e.target as HTMLElement).setPointerCapture?.(e.pointerId); voice.pressTalk(); },
    onpointerup: () => voice.releaseTalk(), onpointercancel: () => voice.releaseTalk(),
    onkeydown: (e: KeyboardEvent) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); voice.pressTalk(); } },
    onkeyup: (e: KeyboardEvent) => { if (e.key === " " || e.key === "Enter") voice.releaseTalk(); } }, "Hold to talk");
  const mode = h("button", { type: "button", class: "quiet", "aria-pressed": "false",
    onclick: () => voice.setMode(voice.state.mode === "open" ? "ptt" : "open") }, "Hands-free");
  const speak = h("select", { class: "speak-sel", "aria-label": "When Truly speaks",
    onchange: (e: Event) => voice.setSpeak((e.target as HTMLSelectElement).value as any) },
    h("option", { value: "voice" }, "Speak replies to voice"), h("option", { value: "all" }, "Speak every reply"),
    h("option", { value: "off" }, "Silent"));
  const hush = h("button", { type: "button", class: "quiet", hidden: true, onclick: () => voice.stopPlayback() }, "Stop talking");
  // ADR-0031: the same switch as live listening in the tray and sidebar — the PC's mic, answering to "Truly"
  const wake = h("button", { type: "button", class: "quiet wake-btn", "aria-pressed": "false",
    title: "Truly listens on this PC's microphone, even with this window closed, and answers when you say \"Truly\". Say \"Truly\" while she's talking to stop her.",
    onclick: () => postLive("/v1/live", { on: !(live?.on) }) }, "Listen for \"Truly\"");
  const liveText = h("span", { class: "v-live", "aria-live": "polite" });
  Object.assign(vel, { talk, mode, speak, hush, wake, live: liveText });
  vbar = h("div", { class: "vbar" }, talk, mode, wake, speak, hush, liveText);
  return vbar;
}

function updateVoiceBar(): void {
  if (!vbar) return;
  const s = voice.state;
  const ready = s.server === "ready" && s.connected;
  vbar.hidden = s.server === "off";
  (vel.talk as HTMLButtonElement).disabled = !ready || s.mode === "open";
  vel.talk.classList.toggle("on", s.talking);
  const label = s.mode === "open" ? (s.hearing ? "Listening…" : "Hands-free on") : s.talking ? "Listening…" : "Hold to talk";
  if (vel.talk.textContent !== label) vel.talk.textContent = label;
  (vel.mode as HTMLButtonElement).disabled = !ready;
  vel.mode.classList.toggle("on", s.mode === "open");
  vel.mode.setAttribute("aria-pressed", String(s.mode === "open"));
  if ((vel.speak as HTMLSelectElement).value !== s.speak) (vel.speak as HTMLSelectElement).value = s.speak;
  vel.hush.hidden = !s.speaking;
  const wakeOn = !!live?.on;
  vel.wake.classList.toggle("on", wakeOn);
  vel.wake.setAttribute("aria-pressed", String(wakeOn));
  (vel.wake as HTMLButtonElement).hidden = !live || live.state === "unavailable";
  const wl = wakeOn ? (live?.state === "starting" ? "Mic starting…" : "Listening for \"Truly\"") : "Listen for \"Truly\"";
  if (vel.wake.textContent !== wl) vel.wake.textContent = wl;
  const text = !ready ? (s.server === "loading" ? "Voice is loading…" : s.server === "unreachable" ? "" : s.reason || "Voice isn't available.")
    : s.micError || (s.partial ? `“${s.partial}”` : s.caption ? `Truly: ${s.caption}` : s.note);
  if (vel.live.textContent !== text) vel.live.textContent = text;
  vel.live.classList.toggle("hearing", !!s.partial);
}

function updateComposer(): void {
  updateVoiceBar();
  if (!sayInput || !sayButton || !sayNote) return;
  const brain = status?.brain;
  const models = Object.values(status?.models ?? {});
  const loading = brain === "real" && (!models.length || models.some((m: any) => m.state !== "ready"));
  // never disable the input while it has focus: a disabled field drops focus and the caret with it
  const typing = document.activeElement === sayInput;
  if (!typing) sayInput.disabled = !channelUp;
  sayButton.disabled = !channelUp || sending;
  const label = sending ? "Sending" : "Send";
  if (sayButton.textContent !== label) sayButton.textContent = label;
  const note = !channelUp ? "Can't reach Truly's chat. Is Truly.exe running?"
    : brain === "fake" ? "No model installed yet, so Truly can't answer. Run install-jason.cmd to install Truly's brain."
    : loading ? "Truly's brain is still loading onto the GPU. You can type now; she'll answer once it's ready."
    : "";
  if (sayNote.textContent !== note) sayNote.textContent = note;
  sayNote.hidden = !note;
}

let inTalk = false;   // true while the Talk view renders (its conversation shows the replies)

function convoSig(): string {
  return order.slice(-8).map((rid) => {
    const r = replies.get(rid);
    return `${rid}:${(byRequest.get(rid) ?? []).length}:${r ? `${r.text.length}${r.done}${r.stage}${r.error}` : ""}`;
  }).join(",") + `|${currentRequest()}|${status?.core_down}`;
}

// The conversation: the last few exchanges as bubbles. Click one to see its steps below.
function conversation(): HTMLElement {
  const box = h("section", { class: "convo", "aria-label": "Conversation", "aria-live": "polite" });
  const cur = currentRequest();
  const shown = order.filter((rid) => !convoAfter || rid > convoAfter).slice(-8);
  for (const rid of shown) {
    const p = buildPipeline(rid, byRequest.get(rid) ?? []);
    const live = replies.get(rid);
    const answer = live?.text || p.nodes.find((n) => n.stage === "commit")?.summary || "";
    const waiting = live && !live.text ? `${STAGE_WORDS[live.stage] ?? live.stage}${live.detail ? `: ${live.detail}` : ""}…`
      : p.outcome === "committed" ? "(answered without words)" : p.outcome === "cancelled" ? "(cancelled)" : "Thinking…";
    const pick = () => {
      following = rid === order[order.length - 1];
      pinned = following ? null : rid;
      selected = null;
      render();
    };
    box.append(h("div", { class: `turn ${rid === cur ? "current" : ""}`, tabindex: 0, onclick: pick,
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") pick(); } },
      h("div", { class: "msg you" }, h("p", { class: "who" }, "You"), h("p", { class: "bubble" }, p.percept || "…")),
      h("div", { class: "msg truly" }, h("p", { class: "who" }, "Truly"),
        h("p", { class: `bubble ${live && !live.done ? "streaming" : ""} ${live?.error ? "err" : ""} ${answer ? "" : "pending"}` },
          answer || waiting))));
  }
  if (!shown.length) {
    box.append(h("section", { class: "empty" },
      h("h2", {}, status?.core_down ? "Truly is stopped." : "Say hello."),
      h("p", {}, status?.core_down ? "Start her by opening Truly.exe in the Truly folder."
        : "Type below, or hold Space to talk. Your conversation shows here.")));
  }
  return box;
}

function viewNow(main: HTMLElement): void {
  inTalk = true;
  try { viewTalk(main); } finally { inTalk = false; }
}

function viewTalk(main: HTMLElement): void {
  ensureView(main, "now", ["convo", "asking", "say", "thread", "hero", "detail", "lower"]);
  const before = sigs.get("convo");
  patch(main, "convo", convoSig(), conversation);
  if (sigs.get("convo") !== before) {
    const c = slotEl(main, "convo").querySelector<HTMLElement>(".convo");
    if (c) c.scrollTop = c.scrollHeight;
  }
  const sayslot = slotEl(main, "say");
  if (!composerEl) buildComposer();
  if (composerEl!.parentElement !== sayslot) sayslot.replaceChildren(composerEl!);  // re-attach the same element
  updateComposer();
  const rid = currentRequest();
  patch(main, "asking", askingSig(), askingCard);
  if (!rid) {
    patch(main, "hero", "empty", () => null);
    patchThread(main, null, true);
    patch(main, "detail", "none", () => null);
  } else {
    const pipe = buildPipeline(rid, byRequest.get(rid) ?? []);
    if (selected) {
      const k = selected.node.key;
      const node = pipe.nodes.find((n) => n.key === k);
      if (!node) selected = null;
      else if (selected.kind === "node") selected = { kind: "node", node };
      else { const tk = selected.tool.key; const tool = node.tools.find((t) => t.key === tk); selected = tool ? { kind: "tool", tool, node } : null; }
    }
    patch(main, "hero", heroSig(pipe, true), () => heroFor(pipe, true, false));
    patchThread(main, pipe, true);
    patch(main, "detail", detailSig(pipe), () => detailFor(pipe));
  }
  patch(main, "lower", lowerSig(), () => lowerPanels());
}

function lowerSig(): string {
  const layers = Object.entries(status?.layers ?? {}).map(([k, L]) => `${k}${L.health}${ago(L.last_event_at)}`).join(",");
  return `${layers}|${JSON.stringify(metrics)}`;
}

function lowerPanels(): HTMLElement {
  const layers = h("section", { class: "panel layers" }, h("h2", {}, "Layers"));
  const ul = h("ul", {});
  for (const [k, L] of Object.entries(status?.layers ?? {})) {
    ul.append(h("li", { class: `health-${L.health}` },
      h("span", { class: "lnum" }, k), h("span", { class: "lname" }, L.name),
      h("span", { class: "lstate" }, `${HEALTH_WORD[L.health] ?? L.health}, ${ago(L.last_event_at)}`)));
  }
  layers.append(ul);

  const speed = h("section", { class: "panel speed" }, h("h2", {}, "Speed"),
    h("p", { class: "panel-note" }, "Last 100 answers. Targets: first words ≤ 600 ms on the fast path."));
  const tbl = h("table", {});
  tbl.append(h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "First words"), h("th", {}, "Done"), h("th", {}, "Count"))));
  const tb = h("tbody", {});
  for (const path of ["fast", "deliberate"] as const) {
    const m = metrics?.[path];
    const ttft95 = m?.ttft_ms.p95 ?? null;
    const over = path === "fast" && ttft95 !== null && ttft95 > 600;
    tb.append(h("tr", {},
      h("th", { scope: "row" }, path === "fast" ? "Fast" : "Deliberate"),
      h("td", {}, m?.n ? fmtMs(m.ttft_ms.p50) : "—", m?.n ? h("small", { class: over ? "over" : "" }, ` p95 ${fmtMs(ttft95)}`) : null),
      h("td", {}, m?.n ? `${fmtMs(m.ttc_ms.p50)}` : "—", m?.n ? h("small", {}, ` p95 ${fmtMs(m.ttc_ms.p95)}`) : null),
      h("td", {}, String(m?.n ?? 0))));
  }
  tbl.append(tb);
  speed.append(tbl);
  if (metrics?.escalation_rate !== null && metrics?.escalation_rate !== undefined) {
    speed.append(h("p", { class: "panel-note" }, `${Math.round(metrics.escalation_rate * 100)}% of fast answers escalated. Healthy range is 3–10%.`));
  }

  return h("div", { class: "lower" }, layers, speed);
}

// ------------------------------------------------------------------ Traces
async function loadTraces(): Promise<void> {
  traceRows = await api.traces(traceQuery);
  schedule();
}

// History (was Traces): earlier conversations, her file changes with Undo, and every trace.
function historySig(): string {
  return order.slice(-12).map((rid) => `${rid}:${(byRequest.get(rid) ?? []).length}:${replies.get(rid)?.done ?? ""}`).join(",");
}

function earlierPanel(): HTMLElement {
  const rows = [...order].reverse().slice(0, 12);
  const ul = h("ul", { class: "earlier-list" }, ...rows.map((rid) => {
    const p = buildPipeline(rid, byRequest.get(rid) ?? []);
    const answer = replies.get(rid)?.text || p.nodes.find((n) => n.stage === "commit")?.summary || "";
    return h("li", {}, h("a", { href: `#/trace/${rid}` },
      h("span", { class: "e-said" }, p.percept || "…"),
      h("span", { class: "e-answer" }, answer || (p.outcome === "committed" ? "" : "thinking…")),
      h("span", { class: "e-when" }, p.totalMs !== null ? `answered in ${fmtMs(p.totalMs)}` : "")));
  }));
  if (!rows.length) ul.append(h("li", { class: "muted" }, "Nothing yet. Your conversations show here."));
  return h("section", { class: "panel tools-panel" }, h("h2", {}, "Earlier conversations"),
    h("p", { class: "hint" }, "Newest first. Open one to see every step she took."), ul);
}

let factDraft = "";
function memoryPanel(): HTMLElement {
  const d = memData;
  const btn = (label: string, fn: () => void) => h("button", { class: "quiet", type: "button", onclick: fn }, label);
  const who = (src: string) => src === "ian" ? "you told her" : "she noticed";
  const facts = d?.facts ?? [];
  const list = !d ? h("p", { class: "muted" }, toolsError || "Loading…")
    : facts.length
      ? h("ul", { class: "tools-list" }, ...facts.map((f: any) => h("li", {},
        h("span", { class: "t-what" }, f.text), h("span", { class: "t-when" }, `${who(f.source)}, ${when(f.at)}`),
        btn("Forget", () => post("/v1/memory/forget", { id: f.id })))))
      : h("p", { class: "muted" }, "Nothing yet. Tell her \"remember that…\", or she'll pick things up after a conversation ends.");
  const input = h("input", { type: "text", class: "say-input", placeholder: "Add something for her to remember", value: factDraft,
    "aria-label": "Something for Truly to remember", maxlength: 300,
    oninput: (e: Event) => { factDraft = (e.target as HTMLInputElement).value; } }) as HTMLInputElement;
  const add = h("form", { class: "say", onsubmit: (e: Event) => {
    e.preventDefault();
    if (!factDraft.trim()) return;
    post("/v1/memory/remember", { text: factDraft.trim() });
    factDraft = "";
  } }, input, h("button", { type: "submit", class: "say-send" }, "Add"));
  const gone = d?.forgotten ?? [];
  return h("section", { class: "panel tools-panel" }, h("h2", {}, "What she remembers"),
    h("p", { class: "hint" }, "Facts about you she keeps in mind in every conversation. Forget anything you don't want her to keep."),
    list, add,
    gone.length ? h("details", {}, h("summary", {}, `Recently forgotten (${gone.length})`),
      h("ul", { class: "tools-list" }, ...gone.map((f: any) => h("li", {},
        h("span", { class: "t-what muted" }, f.text), btn("Bring back", () => post("/v1/memory/restore", { id: f.id })))))) : null);
}

function conversationsPanel(): HTMLElement {
  const d = memData;
  const rows = (d?.conversations ?? []) as any[];
  const body = !d ? h("p", { class: "muted" }, toolsError || "Loading…")
    : rows.length
      ? h("ul", { class: "earlier-list" }, ...rows.map((c: any) => h("li", {},
        h("span", { class: "e-said" }, c.open ? "This conversation" : (c.title || "A conversation")),
        h("span", { class: "e-answer" }, c.summary || (c.open
          ? (d.current?.summarised ? "Long one: she's keeping a summary of the start." : "Still going.")
          : c.pending ? "She'll sum this up when she's free." : "")),
        h("span", { class: "e-when" }, `${when(c.started_at)} · ${c.turns} message${c.turns === 1 ? "" : "s"}`))))
      : h("p", { class: "muted" }, "Nothing yet.");
  return h("section", { class: "panel tools-panel" }, h("h2", {}, "Past conversations"),
    h("p", { class: "hint" }, "A conversation ends when you press New conversation or after a 2-hour break. She keeps a short summary of each."),
    body);
}

function changesPanel(): HTMLElement {
  const d = toolsData;
  const btn = (label: string, fn: () => void) => h("button", { class: "quiet", type: "button", onclick: fn }, label);
  const body = !d ? h("p", { class: "muted" }, toolsError || "Loading…")
    : d.changes.length
      ? h("ul", { class: "tools-list" }, ...d.changes.map((c: any) => h("li", {},
        h("span", { class: "t-when" }, when(c.at)), h("span", { class: "t-what" }, c.summary),
        c.undone ? h("span", { class: "muted" }, "undone") : c.undo ? btn("Undo", () => post("/v1/changes/undo", { id: c.id })) : h("span", { class: "muted" }, "can't undo"))))
      : h("p", { class: "muted" }, "Nothing yet. Every file change she makes shows here with an Undo.");
  return h("section", { class: "panel tools-panel" }, h("h2", {}, "Her changes"), h("p", { class: "hint" }, "Newest first."),
    toolsNote ? h("p", { class: "notice", role: "alert" }, toolsNote) : null, body);
}

function viewHistory(main: HTMLElement): void {
  ensureView(main, "history", ["head", "panels", "thead", "table"]);
  patch(main, "head", "head", () => h("section", { class: "page-head" }, h("h1", {}, "History"),
    h("p", {}, "What you've talked about, what she changed, and every step she took.")));
  patch(main, "panels", historySig() + "|" + JSON.stringify(toolsData?.changes ?? null) + toolsError + toolsNote
    + "|" + JSON.stringify(memData),
    () => h("div", { class: "tools-grid" }, memoryPanel(), conversationsPanel(), earlierPanel(), changesPanel()));
  patch(main, "thead", "thead", () => {
    const search = h("input", { type: "search", placeholder: "Search what you said or what Truly answered", value: traceQuery,
      "aria-label": "Search traces", oninput: (ev: Event) => { traceQuery = (ev.target as HTMLInputElement).value; loadTraces(); } });
    return h("section", { class: "page-head sub-head" }, h("h2", {}, "Traces"),
      h("p", {}, "Every request Truly has handled, newest first. Open one to see every step and replay it."), search);
  });
  patch(main, "table", JSON.stringify(traceRows.map((t) => [t.request_id, t.outcome, t.event_count])) + traceQuery, () => {
    const tbl = h("table", { class: "traces" });
    tbl.append(h("thead", {}, h("tr", {}, ...["When", "You said", "Kind", "Path", "First words", "Done", "Tools", ""].map((t) => h("th", { scope: "col" }, t)))));
    const tb = h("tbody", {});
    for (const t of traceRows) {
      const go = () => { location.hash = `#/trace/${t.request_id}`; };
      tb.append(h("tr", { tabindex: 0, onclick: go, onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") go(); } },
        h("td", { class: "num" }, clock(t.started_at)),
        h("td", { class: "said-cell" }, t.percept ?? "…"),
        h("td", {}, classLabel(t.request_class)),
        h("td", {}, t.path ?? ""),
        h("td", { class: "num" }, fmtMs(t.metrics.ttft_ms)),
        h("td", { class: "num" }, fmtMs(t.metrics.ttc_ms)),
        h("td", { class: "num" }, String(t.metrics.tool_calls ?? 0)),
        h("td", { class: "flags" }, [t.metrics.escalated ? "escalated" : "", t.metrics.revisions ? "revised" : "",
          t.metrics.errors ? "partial" : "", t.outcome === "waiting_for_user" ? "waiting" : ""].filter(Boolean).join(", "))));
    }
    if (!traceRows.length) tb.append(h("tr", {}, h("td", { colspan: 8, class: "panel-note" }, traceQuery ? "No traces match that search." : "No traces yet.")));
    tbl.append(tb);
    return h("div", { class: "table-wrap" }, tbl);
  });
}

const loadedTraces = new Set<string>();
function viewTrace(main: HTMLElement, id: string): void {
  ensureView(main, `trace:${id}`, ["crumb", "hero", "thread", "detail", "replay"]);
  if (!loadedTraces.has(id)) {
    loadedTraces.add(id);
    api.trace(id).then((t) => { for (const e of t.events) addEvent(e); schedule(); })
      .catch(() => { patch(main, "hero", "missing", () => h("section", { class: "empty" }, h("h2", {}, "That trace isn't here."), h("p", {}, "It may have been removed by the retention cap."))); });
  }
  const events = replay && replay.id === id ? replay.shown : byRequest.get(id) ?? [];
  const pipe = buildPipeline(id, events);
  if (selected) {
    const k = selected.node.key;
    const node = pipe.nodes.find((n) => n.key === k);
    if (!node) selected = null;
    else if (selected.kind === "node") selected = { kind: "node", node };
  }
  patch(main, "crumb", "crumb", () => h("p", { class: "crumb" }, h("a", { href: "#/history" }, "History")));
  patch(main, "hero", heroSig(pipe, false), () => heroFor(pipe, false));
  patchThread(main, pipe, false);
  patch(main, "detail", detailSig(pipe), () => detailFor(pipe));
  const rp = replay && replay.id === id ? `Replaying at ${replay.speed}×, ${replay.shown.length} of ${(byRequest.get(id) ?? []).length} events` : "";
  patch(main, "replay", rp, () => rp ? h("p", { class: "panel-note" }, rp) : null);
}

function startReplay(id: string, speed: number): void {
  if (replay?.timer) clearTimeout(replay.timer);
  const all = [...(byRequest.get(id) ?? [])].sort((a, b) => (a.id < b.id ? -1 : 1));
  if (!all.length) return;
  selected = null;
  replay = { id, shown: [], timer: null, speed };
  const t0 = Date.parse(all[0].ts);
  const startedAt = performance.now();
  let i = 0;
  const tick = () => {
    if (!replay || replay.id !== id) return;
    const elapsed = (performance.now() - startedAt) * speed;
    while (i < all.length && Date.parse(all[i].ts) - t0 <= elapsed) replay.shown.push(all[i++]);
    render();
    if (i < all.length) replay.timer = window.setTimeout(tick, 50);
    else { replay.timer = window.setTimeout(() => { replay = null; render(); }, 1200); }
  };
  tick();
}

// ------------------------------------------------------------------ Events
function viewEvents(main: HTMLElement): void {
  ensureView(main, "events", ["head", "list"]);
  patch(main, "head", `head|${firehosePaused}`, () => {
    const prev = document.activeElement as HTMLInputElement | null;
    const hadFocus = prev?.getAttribute("aria-label") === "Filter events";
    const filter = h("input", { type: "search", placeholder: "Filter by type, layer, or text", value: firehoseFilter, "aria-label": "Filter events",
      oninput: (e: Event) => { firehoseFilter = (e.target as HTMLInputElement).value.toLowerCase(); render(); } }) as HTMLInputElement;
    if (hadFocus) requestAnimationFrame(() => filter.focus());
    const pause = h("button", { class: `quiet ${firehosePaused ? "on" : ""}`, onclick: () => { firehosePaused = !firehosePaused; if (firehosePaused) frozen = [...firehose]; render(); } },
      firehosePaused ? "Resume" : "Pause");
    return h("section", { class: "page-head" }, h("h1", {}, "Events"),
      h("p", {}, "Everything every layer reports, as it happens."), h("div", { class: "row" }, filter, pause));
  });
  const src = firehosePaused ? frozen : firehose;
  const rows = src.filter((e) => !firehoseFilter || `${e.type} ${e.layer} ${JSON.stringify(e.payload)}`.toLowerCase().includes(firehoseFilter))
    .slice(-250).reverse();
  patch(main, "list", `${rows.length ? rows[0].id : ""}|${rows.length}|${firehoseFilter}`, () => {
    const list = h("ol", { class: "firehose" });
    for (const e of rows) {
      list.append(h("li", { class: `lvl-${e.level}` }, h("span", { class: "ev-t" }, clock(e.ts)),
        h("span", { class: "lnum" }, e.layer), h("span", { class: "ev-type" }, e.type),
        h("span", { class: "ev-payload" }, compact(e.payload as Record<string, unknown>))));
    }
    return list;
  });
}
let frozen: JasonEvent[] = [];

// ------------------------------------------------------------------ tools: places, drives, connected apps (ADR-0017, ADR-0018)
async function loadTools(): Promise<void> {
  try {
    const r = await fetch(`${CHANNEL}/v1/tools`);
    toolsData = await r.json();
    toolsError = "";
  } catch { toolsError = "Can't reach Truly's core. Is Truly.exe running?"; }
  schedule();
}

let toolsNote = "";
async function loadMemory(): Promise<void> {
  try {
    const r = await fetch(`${CHANNEL}/v1/memory?thread_id=main`);
    memData = await r.json();
  } catch { memData = memData ?? null; }
  schedule();
}

async function post(path: string, body: unknown): Promise<void> {
  try {
    const r = await fetch(`${CHANNEL}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    toolsNote = r.ok ? "" : ((await r.json().catch(() => ({}))).error ?? `That didn't work (${r.status}).`);
  } catch { toolsNote = "Can't reach Truly's core."; }
  loadTools();
  if (path.startsWith("/v1/memory")) loadMemory();
}

function when(ts: number | string): string {
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  return d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

const LEVEL_WORDS: Record<string, string> = { look: "Look", change: "Look and change", off: "Off", ask: "Asks first" };
const EFFECT_LABEL: Record<string, string> = { look: "looks", make: "adds", change: "changes", remove: "removes" };
const RULE_WORDS: Record<string, string> = { always: "Just does it", ask: "Asks first" };
const newPlace = { path: "", level: "look" };
let newApp = "";

function levelPicker(path: string, current: string, allowNone: boolean): Node {
  const opts = ["look", "change", "off"].map((l) => h("option", { value: l, selected: l === current }, LEVEL_WORDS[l]));
  if (!current) opts.unshift(h("option", { value: "", selected: true, disabled: true }, "Asks first"));
  if (allowNone) opts.push(h("option", { value: "none" }, "Back to default"));
  return h("select", { "aria-label": `Level for ${path}`,
    onchange: (e: Event) => post("/v1/places", { path, level: (e.target as HTMLSelectElement).value }) }, ...opts);
}

function viewTools(main: HTMLElement): void {
  ensureView(main, "tools", ["asking", "body"]);
  patch(main, "asking", askingSig(), askingCard);
  const d = toolsData;
  patch(main, "body", JSON.stringify(d) + toolsError + toolsNote, () => {
    if (!d) return h("section", { class: "empty" }, h("p", {}, toolsError || "Loading…"));
    const sec = (title: string, note: string, ...kids: (Node | null)[]) =>
      h("section", { class: "panel tools-panel" }, h("h2", {}, title), note ? h("p", { class: "hint" }, note) : null, ...kids);
    const btn = (label: string, fn: () => void, cls = "quiet") => h("button", { class: cls, type: "button", onclick: fn }, label);

    // places
    const places = h("ul", { class: "tools-list" }, ...d.places.map((p: any) => h("li", {},
      h("span", { class: "t-what" }, h("code", {}, p.path)),
      h("span", { class: "t-when" }, p.by === "ian" ? "your choice" : "default"),
      levelPicker(p.path, p.level, p.by === "ian"))));
    const pathIn = h("input", { type: "text", class: "say-input", placeholder: "A folder or drive, like D:/Music", value: newPlace.path,
      "aria-label": "Folder to add", oninput: (e: Event) => { newPlace.path = (e.target as HTMLInputElement).value; } });
    const lvlIn = h("select", { "aria-label": "Level for the new folder", onchange: (e: Event) => { newPlace.level = (e.target as HTMLSelectElement).value; } },
      ...["look", "change", "off"].map((l) => h("option", { value: l, selected: l === newPlace.level }, LEVEL_WORDS[l])));
    const addPlace = h("div", { class: "ask-btns" }, pathIn, lvlIn,
      btn("Add", () => { if (newPlace.path.trim()) { post("/v1/places", { path: newPlace.path.trim(), level: newPlace.level }); newPlace.path = ""; } }, "ask-yes"));

    // connected apps
    const conns = d.connections;
    const apps = conns.apps.length
      ? h("ul", { class: "tools-list" }, ...conns.apps.map((c: any) => h("li", { class: "conn" },
        h("div", {},
          h("strong", {}, c.name), c.version ? ` ${c.version}` : "", c.maker ? ` · by ${c.maker}` : "",
          h("span", { class: `t-tier conn-${c.state === "on" && c.status === "down" ? "changed" : c.state}` }, c.state === "on" ? (c.status === "down" ? "on, not answering" : c.status === "asleep" ? "on, closed until needed"
            : c.started_by_truly ? "on, running in the background" : "on")
            : c.state === "new" ? "new: waiting for you" : c.state === "changed" ? "changed: check it" : "off"),
          h("p", { class: "hint" }, c.description, c.uses_internet ? " Note: this app says it uses the internet itself." : ""),
          h("ul", { class: "tools-list" }, ...c.actions.map((a: any) => h("li", {},
            h("code", { class: "t-name" }, a.name), h("span", { class: "t-what" }, a.description),
            h("span", { class: `t-tier eff-${a.effect}` }, EFFECT_LABEL[a.effect] ?? a.effect),
            a.effect === "remove" ? h("span", { class: "muted" }, "Asks first")
              : h("select", { "aria-label": `Rule for ${a.name}`, onchange: (e: Event) => post("/v1/connections/rule", { id: c.id, action: a.name, rule: (e.target as HTMLSelectElement).value }) },
                ...["always", "ask"].map((r) => h("option", { value: r, selected: a.rule === r }, RULE_WORDS[r]))))))),
        c.notices.length && c.state === "on" ? h("p", { class: "hint" }, c.notices_on
          ? "It may put short notes in my window (it can't make me do anything)."
          : "Its notes are off: it only answers when I ask it something.") : null,
        h("div", { class: "ask-btns" }, c.state === "on" ? btn("Turn off", () => post("/v1/connections/set", { id: c.id, on: false }))
          : btn(c.state === "off" ? "Turn on" : "Approve and turn on", () => post("/v1/connections/set", { id: c.id, on: true }), "ask-yes"),
          c.notices.length && c.state === "on" ? btn(c.notices_on ? "Turn its notes off" : "Let it send notes",
            () => post("/v1/connections/notices", { id: c.id, on: !c.notices_on })) : null))))
      : h("p", { class: "muted" }, "No apps yet. An app connects by putting its truly-connection.toml in ", h("code", {}, conns.folder ?? "connections"), "/<app>/.");
    const problems = conns.problems?.length
      ? h("ul", { class: "tools-list" }, ...conns.problems.map((p: any) => h("li", { class: "lvl-warn" }, h("code", {}, p.folder), ` ${p.reason}`)))
      : null;

    const rem = d.reminders.upcoming.length
      ? h("ul", { class: "tools-list" }, ...d.reminders.upcoming.map((r: any) => h("li", {},
        h("span", { class: "t-when" }, when(r.due)), h("span", { class: "t-what" }, r.text),
        btn("Cancel", () => post("/v1/reminders/cancel", { id: r.id })))))
      : h("p", { class: "muted" }, "None set. Ask her: \"remind me at 9 to…\"");

    const openApps = h("div", {}, h("ul", { class: "tools-list" }, ...d.apps.map((a: any) => h("li", {},
      h("code", {}, a.app), h("span", { class: "t-when" }, a.by === "ian" ? "your choice" : "default"),
      a.by === "ian" ? btn("Remove", () => post("/v1/apps", { app: a.app, allowed: false })) : null))),
      h("div", { class: "ask-btns" }, h("input", { type: "text", class: "say-input", placeholder: "App name, like winword", value: newApp,
        "aria-label": "App to allow", oninput: (e: Event) => { newApp = (e.target as HTMLInputElement).value; } }),
        btn("Add", () => { if (newApp.trim()) { post("/v1/apps", { app: newApp.trim(), allowed: true }); newApp = ""; } }, "ask-yes")));

    const kindWord: Record<string, string> = { tool: "did", answer: "you answered", place: "you allowed", deny: "blocked", connection: "app setting" };
    const acts = d.recent_actions.length
      ? h("ul", { class: "tools-list" }, ...d.recent_actions.slice(0, 30).map((a: any) => h("li", { class: a.kind === "deny" ? "lvl-warn" : "" },
        h("span", { class: "t-when" }, when(a.at)), h("span", { class: "t-kind" }, kindWord[a.kind] ?? a.kind),
        h("span", { class: "t-what" }, h("code", {}, a.capability ?? a.place ?? a.connection ?? ""), " ",
          a.scope && a.scope !== "-" ? a.scope : "", a.level ? ` → ${a.level}` : "", a.state ? ` → ${a.state}` : "",
          a.answer ? ` → ${ANSWER_LABELS[a.answer] ?? a.answer}` : "", a.reason ? ` (${a.reason})` : ""))))
      : h("p", { class: "muted" }, "Nothing yet.");

    const cat = h("ul", { class: "tools-list" }, ...d.catalog.map((c: any) => h("li", {},
      h("code", { class: "t-name" }, c.name), h("span", { class: "t-what" }, c.description),
      h("span", { class: `t-tier eff-${c.effect}` }, EFFECT_LABEL[c.effect] ?? c.effect))));

    return h("div", { class: "tools-grid" },
      toolsNote ? h("p", { class: "notice", role: "alert" }, toolsNote) : null,
      sec("Places she can use", "Look = she can look, read and search. Look and change = she can also add, edit, copy, move and rename (every change can be undone). Off = never. Anywhere else she asks you first, and putting anything in the Recycle Bin always asks.", places, addPlace),
      sec("Connected apps", "Your other programs. A new app stays off until you turn it on. Adding or looking things up just happens; changes ask until you pick \"Just does it\"; removing always asks.", apps, problems),
      sec("Reminders", "", rem),
      sec("Apps she can open by name", "Files and folders follow the places above.", openApps),
      sec("What she did", "From the tamper-evident audit log.", acts),
      sec("Everything she can do", "", cat));
  });
}

// ------------------------------------------------------------------ voice (ADR-0014)
// A voice is a casting note. Ian sets the home voice and whether Truly may change it; Truly changes her own
// (every permanent change is listed here with a Revert). Previews use the same engine Truly would.
let voiceCat: any = null;
let voiceCatErr = "";
const vd = { draft: "", text: "", prefer: "auto", dirty: false };
let vbusy = "";
let vnote = "";

async function loadVoiceCat(): Promise<void> {
  try {
    const r = await fetch(`${CHANNEL}/v1/voice/profile`);
    voiceCat = r.ok ? await r.json() : null;
    voiceCatErr = r.ok ? "" : (await r.json()).error ?? "Voice is off.";
    if (voiceCat && !vd.dirty) vd.draft = voiceCat.current?.description || voiceCat.home || "";
  } catch { voiceCatErr = "Can't reach Truly's core. Is Truly.exe running?"; }
  schedule();
}

async function vpost(path: string, body: any): Promise<any> {
  const r = await fetch(`${CHANNEL}/v1/voice/${path}`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) });
  const d = await r.json();
  if (!r.ok) throw new Error(d.error);
  return d;
}

let previewAudio: HTMLAudioElement | null = null;
async function preview(key: string, description: string): Promise<void> {
  voice.unlock();
  vbusy = key; vnote = ""; schedule();
  try {
    const r = await fetch(`${CHANNEL}/v1/voice/preview`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ description, prefer: vd.prefer, text: vd.text || undefined }) });
    if (!r.ok) throw new Error((await r.json()).error);
    const eng = r.headers.get("X-Voice-Engine") ?? "", lab = r.headers.get("X-Voice-Label") ?? "";
    const approx = r.headers.get("X-Voice-Approximate") ?? "";
    vnote = `Played on ${eng === "qwen3-tts" ? "the GPU voice" : lab || eng}${approx ? ` — can't do here: ${approx}` : ""}.`;
    const url = URL.createObjectURL(await r.blob());
    previewAudio?.pause();
    previewAudio = new Audio(url);
    previewAudio.onended = () => { vbusy = ""; schedule(); };
    await previewAudio.play();
  } catch (e: any) { voiceCatErr = `Preview failed: ${e?.message ?? e}`; vbusy = ""; }
  schedule();
}

async function vact(key: string, path: string, body: any, done: string): Promise<void> {
  vbusy = key; voiceCatErr = ""; schedule();
  try { await vpost(path, body); vnote = done; vd.dirty = false; await loadVoiceCat(); }
  catch (e: any) { voiceCatErr = `Couldn't do that: ${e?.message ?? e}`; }
  vbusy = ""; schedule();
}

function viewVoice(main: HTMLElement): void {
  ensureView(main, "voice", ["asking", "body"]);
  patch(main, "asking", askingSig(), askingCard);
  const c = voiceCat;
  const sig = JSON.stringify([c, voiceCatErr, vbusy, vnote, vd.prefer, vd.dirty && vd.draft.length, voice.state.listenFor]);
  patch(main, "body", sig, () => {
    if (!c) return h("section", { class: "empty" }, h("h2", {}, "Truly's voice"), h("p", {}, voiceCatErr || "Loading…"));
    const st = c.status ?? {}, cur = c.current ?? {};
    const btn = (key: string, label: string, on: () => void, cls = "quiet") => h("button", { type: "button",
      class: vbusy === key ? `${cls} on` : cls, disabled: !!vbusy && vbusy !== key, onclick: on }, vbusy === key ? "…" : label);
    const src: any = { home: "your home voice", living: "a voice Truly chose", session: "Truly's voice for now",
      reply: "a one-reply voice", preview: "preview" };
    const gpu = st.gpu?.state === "ready" ? "GPU voice running (Qwen3-TTS): any description, any accent, full acting."
      : st.gpu?.state === "not installed" ? "GPU voice not installed — run install-jason.cmd, stage 4, for any accent and full acting. Until then the nearest CPU voice is used."
      : `GPU voice: ${st.gpu?.state ?? "?"}${st.gpu?.reason ? ` (${st.gpu.reason})` : ""}. Using the CPU voice meanwhile.`;
    const now = h("section", { class: "panel tools-panel" }, h("h2", {}, "Right now"),
      h("p", {}, h("b", {}, cur.description ?? c.home)),
      h("p", { class: "hint" }, `Source: ${src[cur.source] ?? cur.source ?? "—"} · engine: ${st.voice ?? st.engine ?? "loading"}`),
      st.approximate?.length ? h("p", { class: "say-note" }, `This engine can't do: ${st.approximate.join(", ")}`) : null,
      h("p", { class: "hint" }, gpu),
      h("div", { class: "mix-row" }, btn("hear-now", "Hear it", () => preview("hear-now", cur.description ?? c.home)),
        st.session ? btn("clear-session", "Drop the \"for now\" voice", () => vact("clear-session", "set", { scope: "session", description: "default" }, "Back to her usual voice.")) : null));
    const ta = h("textarea", { class: "say-input", rows: 3, maxlength: 300,
      oninput: (e: Event) => { vd.draft = (e.target as HTMLTextAreaElement).value; vd.dirty = true; } }) as HTMLTextAreaElement;
    ta.value = vd.draft;
    const textIn = h("input", { type: "text", class: "say-input", value: vd.text, placeholder: c.sample,
      oninput: (e: Event) => { vd.text = (e.target as HTMLInputElement).value; } });
    const prefer = h("div", { class: "eng" }, ...[["auto", "Best available"], ["cpu", "CPU voice"], ["gpu", "GPU voice"]].map(([v, l]) =>
      h("label", {}, h("input", { type: "radio", name: "vpref", checked: vd.prefer === v ? true : undefined,
        disabled: v === "gpu" && st.gpu?.state !== "ready" ? true : undefined, onchange: () => { vd.prefer = v; schedule(); } }), ` ${l}`)));
    const design = h("section", { class: "panel tools-panel" }, h("h2", {}, "Describe a voice"),
      h("p", { class: "hint" }, "Write it like a casting note: age, pitch, texture, accent, attitude, pace. Character types are fine; real people aren't."),
      ta, textIn, prefer,
      h("div", { class: "mix-row" },
        btn("try", "Play it", () => preview("try", vd.draft)),
        btn("home", "Make this her home voice", () => vact("home", "home", { description: vd.draft }, "Saved as her home voice."), "ask-yes"),
        btn("now", "Use for now", () => vact("now", "set", { scope: "session", description: vd.draft }, "She'll use it until restart."))),
      vnote ? h("p", { class: "hint" }, vnote) : null,
      voiceCatErr ? h("p", { class: "say-note" }, voiceCatErr) : null,
      h("h2", { class: "sub" }, "Starting points"),
      h("ul", { class: "cands" }, ...c.presets.map((x: any) => h("li", {},
        h("span", { class: "c-note" }, x.name, h("small", {}, x.description)),
        btn(`p-${x.id}`, "Play", () => preview(`p-${x.id}`, x.description)),
        h("button", { type: "button", class: "quiet", onclick: () => { vd.draft = x.description; vd.dirty = true; schedule(); } }, "Edit")))));
    const lock = h("label", { class: "mix-row" }, h("input", { type: "checkbox", checked: c.locked ? undefined : true,
      onchange: (e: Event) => vact("lock", "lock", { locked: !(e.target as HTMLInputElement).checked },
        (e.target as HTMLInputElement).checked ? "Truly can change her voice." : "Locked to the home voice.") }),
      " Let Truly change her own voice");
    const hist = (c.history ?? []) as any[];
    const history = h("section", { class: "panel tools-panel" }, h("h2", {}, "Home voice and Truly's changes"),
      h("p", {}, "Home: ", h("b", {}, c.home)), lock,
      h("p", { class: "hint" }, "Ask her in chat (\"talk with a London accent\", \"deeper\", \"just for this answer, whisper\"). Permanent changes land here."),
      hist.length ? h("ul", { class: "tools-list" }, ...hist.map((v: any, i: number) => h("li", {},
        h("span", {}, `v${v.version} · ${v.by} · ${String(v.at ?? "").slice(0, 16).replace("T", " ")}`),
        h("small", {}, v.description || "(back to home voice)"),
        i === 0 ? h("small", {}, " — current") : btn(`rv-${v.version}`, "Revert", () => vact(`rv-${v.version}`, "revert", { version: v.version }, `Back to version ${v.version}.`)))))
        : h("p", { class: "hint" }, "She hasn't changed it yet."),
      hist.length ? btn("rv-0", "Back to home voice", () => vact("rv-0", "revert", { version: 0 }, "Back to the home voice.")) : null,
      h("h2", { class: "sub" }, "Hands-free"),
      h("div", { class: "mix-row" },
        h("label", {}, h("input", { type: "radio", name: "lf", checked: voice.state.listenFor === "all" ? true : undefined,
          onchange: () => voice.setListenFor("all") }), " Answer everything it hears"),
        h("label", {}, h("input", { type: "radio", name: "lf", checked: voice.state.listenFor === "name" ? true : undefined,
          onchange: () => voice.setListenFor("name") }), " Only when I start with \"Truly\"")));
    return h("div", { class: "tools-grid" }, now, design, history);
  });
}

// ------------------------------------------------------------------ router
function render(): void {
  renderHeader();
  const main = $("#main");
  const [, route, arg] = location.hash.split("/");
  if (route === "history" || route === "traces") viewHistory(main);
  else if (route === "trace" && arg) viewTrace(main, arg);
  else if (route === "events") viewEvents(main);
  else if (route === "tools") viewTools(main);
  else if (route === "voice") viewVoice(main);
  else viewNow(main);
}

window.addEventListener("hashchange", () => {
  selected = null;
  if (replay?.timer) clearTimeout(replay.timer);
  replay = null;
  if (onHistory()) { loadTraces(); loadTools(); loadMemory(); }
  if (location.hash.startsWith("#/events")) frozen = [...firehose];
  if (location.hash.startsWith("#/tools")) loadTools();
  if (location.hash.startsWith("#/voice")) loadVoiceCat();
  render();
});

function onHistory(): boolean { return location.hash.startsWith("#/history") || location.hash.startsWith("#/traces"); }

// ------------------------------------------------------------------ live listening (ADR-0023)
// The PC's own mic, working even with this window closed. Toggled here or from the tray icon.
interface LiveState { on: boolean; state: string; reason?: string; keep_audio: boolean; keep_minutes?: number;
  buffer_s?: number; transcribing?: boolean; start_in?: "window" | "tray"; error?: string }
let live: LiveState | null = null;
let liveSig = "";
let liveBusy = "";
async function pollLive(): Promise<void> {
  try { live = await (await fetch(`${CHANNEL}/v1/live`)).json(); } catch { live = null; }
  renderLive();
}
async function postLive(path: string, body: Record<string, unknown>, busy = ""): Promise<void> {
  liveBusy = busy;
  renderLive();
  try {
    const r = await fetch(`${CHANNEL}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (path === "/v1/live") live = j;
    else if (j.error) alertLive(j.error);
  } catch { /* the core is down; the next poll says so */ }
  liveBusy = "";
  await pollLive();
}
let liveNote = "";
function alertLive(text: string): void { liveNote = text; renderLive(); window.setTimeout(() => { liveNote = ""; renderLive(); }, 6000); }
function renderLive(): void {
  const box = $("#live");
  if (!box) return;
  const L = live;
  const mins = L?.keep_minutes ?? 10;
  const sig = JSON.stringify([L?.on, L?.state, L?.reason, L?.keep_audio, L?.transcribing, L?.start_in, liveBusy, liveNote,
    L ? Math.min(Math.floor((L.buffer_s ?? 0) / 60), mins) : -1]);
  if (sig === liveSig) return;
  liveSig = sig;
  updateVoiceBar();
  if (!L || L.state === "unavailable") {
    box.replaceChildren(h("p", { class: "live-off-note" }, L?.reason ? `Live listening needs her voice (${L.reason}).` : ""));
    return;
  }
  const on = L.on;
  const kept = Math.min(Math.round((L.buffer_s ?? 0) / 60), mins);
  const parts: (Node | null)[] = [
    h("button", { type: "button", class: `live-btn ${on ? "on" : ""}`, "aria-pressed": on ? "true" : "false",
      title: on ? "Truly is listening on this PC's microphone, even with this window closed. Click to turn the mic off."
        : "Let Truly listen on this PC's microphone in the background, and answer when you say her name.",
      onclick: () => postLive("/v1/live", { on: !on }) },
      h("span", { class: "live-dot", "aria-hidden": "true" }),
      on ? (L.state === "starting" ? "Mic starting…" : "Listening for \"Truly\"") : "Listen for \"Truly\": off"),
    on ? h("span", { class: "live-hint" }, "Say \"Truly\" and then your question. Say \"Truly\" while she's talking to stop her.") : null,
    L.state === "error" && L.reason ? h("span", { class: "live-hint warn" }, `The mic stopped: ${L.reason}`) : null,
    on && L.keep_audio ? h("button", { type: "button", class: "live-link", disabled: !!(L.transcribing || liveBusy),
      onclick: () => postLive("/v1/live/transcribe", {}, "transcribe") },
      L.transcribing || liveBusy === "transcribe" ? "Writing it out…" : `Write out the last ${kept || mins} min`) : null,
    liveNote ? h("span", { class: "live-hint warn" }, liveNote) : null,
    h("details", { class: "live-opts" }, h("summary", {}, "Listening and start-up"),
      h("label", {}, h("input", { type: "checkbox", checked: L.keep_audio,
        onchange: (e: Event) => postLive("/v1/live", { keep_audio: (e.target as HTMLInputElement).checked }) }),
        ` Keep the last ${mins} minutes of sound (in memory only) so she can write it out`),
      h("label", {}, h("input", { type: "checkbox", checked: L.start_in === "tray",
        onchange: (e: Event) => postLive("/v1/live", { start_in: (e.target as HTMLInputElement).checked ? "tray" : "window" }) }),
        " Start Truly in the tray (no window until you click her icon)"),
      h("p", { class: "live-hint" }, "Closing this window keeps Truly running in the tray (look under the ^ by the clock). To close her completely, use Quit Truly below, or right-click her tray icon.")),
  ];
  box.replaceChildren(...parts.filter((n): n is Node => n !== null));
}

let stopArmed = 0;
function wireStop(): void {
  const btn = $("#stop") as HTMLButtonElement;
  btn.addEventListener("click", async () => {
    if (!stopArmed) {
      btn.textContent = "Click again to stop Truly";
      btn.classList.add("armed");
      stopArmed = window.setTimeout(() => { stopArmed = 0; btn.textContent = "Stop"; btn.classList.remove("armed"); }, 3000);
      return;
    }
    clearTimeout(stopArmed);
    stopArmed = 0;
    await fetch("/api/control/kill", { method: "POST" }).catch(() => undefined);
    btn.textContent = "Stopping";
  });
}

let quitArmed = 0;
function wireQuit(): void {
  // ADR-0023: a normal, clean quit from inside the window (the same as "Exit Truly" in the tray)
  const btn = $("#quit") as HTMLButtonElement;
  btn.addEventListener("click", async () => {
    if (!quitArmed) {
      btn.textContent = "Click again to quit";
      btn.classList.add("armed");
      quitArmed = window.setTimeout(() => { quitArmed = 0; btn.textContent = "Quit Truly"; btn.classList.remove("armed"); }, 3000);
      return;
    }
    clearTimeout(quitArmed);
    quitArmed = 0;
    btn.textContent = "Quitting…";
    await fetch("/api/control/quit", { method: "POST" }).catch(() => undefined);
  });
}

async function boot(): Promise<void> {
  wireStop();
  wireQuit();
  connectChannel();
  try {
    const rows = await api.traces("", 8);
    for (const t of rows.reverse()) {
      const full = await api.trace(t.request_id);
      for (const e of full.events) addEvent(e);
    }
  } catch { /* backend not up yet; SSE will retry */ }
  stream((e) => {
    addEvent(e);
    schedule();
  }, (c) => { connected = c; schedule(); });
  const poll = async () => {
    try { status = await api.status(); } catch { status = null; }
    schedule();
  };
  const pollMetrics = async () => { try { metrics = await api.metrics(); } catch { /* */ } };
  await Promise.all([poll(), pollMetrics()]);
  setInterval(poll, 1500);
  setInterval(pollMetrics, 5000);
  setInterval(() => { if (location.hash.startsWith("#/tools") || onHistory()) loadTools(); }, 2500);
  setInterval(() => { if (onHistory()) loadMemory(); }, 5000);
  pollVoice();
  setInterval(pollVoice, 3000);
  pollLive();
  setInterval(pollLive, 2000);
  if (location.hash.startsWith("#/voice")) loadVoiceCat();
  // hold Space to talk (when not typing)
  const typingIn = () => { const a = document.activeElement as HTMLElement | null; return !!a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable); };
  window.addEventListener("keydown", (e) => { if (e.code === "Space" && !e.repeat && !typingIn() && !(document.activeElement instanceof HTMLButtonElement)) { e.preventDefault(); voice.pressTalk(); } });
  window.addEventListener("keyup", (e) => { if (e.code === "Space" && voice.state.talking) { e.preventDefault(); voice.releaseTalk(); } });
  document.addEventListener("pointerdown", () => voice.unlock(), { once: true });
  if (onHistory()) { loadTraces(); loadTools(); loadMemory(); }
  if (location.hash.startsWith("#/tools")) loadTools();
  render();
}

boot();
