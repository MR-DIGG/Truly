"""L0 Host (L0 §4): boots components in dependency order and owns shutdown.

Boot order:
  1. EgressGuard   (before anything can open a socket; ADR-0009)
  2. Config
  3. EventLog + EventBus
  4. ArtifactStore
  5. HardwareProbe
  6. Policy (L7 snapshot; Phase 1 loads and hashes it)
  7. HealthMonitor (disk + component heartbeat)
  8. Fake brain (Phase 1 only), in a background thread

Stops on Ctrl+C, on data/KILL (L7 sentinel kill switch), or on data/STOP (clean stop from the
launcher).
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
import tomllib
from pathlib import Path

from . import egress
from .artifacts import ArtifactStore
from .bus import EventBus
from .config import Config, load
from .eventlog import EventLog
from .hardware import probe
from .ids import monotonic_ms


class Host:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or load()
        self.components: list[str] = []
        self.stop_event = threading.Event()
        self.bus: EventBus | None = None
        self.brain_mode = "none"
        self.missing: list[str] = []
        self.artifacts: ArtifactStore | None = None
        self.hardware = None
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------------ boot
    def boot(self) -> "Host":
        t0 = monotonic_ms()
        pending_blocks: list[tuple[str, str]] = []

        def report(dest: str, caller: str) -> None:
            if self.bus is None:
                pending_blocks.append((dest, caller))
            else:
                self.bus.publish("runtime.egress.blocked",
                                 {"process": "jason-core", "destination": dest, "caller": caller}, level="warn")

        egress.install(report)
        self.components.append("EgressGuard")

        cfg = self.cfg
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        log = EventLog(cfg.eventlog_dir, rotate_bytes=cfg.eventlog_rotate_mb * 1024 * 1024)
        self.bus = EventBus(log, strict=cfg.strict_events)
        log.on_rotate = lambda old, new: self.bus.publish(
            "runtime.eventlog.rotated", {"old_path": old.name, "new_path": new.name})
        self.bus.publish("runtime.boot.started", {})
        for dest, caller in pending_blocks:
            report(dest, caller)
        self.components += ["EventLog", "EventBus"]
        self.bus.publish("runtime.config.loaded",
                         {"source_precedence": cfg.sources, "redacted_summary": cfg.redacted_summary()})
        self.components.append("ConfigLoader")

        self.artifacts = ArtifactStore(cfg.artifacts_dir)
        self.components.append("ArtifactStore")

        self.hardware = probe(cfg.root)
        hw = self.hardware
        self.bus.publish("runtime.hardware.profiled", {
            "profile": hw.profile, "gpu_vendor": hw.gpu_vendor, "gpu_name": hw.gpu_name,
            "vram_gb": hw.vram_gb, "ram_gb": hw.ram_gb, "disk_free_gb": hw.disk_free_gb,
            "compute_cap": hw.compute_cap, "min_cuda": hw.min_cuda, "driver": hw.driver, "notes": hw.notes})
        self.components.append("HardwareProbe")

        self._load_policy()

        for name in self.components:
            self.bus.publish("runtime.component.healthy", {"component": name})

        self._start_thread(self._health_loop, "HealthMonitor")
        self._boot_mind()

        dur = round(monotonic_ms() - t0, 1)
        self.bus.publish("runtime.boot.completed", {
            "components": self.components, "duration_ms": dur, "brain": self.brain_mode, "missing": self.missing,
            "summary": f"Booted {len(self.components)} components in {dur:.0f} ms (profile {hw.profile}, brain {self.brain_mode})"})
        return self

    # ------------------------------------------------------------ the mind (Phase 2)
    def _boot_mind(self) -> None:
        """L1–L5 + L7 and the model supervisor. Models load in the background; the dashboard shows progress."""
        from jason.channels import make_server
        from jason.l1_perception import Perception
        from jason.l2_memory import Memory
        from jason.l3_brain import Brain, Hub
        from jason.l4_action import Actions
        from jason.l4_action.reminders import Reminders
        from jason.l5_expression.persona import PersonaStore
        from jason.l7_governance import Governance, load_policy

        cfg = self.cfg
        from .models import ModelSupervisor
        self.supervisor = ModelSupervisor(cfg.root, lambda t, p, level="info": self.bus.publish(t, p, level=level),
                                          cfg.data_dir / "logs")
        installed = self.supervisor.load_installed()
        self.missing = [] if installed else self.supervisor.missing()
        self.gov = Governance(cfg.root, cfg.data_dir, load_policy(cfg.root))
        self.memory = Memory(cfg.data_dir / "memory.sqlite", self.bus)
        self.persona = PersonaStore(cfg.root, cfg.data_dir)
        self.hub = Hub()
        self.perception = Perception(self.bus)
        self.reminders = Reminders(cfg.data_dir / "reminders.json", on_fire=self._reminder_fired)
        from jason.connections import Connections
        from jason.l4_action.drives import DriveWatcher
        pol = self.gov.policy
        self.drives = DriveWatcher(lambda t, p, level="info": self.bus.publish(t, p, level=level),
                                   every_s=float(pol.get("drives", {}).get("check_every_s", 5)), on_added=self._drive_added)
        self.connections = Connections(cfg.root / "connections", cfg.data_dir / "connections.json",
                                       lambda t, p, level="info", **kw: self.bus.publish(t, p, level=level, **kw),
                                       policy=pol.get("connections", {}), on_found=self._connection_found,
                                       on_notice=self._connection_notice)
        self.actions = Actions(self.bus, self.gov, root=cfg.root, data_dir=cfg.data_dir, reminders=self.reminders,
                               artifacts=self.artifacts, drives=self.drives)
        self.actions.connections = self.connections
        self.brain = Brain(root=cfg.root, bus=self.bus, artifacts=self.artifacts, memory=self.memory, persona=self.persona,
                           gov=self.gov, actions=self.actions, models=self.supervisor, hub=self.hub)
        # ADR-0022: the memory keeper sums up conversations and notes facts with her own model, only when she's idle.
        self.memory.start_keeper(self.supervisor, idle=self.brain.is_idle)
        self.components += ["Perception", "Memory", "Brain", "Actions", "Governance", "PersonaStore", "Reminders",
                            "Drives", "Connections"]
        self.reminders.start()
        self.actions.services["namemap"].start()   # ADR-0030: the map of names, built in the background
        self.drives.start()
        self.connections.start()
        self.voice = self._boot_voice()
        if installed:
            self.brain_mode = "real"
            self._start_thread(self.supervisor.start_all, "ModelSupervisor")
        elif cfg.fake_brain:
            self.brain_mode = "fake"
            from jason.fake_brain.runner import run_forever
            self._start_thread(lambda: run_forever(self.bus, self.artifacts, self.stop_event,
                                                   cfg.fake_brain_interval_s), "FakeBrain")
        else:
            self.brain_mode = "none"
        self.channel = make_server(cfg.observe_host, cfg.channel_port, perception=self.perception, brain=self.brain,
                                   hub=self.hub, memory=self.memory, status_fn=self.status, actions=self.actions,
                                   gov=self.gov, reminders=self.reminders, voice=self.voice,
                                   drives=self.drives, connections=self.connections,
                                   dashboard_port=cfg.observe_port)
        self._start_thread(lambda: self.channel.serve_forever(poll_interval=0.25), "ChatChannel")

    def _boot_voice(self):
        """ADR-0012: voice loads in the background; the dashboard shows its state. Never blocks the brain."""
        from types import SimpleNamespace

        from jason.voice import VoiceRuntime
        from jason.voice.design import Designer
        from jason.voice.live import VoiceOut
        if not self.cfg.voice_enabled:
            return None
        rt = VoiceRuntime(self.cfg.root, self.cfg.data_dir,
                          publish=lambda t, p, level="info": self.bus.publish(t, p, level=level))
        from jason.voice.control import VoiceControl
        out = VoiceOut(rt, self.bus, self.hub, persona=self.persona)
        ctl = VoiceControl(rt, self.bus, self.hub)
        self.brain.voice_ctl = ctl
        rt.start()
        out.start()
        self.components.append("Voice")
        # ADR-0023: listening on the PC's own mic in the background, and the last minutes of sound kept to transcribe
        from jason.voice.listening import LiveListening

        from .appsettings import AppSettings
        settings = AppSettings(self.cfg.data_dir / "app-settings.json")
        live = LiveListening(rt, out, self.perception, self.brain, self.bus, settings=settings,
                             keep_minutes=self.cfg.live_keep_minutes,
                             notify=lambda text: self._say("notice", text, source="listening"))
        self.actions.services["live"] = live
        live.resume()
        self.components.append("LiveListening")
        return SimpleNamespace(rt=rt, out=out, ctl=ctl, designer=Designer(rt, ctl), live=live, settings=settings)

    def _reminder_fired(self, r: dict) -> None:
        """ADR-0011 §5: an event for the trace, and a message in the chat (the dashboard shows a notification)."""
        from datetime import datetime
        due = datetime.fromtimestamp(r["due"]).strftime("%Y-%m-%d %H:%M")
        self.bus.publish("clock.reminder.fired", {"reminder_id": r["id"], "text": r["text"], "due_at": due,
                                                  "missed": bool(r.get("missed"))}, thread_id="main")
        late = f" (this was due at {due[11:]}; I was off then)" if r.get("missed") else ""
        self.hub.send("main", {"type": "reminder", "reminder_id": r["id"], "text": f"Reminder: {r['text']}{late}"})
        self.memory.add_turn("main", "reminder-" + r["id"], "jason", f"Reminder: {r['text']}{late}")

    def _say(self, kind: str, text: str, **extra) -> None:
        """Truly tells Ian something unprompted: the chat (and a dashboard notification), and her memory."""
        from jason.l0_runtime.ids import ulid
        self.hub.send("main", {"type": kind, "text": text, **extra})
        self.memory.add_turn("main", f"{kind}-{ulid()}", "jason", text)

    def _drive_added(self, d: dict) -> None:
        """ADR-0017 §4: a drive was plugged in. She says so, and that she'll ask before looking in it."""
        name = f"{d['path']} ({d['label']})" if d.get("label") else d["path"]
        level, _ = self.gov.places.level_of(d["path"])
        if d["kind"] == "network":
            tail = "It's a network drive, so I won't touch it (I stay offline)."
        elif level in ("look", "change"):
            tail = "You've already let me use it."
        else:
            tail = "I won't look in it unless you say so."
        self._say("notice", f"A drive was plugged in: {name}. {tail}", source="drives")

    def _connection_found(self, c) -> None:
        """ADR-0018: an app's connection file appeared (or changed). It stays off until Ian turns it on."""
        what = "changed its connection" if c.state == "changed" else "wants to connect to me"
        self._say("notice", f"{c.name} {what}. It's off until you turn it on in the Tools tab.", source="connections")

    def _connection_notice(self, c, name: str, message: str) -> None:
        self._say("notice", f"{c.name}: {message}", source=c.id)

    def status(self) -> dict:
        return {"brain": self.brain_mode, "missing": self.missing, "models": dict(self.supervisor.status),
                "voice": self.voice.rt.status() if self.voice else {"state": "off"},
                "live": self.voice.live.status() if self.voice else {"on": False, "state": "off"},
                "busy": self.brain.busy, "queued": self.brain.queue.qsize(), "persona_version": self.persona.version,
                "profile": self.hardware.profile if self.hardware else None}

    def _load_policy(self) -> None:
        path = self.cfg.root / "config" / "policy.toml"
        raw = path.read_bytes() if path.exists() else b""
        version = 0
        if raw:
            version = int(tomllib.loads(raw.decode("utf-8")).get("version", 0))
        self.bus.publish("policy.loaded", {"version": version, "hash": "sha256:" + hashlib.sha256(raw).hexdigest()})
        self.components.append("Policy")

    def _start_thread(self, fn, name: str) -> None:
        t = threading.Thread(target=fn, name=name, daemon=True)
        t.start()
        self._threads.append(t)
        self.components.append(name)

    # --------------------------------------------------------------- health
    def _health_loop(self) -> None:
        import shutil
        warned = False
        while not self.stop_event.wait(30.0):
            free_gb = shutil.disk_usage(self.cfg.root).free / (1024 ** 3)
            if free_gb < self.cfg.disk_low_gb and not warned:
                self.bus.publish("runtime.disk.low", {"free_gb": round(free_gb, 1),
                                                      "threshold_gb": self.cfg.disk_low_gb}, level="warn")
                warned = True
            elif free_gb >= self.cfg.disk_low_gb:
                warned = False
            for name in ("EventBus", "HealthMonitor"):
                self.bus.publish("runtime.component.healthy", {"component": name}, level="debug")

    # ------------------------------------------------------------------ run
    def run_until_stopped(self) -> None:
        kill = self.cfg.data_dir / "KILL"
        stop = self.cfg.data_dir / "STOP"
        for f in (kill, stop):
            if f.exists():
                f.unlink()
        reason = "stopped"
        try:
            while not self.stop_event.wait(0.25):
                if kill.exists():
                    self.brain.cancel_current()
                    self.bus.publish("policy.kill.triggered", {"by": "sentinel", "actor": "file data/KILL"}, level="warn")
                    reason = "kill switch (sentinel)"
                    break
                if stop.exists():
                    reason = "stop requested by launcher"
                    break
        except KeyboardInterrupt:
            reason = "Ctrl+C"
        self.shutdown(reason)

    def shutdown(self, reason: str) -> None:
        self.bus.publish("runtime.shutdown.started", {"reason": reason})
        self.stop_event.set()
        if getattr(self, "reminders", None):
            self.reminders.stop()
        if getattr(self, "drives", None):
            self.drives.stop()
            self.actions.services["namemap"].stop()
        if getattr(self, "connections", None):
            self.connections.stop()      # closes the apps she started in the background (ADR-0020)
        if getattr(self, "voice", None):
            self.voice.live.stop()
            self.voice.out.stop()
        if getattr(self, "brain", None):
            self.brain.stop()
        if getattr(self, "channel", None):
            self.channel.shutdown()
        if getattr(self, "supervisor", None):
            self.supervisor.stop()
        for t in self._threads:
            t.join(timeout=3.0)
        self.bus.publish("runtime.shutdown.completed", {"summary": f"Shut down cleanly ({reason})"})
        self.bus.log.close()
        for f in ("STOP",):
            p = self.cfg.data_dir / f
            if p.exists():
                p.unlink()


def main() -> None:
    os.environ.setdefault("PYTHONUTF8", "1")
    host = Host().boot()
    print(f"Truly core running — profile {host.hardware.profile}, events -> {host.cfg.eventlog_dir}")
    host.run_until_stopped()
