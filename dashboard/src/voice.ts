// Voice in the dashboard (ADR-0012): microphone → Truly's core, Truly's voice → speakers.
// The browser does the audio I/O because it gives us echo cancellation for free, which is what makes
// hands-free mode usable without headphones. Everything stays on 127.0.0.1.

export type VoiceMode = "ptt" | "open";
export type SpeakMode = "voice" | "all" | "off";
export interface VoiceState {
  server: string;            // loading | ready | unavailable | off | unreachable
  reason: string;
  connected: boolean;
  micOn: boolean;            // permission granted and stream open
  talking: boolean;          // push-to-talk held
  hearing: boolean;          // server says a turn is in progress
  speaking: boolean;         // audio playing
  mode: VoiceMode;
  speak: SpeakMode;
  listenFor: "all" | "name";
  partial: string;
  caption: string;           // the sentence Jason is saying
  note: string;              // last notice (dropped turn etc.)
  micError: string;
}

const CAPTURE_WORKLET = `
class JasonCapture extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0] && inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true; }
}
registerProcessor("jason-capture", JasonCapture);`;

export class Voice {
  state: VoiceState = { server: "loading", reason: "", connected: false, micOn: false, talking: false, hearing: false,
    speaking: false, mode: "ptt", speak: "voice", listenFor: "all", partial: "", caption: "", note: "", micError: "" };
  private ws: WebSocket | null = null;
  private url: string;
  private onChange: () => void;
  private capCtx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private sendBuf: number[] = [];
  private streaming = false;
  private playCtx: AudioContext | null = null;
  private nextT = 0;
  private sources: { src: AudioBufferSourceNode; rid: string; ms: number }[] = [];
  private pendingSay: { rid: string; text: string }[] = [];
  private played = new Map<string, number>();
  private releaseTimer = 0;

  constructor(channel: string, onChange: () => void) {
    this.url = channel.replace(/^http/, "ws") + "/v1/voice";
    this.onChange = onChange;
    try {
      const saved = JSON.parse(localStorage.getItem("jason.voice") || "{}");
      if (saved.mode === "open" || saved.mode === "ptt") this.state.mode = saved.mode;
      if (["voice", "all", "off"].includes(saved.speak)) this.state.speak = saved.speak;
      if (saved.listenFor === "name" || saved.listenFor === "all") this.state.listenFor = saved.listenFor;
    } catch { /* storage unavailable: defaults */ }
    if (this.state.mode === "open") this.state.mode = "ptt";  // hands-free needs a click each visit (mic permission)
  }

  private save(): void {
    try { localStorage.setItem("jason.voice", JSON.stringify({ mode: this.state.mode, speak: this.state.speak, listenFor: this.state.listenFor })); } catch { /* */ }
  }

  setServer(s: { state?: string; reason?: string } | undefined): void {
    const st = s?.state ?? "unreachable";
    if (st !== this.state.server || (s?.reason ?? "") !== this.state.reason) {
      this.state.server = st; this.state.reason = s?.reason ?? "";
      if (st === "ready" && !this.ws) this.connect();
      this.onChange();
    }
  }

