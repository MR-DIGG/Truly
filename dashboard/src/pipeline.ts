// Draws a Pipeline as an ink thread with stations (ADR-0006: plain SVG, our own layout).
import { fmtMs, type Pipeline, type PipeNode, type ToolTag } from "./model.js";

const SVGNS = "http://www.w3.org/2000/svg";
const PAD_X = 64;

function el<K extends keyof SVGElementTagNameMap>(name: K, attrs: Record<string, string | number> = {}, text?: string) {
  const n = document.createElementNS(SVGNS, name);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  if (text !== undefined) n.textContent = text;
  return n;
}

// Stations already drawn once, so only genuinely new steps get the arrival fade.
const seen = new Set<string>();
const PULSE_MS = 2400;

export type Selection = { kind: "node"; node: PipeNode } | { kind: "tool"; tool: ToolTag; node: PipeNode };

export function renderPipeline(host: HTMLElement, pipe: Pipeline, selectedKey: string | null,
                               onSelect: (s: Selection) => void, live = false): void {
  const nodes = pipe.nodes;
  // fit the whole thread on screen when possible; scroll only when it truly can't fit
  const avail = (host.clientWidth || 1200) - PAD_X * 2;
  const STEP_X = Math.max(98, Math.min(136, nodes.length > 1 ? avail / (nodes.length - 1) : 136));
  // fixed geometry: room for a revise arc above and tool tags below is always reserved,
  // so the page never shifts when one appears mid-request
  const THREAD_Y = 78;
  const TAG_Y = THREAD_Y + 104;
  const width = PAD_X * 2 + Math.max(1, nodes.length - 1) * STEP_X;
  const height = THREAD_Y + 176;
  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img",
    "aria-label": `Process brain for “${pipe.percept}”: ${nodes.map((n) => `${n.label} ${n.state}`).join(", ")}` });
  const x = (i: number) => PAD_X + i * STEP_X;
  const indexOf = new Map(nodes.map((n, i) => [n.key, i]));

  // the thread: solid through finished work, faint ahead of it
  const lastDone = nodes.reduce((acc, n, i) => (n.state !== "pending" ? i : acc), 0);
  svg.append(el("line", { x1: x(0), y1: THREAD_Y, x2: x(nodes.length - 1), y2: THREAD_Y, class: "thread ahead" }));
  if (nodes.length) svg.append(el("line", { x1: x(0), y1: THREAD_Y, x2: x(lastDone), y2: THREAD_Y, class: "thread" }));

  // revise loops: arc above, from the critique back to where the work was redone
  for (const loop of pipe.loops) {
    const a = indexOf.get(loop.fromKey), b = indexOf.get(loop.toKey);
    if (a === undefined || b === undefined) continue;
    const x1 = x(a), x2 = x(b), lift = Math.min(46, 30 + Math.abs(a - b) * 4);
    svg.append(el("path", { d: `M ${x1} ${THREAD_Y - 14} C ${x1} ${THREAD_Y - lift - 14}, ${x2} ${THREAD_Y - lift - 14}, ${x2} ${THREAD_Y - 14}`,
      class: "loop", "marker-end": "url(#arrow)" }));
    svg.append(el("text", { x: (x1 + x2) / 2, y: THREAD_Y - lift - 20, class: "loop-label", "text-anchor": "middle" }, "revised after critique"));
  }
  const defs = el("defs");
  const marker = el("marker", { id: "arrow", viewBox: "0 0 8 8", refX: 4, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" });
  marker.append(el("path", { d: "M 0 0 L 8 4 L 0 8 z", class: "loop-head" }));
  defs.append(marker);
  svg.prepend(defs);

  nodes.forEach((n, i) => {
    const isNew = !seen.has(n.key);
    seen.add(n.key);
    const g = el("g", { class: `station ${n.state}${selectedKey === n.key ? " selected" : ""}${isNew ? " arrive" : ""}`, tabindex: 0, role: "button",
      "aria-label": `${n.label}, ${n.state}${n.durationMs ? `, ${fmtMs(n.durationMs)}` : ""}. ${n.summary}` });
    const cx = x(i);
    // the pulse keeps one global rhythm across redraws, so it never visibly restarts
    if (n.state === "active" || n.state === "waiting") g.append(el("circle", { cx, cy: THREAD_Y, r: 17, class: "halo",
      style: `animation-delay:-${Math.round(performance.now() % PULSE_MS)}ms` }));
    g.append(el("circle", { cx, cy: THREAD_Y, r: 9, class: "dot" }));
    g.append(el("rect", { x: cx - STEP_X / 2 + 6, y: THREAD_Y - 30, width: STEP_X - 12, height: 92, class: "hit" }));
    g.append(el("text", { x: cx, y: THREAD_Y + 34, class: "stage", "text-anchor": "middle" }, n.label));
    const sub = n.state === "waiting" ? "waiting for you" : n.state === "pending" ? "planned" : fmtMs(n.durationMs);
    g.append(el("text", { x: cx, y: THREAD_Y + 52, class: "dur", "text-anchor": "middle" }, sub));
    const title = el("title", {}, `${n.label}: ${n.summary}`);
    g.append(title);
    const pick = () => onSelect({ kind: "node", node: n });
    g.addEventListener("click", pick);
    g.addEventListener("keydown", (ev) => { if ((ev as KeyboardEvent).key === "Enter" || (ev as KeyboardEvent).key === " ") { ev.preventDefault(); pick(); } });
    svg.append(g);

    n.tools.forEach((t, j) => {
      const tagNew = !seen.has(t.key);
      seen.add(t.key);
      const tx = cx + (j - (n.tools.length - 1) / 2) * 112;
      const tg = el("g", { class: `tag ${t.state}${selectedKey === t.key ? " selected" : ""}${tagNew ? " arrive" : ""}`, tabindex: 0, role: "button",
        "aria-label": `Tool ${t.capability}, ${t.state}. ${t.summary}` });
      tg.append(el("path", { d: `M ${cx} ${THREAD_Y + 60} C ${cx} ${TAG_Y - 30}, ${tx} ${TAG_Y - 40}, ${tx} ${TAG_Y - 16}`, class: "string" }));
      tg.append(el("rect", { x: tx - 50, y: TAG_Y - 16, width: 100, height: 46, rx: 3, class: "slip" }));
      tg.append(el("circle", { cx: tx, cy: TAG_Y - 8, r: 2.5, class: "eyelet" }));
      tg.append(el("text", { x: tx, y: TAG_Y + 8, class: "tag-name", "text-anchor": "middle" }, t.capability));
      const note = t.state === "waiting" ? "asking you" : t.decision === "allow" ? "allowed" : t.decision || "";
      tg.append(el("text", { x: tx, y: TAG_Y + 23, class: "tag-note", "text-anchor": "middle" }, t.state === "error" ? (t.decision === "not allowed" || t.decision === "deny" ? "not allowed" : "failed") : note));
      tg.append(el("title", {}, `${t.capability} on ${t.scope}: ${t.summary}`));
      const pickT = () => onSelect({ kind: "tool", tool: t, node: n });
      tg.addEventListener("click", pickT);
      tg.addEventListener("keydown", (ev) => { if ((ev as KeyboardEvent).key === "Enter") pickT(); });
      svg.append(tg);
    });
  });

  host.replaceChildren(svg);
  // while live, keep the station that's working in view; otherwise start at the beginning
  const active = nodes.findIndex((n) => n.state === "active" || n.state === "waiting");
  if (live && active >= 0) {
    const ax = x(active);
    if (ax > host.scrollLeft + host.clientWidth - 80 || ax < host.scrollLeft) host.scrollLeft = Math.max(0, ax - host.clientWidth * 0.5);
  }
}
