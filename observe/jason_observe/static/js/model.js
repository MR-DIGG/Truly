const ms = (ts) => Date.parse(ts);
const p = (e) => e.payload;
function stageOf(e) {
    const t = e.type;
    if (t.startsWith("percept.transcript") || t === "percept.turn.ended" || t === "percept.bargein")
        return "listen";
    if (t.startsWith("percept."))
        return "perceive";
    if (t.startsWith("memory.recall") || t.startsWith("memory.store"))
        return "recall";
    if (t === "brain.route.decided")
        return "route";
    if (t === "brain.route.escalated")
        return "escalate";
    if (t.startsWith("brain.plan"))
        return "plan";
    if (t === "brain.step.model_call") {
        const sid = String(e.payload.step_id ?? "");
        if (sid === "plan")
            return "plan";
        if (sid === "draft")
            return "draft";
        if (sid.startsWith("critique"))
            return "critique";
    }
    if (t.startsWith("brain.step") || t === "brain.waiting_for_user" || t === "brain.resumed" || t === "brain.error")
        return "reason";
    if (t.startsWith("brain.draft"))
        return "draft";
    if (t.startsWith("brain.critique"))
        return "critique";
    if (t === "brain.commit")
        return "commit";
    if (t.startsWith("voice.engine") || t.startsWith("voice.direction") || t === "voice.bargein")
        return "speak";
    if (t.startsWith("voice."))
        return "express";
    if (t.startsWith("memory.write") || t.startsWith("memory.extract"))
        return "remember";
    return null;
}
export function buildPipeline(requestId, events) {
    const evs = events.filter((e) => e.request_id === requestId).sort((a, b) => (a.id < b.id ? -1 : 1));
    const nodes = [];
    const bySpan = new Map();
    const toolBySpan = new Map();
    const tagParent = new Map();
    const loops = [];
    let percept = "", path = null, requestClass = null;
    let outcome = "active";
    let totalMs = null, ttftMs = null, t0 = null;
    let flags = [];
    let plannedSteps = [];
    let pendingRevise = null;
    for (const e of evs) {
        const P = p(e);
        if (e.type === "percept.received" && t0 === null)
            t0 = ms(e.ts);
        if (e.type === "percept.normalized")
            percept = P.percept_summary ?? "";
        if (e.type === "brain.request.accepted" && !percept)
            percept = P.percept_summary ?? "";
        // tool events live in their own span, parented to a step span
        if (e.type.startsWith("tool.") || e.type === "policy.decision" || e.type.startsWith("persona.")) {
            const sid = e.span_id ?? "";
            let tag = toolBySpan.get(sid);
            if (!tag && e.type === "tool.requested") {
                tag = { key: sid, capability: P.capability, scope: P.scope, state: "active", summary: "", decision: "", events: [] };
                toolBySpan.set(sid, tag);
                const parent = bySpan.get(e.parent_span_id ?? "");
                parent?.tools.push(tag);
                if (parent)
                    tagParent.set(sid, parent);
            }
            const holder = tag ?? bySpan.get(sid);
            if (tag) {
                tag.events.push(e);
                if (e.type === "policy.decision")
                    tag.decision = P.decision;
                if (e.type === "tool.confirm.needed")
                    tag.state = "waiting";
                if (e.type === "tool.permitted" && tag.state === "waiting") {
                    tag.state = "active";
                    if (P.decided_by === "user")
                        tag.decision = "you allowed";
                    const parent = tagParent.get(tag.key);
                    if (parent?.state === "waiting")
                        parent.state = "active";
                }
                if (e.type === "tool.completed") {
                    tag.state = "done";
                    tag.summary = P.summary ?? P.output_summary ?? "";
                }
                if (e.type === "tool.failed") {
                    tag.state = "error";
                    tag.summary = P.message ?? "failed";
                }
                if (e.type === "tool.denied") {
                    tag.state = "error";
                    tag.summary = `denied: ${P.reason}`;
                    tag.decision = "not allowed";
                    const parent = tagParent.get(tag.key);
                    if (parent?.state === "waiting")
                        parent.state = "active";
                }
            }
            else if (holder) {
                holder.events.push(e);
            }
            continue;
        }
        const stage = stageOf(e);
        if (!stage)
            continue;
        const sid = e.span_id ?? e.id;
        let node = bySpan.get(sid);
        if (!node) {
            let label = stage;
            if (stage === "reason")
                label = plannedSteps.length && P.step_id ? `reason ${P.step_id}` : "reason";
            if (stage === "critique") {
                const round = nodes.filter((n) => n.stage === "critique").length;
                label = round ? `critique ${round + 1}` : "critique";
            }
            if (stage === "reason" && e.type === "brain.step.model_call" && plannedSteps.length && P.step_id)
                label = `reason ${P.step_id}`;
            // a span that opens with a model call really started when the call did
            const startTs = e.type === "brain.step.model_call" && P.duration_ms
                ? new Date(ms(e.ts) - Number(P.duration_ms)).toISOString() : e.ts;
            node = { key: sid, stage, label, state: "active", startedTs: startTs, endedTs: null, durationMs: null,
                summary: "", events: [], tools: [] };
            // a planned step that just started replaces its placeholder
            if (stage === "reason" && P.step_id) {
                const ph = nodes.findIndex((n) => n.key === `planned:${P.step_id}`);
                if (ph >= 0)
                    nodes.splice(ph, 1);
            }
            nodes.push(node);
            bySpan.set(sid, node);
            if (pendingRevise && stage === "reason") {
                // loop back to the earlier attempt at this same step, else the last step before the critique
                const before = nodes.slice(0, nodes.indexOf(pendingRevise));
                const same = before.filter((n) => n.stage === "reason" && n.events.some((x) => x.type === "brain.step.started" && p(x).step_id === P.step_id));
                const target = same[same.length - 1] ?? before.filter((n) => n.stage === "reason").pop();
                loops.push({ fromKey: pendingRevise.key, toKey: target ? target.key : node.key, label: "revise" });
                node.label = P.step_id ? `revise ${P.step_id}` : "revise";
                pendingRevise = null;
            }
        }
        node.events.push(e);
        node.endedTs = e.ts;
        node.durationMs = node.startedTs ? ms(e.ts) - ms(node.startedTs) : null;
        switch (e.type) {
            case "percept.normalized":
                node.summary = `“${P.percept_summary}”`;
                node.state = "done";
                break;
            case "memory.recall.completed":
                node.summary = P.summary;
                node.state = "done";
                node.durationMs = P.duration_ms;
                break;
            case "brain.route.decided":
                path = P.path;
                requestClass = P.request_class;
                node.summary = `${String(P.request_class).replace("_", " ")}, ${P.path} path (${Math.round(P.confidence * 100)}% sure). ${P.reason}.`;
                node.state = "done";
                node.durationMs = P.duration_ms;
                break;
            case "brain.route.escalated":
                path = "deliberate";
                node.summary = `Needs more thought: ${P.reason}`;
                node.state = "warn";
                node.label = "escalate";
                break;
            case "brain.plan.created":
                plannedSteps = (P.steps ?? []).map((s) => ({ id: s.id, goal: s.goal }));
                node.summary = `${plannedSteps.length} steps: ${plannedSteps.map((s) => s.goal).join("; ")}`;
                node.state = "done";
                for (const s of plannedSteps) {
                    if (!nodes.some((n) => n.events.some((x) => p(x).step_id === s.id && x.type === "brain.step.started"))) {
                        const ph = { key: `planned:${s.id}`, stage: "reason", label: `reason ${s.id}`, state: "pending",
                            startedTs: null, endedTs: null, durationMs: null, summary: s.goal, events: [], tools: [] };
                        nodes.push(ph);
                    }
                }
                break;
            case "brain.step.started":
                node.summary = P.goal;
                break;
            case "brain.step.completed":
                node.summary = P.summary;
                node.durationMs = P.duration_ms;
                node.state = node.state === "error" || node.state === "warn" ? node.state : P.outcome === "escalate" ? "warn" : "done";
                break;
            case "brain.waiting_for_user":
                node.state = "waiting";
                node.summary = P.question;
                break;
            case "brain.resumed":
                node.state = "active";
                break;
            case "brain.error":
                node.state = "warn";
                node.summary = P.message;
                break;
            case "brain.draft.created":
                node.summary = `Draft, ${P.length_chars} characters`;
                node.state = "done";
                break;
            case "brain.critique.completed":
                node.summary = P.summary;
                node.verdict = P.verdict;
                node.state = P.verdict === "accept" ? "done" : P.verdict === "revise" ? "warn" : "error";
                if (P.verdict === "revise")
                    pendingRevise = node;
                break;
            case "brain.commit":
                node.summary = P.final_preview ?? "";
                node.state = "done";
                outcome = "committed";
                totalMs = P.total_duration_ms;
                flags = P.flags ?? [];
                break;
            case "voice.shaping.completed":
                if (ttftMs === null && t0 !== null)
                    ttftMs = ms(e.ts) - t0;
                node.summary = P.summary;
                break;
            case "voice.delivered":
                node.state = "done";
                break;
            case "memory.write.episodic":
                node.summary = `Saved to episodic memory (salience ${P.salience})`;
                node.state = "done";
                break;
            case "percept.transcript.partial":
                node.summary = `Hearing: “${P.text}”`;
                break;
            case "percept.transcript.final":
                node.summary = `Heard “${P.text}” (${(Number(P.duration_ms) / 1000).toFixed(1)} s of speech)`;
                break;
            case "percept.turn.ended":
                node.state = "done";
                break;
            case "voice.engine.started":
                node.summary = `Speaking in ${P.voice_id} (${P.provider})`;
                break;
            case "voice.direction.created":
                node.summary = `Line ${Number(P.seq) + 1}: ${P.emotion}, ${P.pace}`;
                break;
            case "voice.engine.completed":
                node.state = "done";
                node.summary = `${P.summary}; first audio after ${fmtMs(P.first_audio_ms)}`;
                break;
            case "voice.bargein":
                node.state = "warn";
                node.summary = `Interrupted (${P.by ?? "barge-in"}), stopped in ${P.stop_latency_ms} ms`;
                break;
        }
        // ensure nodes in an earlier stage don't stay "active" once later work starts
        for (const n of nodes)
            if (n !== node && n.state === "active" && n.endedTs && n.stage !== "reason")
                n.state = "done";
    }
    if (evs.some((e) => e.type === "brain.cancelled"))
        outcome = "cancelled";
    else if (outcome !== "committed" && nodes.some((n) => n.state === "waiting"))
        outcome = "waiting";
    if (outcome === "committed")
        for (const n of nodes)
            if (n.state === "active")
                n.state = "done";
    // the express node often follows commit chronologically for fast path; keep chronological order
    return { requestId, percept, path, requestClass, outcome, totalMs, ttftMs, nodes, loops, flags };
}
export function fmtMs(v) {
    if (v === null || v === undefined || Number.isNaN(v))
        return "";
    if (v < 1000)
        return `${Math.round(v)} ms`;
    return `${(v / 1000).toFixed(v < 10000 ? 2 : 1)} s`;
}