  // ------------------------------------------------------------ connection
  connect(): void {
    if (this.ws) return;
    const ws = new WebSocket(this.url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => { this.state.connected = true; this.sendSettings(); this.onChange(); };
    ws.onclose = () => {
      this.ws = null; this.state.connected = false; this.state.hearing = false; this.stopPlayback(false);
      this.onChange();
      if (this.state.server === "ready") setTimeout(() => this.connect(), 2000);
    };
    ws.onmessage = (m) => (typeof m.data === "string" ? this.onText(JSON.parse(m.data)) : this.onAudio(m.data as ArrayBuffer));
  }

  private send(obj: unknown): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(obj));
  }

  private sendSettings(): void {
    this.send({ type: "settings", mode: this.state.mode, speak: this.state.speak, listen_for: this.state.listenFor });
  }

  private onText(m: any): void {
    const s = this.state;
    switch (m.type) {
      case "listening": s.hearing = true; s.partial = ""; s.note = ""; break;
      case "partial": s.partial = m.text; break;
      case "final": s.hearing = false; s.partial = ""; break;
      case "dropped": s.hearing = false; s.partial = ""; s.note = m.reason === "not addressed to Truly" ? `Ignored (no "Truly"): “${m.text}”` : m.reason; break;
      case "say": this.pendingSay.push({ rid: m.request_id, text: m.text }); break;
      case "stop": this.stopPlayback(false); break;
      case "heard": s.note = "Heard \"Truly\". Listening…"; break;
      case "hushed": s.hearing = false; s.partial = ""; s.note = "Gone quiet."; break;
    }
    this.onChange();
  }

  // ------------------------------------------------------------ playback
  private ensurePlay(): AudioContext {
    if (!this.playCtx) this.playCtx = new AudioContext();
    if (this.playCtx.state === "suspended") this.playCtx.resume();
    return this.playCtx;
  }

  /** Call from any click: browsers only allow audio after the user has interacted with the page. */
  unlock(): void { try { this.ensurePlay(); } catch { /* */ } }

  private onAudio(buf: ArrayBuffer): void {
    const head = new DataView(buf, 0, 12);
    const rate = head.getUint32(4, true);
    const samples = new Float32Array(buf.slice(12));
    const meta = this.pendingSay.shift() ?? { rid: "", text: "" };
    const ctx = this.ensurePlay();
    const ab = ctx.createBuffer(1, samples.length, rate);
    ab.copyToChannel(samples, 0);
    const src = ctx.createBufferSource();
    src.buffer = ab;
    src.connect(ctx.destination);
    const at = Math.max(ctx.currentTime + 0.04, this.nextT);
    src.start(at);
    this.nextT = at + ab.duration;
    const item = { src, rid: meta.rid, ms: ab.duration * 1000 };
    this.sources.push(item);
    setTimeout(() => { if (this.sources.includes(item)) { this.state.caption = meta.text; this.onChange(); } }, Math.max(0, (at - ctx.currentTime) * 1000));
    src.onended = () => {
      const i = this.sources.indexOf(item);
      if (i >= 0) {
        this.sources.splice(i, 1);
        const total = (this.played.get(item.rid) ?? 0) + item.ms;
        this.played.set(item.rid, total);
        this.send({ type: "played", request_id: item.rid, ms: Math.round(total) });
      }
      if (!this.sources.length) { this.state.speaking = false; this.state.caption = ""; }
      this.onChange();
    };
    this.state.speaking = true;
    this.onChange();
  }

  stopPlayback(tellServer = true): void {
    for (const s of this.sources) { try { s.src.onended = null; s.src.stop(); } catch { /* already stopped */ } }
    this.sources = [];
    this.pendingSay = [];
    this.nextT = 0;
    this.state.speaking = false;
    this.state.caption = "";
    if (tellServer) this.send({ type: "stop" });
    this.onChange();
  }

  // ------------------------------------------------------------ microphone
  async enableMic(): Promise<boolean> {
    if (this.state.micOn) return true;
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true,
        autoGainControl: true, channelCount: 1 } });
      this.capCtx = new AudioContext({ sampleRate: 16000 });
      const url = URL.createObjectURL(new Blob([CAPTURE_WORKLET], { type: "text/javascript" }));
      await this.capCtx.audioWorklet.addModule(url);
      const node = new AudioWorkletNode(this.capCtx, "jason-capture");
      node.port.onmessage = (e) => this.onMic(e.data as Float32Array);
      this.capCtx.createMediaStreamSource(this.stream).connect(node);
      this.state.micOn = true; this.state.micError = "";
    } catch (e: any) {
      this.state.micError = e?.name === "NotAllowedError" ? "Microphone access was blocked. Allow it in the address bar and try again."
        : `Couldn't open the microphone (${e?.message ?? e}).`;
    }
    this.onChange();
    return this.state.micOn;
  }

  private onMic(f: Float32Array): void {
    if (!this.streaming || this.ws?.readyState !== WebSocket.OPEN) return;
    for (let i = 0; i < f.length; i++) this.sendBuf.push(f[i]);
    if (this.sendBuf.length >= 1600) {                 // 100 ms per message
      const out = new Int16Array(this.sendBuf.length);
      for (let i = 0; i < out.length; i++) out[i] = Math.max(-32768, Math.min(32767, Math.round(this.sendBuf[i] * 32767)));
      this.sendBuf = [];
      this.ws.send(out.buffer);
    }
  }

  async pressTalk(): Promise<void> {
    this.unlock();
    if (this.state.talking || this.state.server !== "ready") return;
    if (!(await this.enableMic())) return;
    clearTimeout(this.releaseTimer);
    if (this.state.speaking) this.stopPlayback(false);
    this.state.talking = true;
    this.state.note = "";
    this.send({ type: "ptt", down: true });
    this.streaming = true;
    this.onChange();
  }

  releaseTalk(): void {
    if (!this.state.talking) return;
    this.state.talking = false;
    this.onChange();
    // keep sending a moment longer so the last word isn't clipped
    this.releaseTimer = window.setTimeout(() => {
      if (this.state.mode !== "open") this.streaming = false;
      this.send({ type: "ptt", down: false });
    }, 250);
  }

  async setMode(mode: VoiceMode): Promise<void> {
    this.unlock();
    if (mode === "open" && !(await this.enableMic())) return;
    this.state.mode = mode;
    this.streaming = mode === "open";
    this.sendSettings(); this.save(); this.onChange();
  }

  setSpeak(speak: SpeakMode): void {
    this.unlock();
    this.state.speak = speak;
    if (speak === "off") this.stopPlayback();
    this.sendSettings(); this.save(); this.onChange();
  }

  setListenFor(v: "all" | "name"): void {
    this.state.listenFor = v; this.sendSettings(); this.save(); this.onChange();
  }
}
