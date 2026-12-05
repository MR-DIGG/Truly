"""L0 ConfigLoader (L0 §4): defaults → config/jason.toml → environment (JASON_*).

Every path is resolved inside the project folder (ADR-0009 §2). A path that would escape the
folder is a config error.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# The app folder. Truly.exe sets JASON_ROOT to the folder it sits in (its own code is unpacked to a temp
# folder, so __file__ would point there); running from source, it's three levels above this file.
PROJECT_ROOT = (Path(os.environ["JASON_ROOT"]).resolve() if os.environ.get("JASON_ROOT")
                else Path(__file__).resolve().parents[3])


@dataclass
class Config:
    root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    observe_host: str = "127.0.0.1"
    observe_port: int = 7341
    channel_port: int = 7342
    eventlog_rotate_mb: int = 256
    strict_events: bool = False
    fake_brain: bool = True
    fake_brain_interval_s: float = 4.0
    voice_enabled: bool = True
    live_keep_minutes: float = 10.0     # ADR-0023: minutes of mic sound kept in memory while live listening is on
    data_cap_gb: float = 10.0
    disk_low_gb: float = 15.0
    sources: list[str] = field(default_factory=lambda: ["defaults"])

    @property
    def eventlog_dir(self) -> Path:
        return self.data_dir / "eventlog"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def observe_db(self) -> Path:
        return self.data_dir / "observe.sqlite"

    def redacted_summary(self) -> dict:
        return {"observe": f"{self.observe_host}:{self.observe_port}", "fake_brain": self.fake_brain,
                "strict_events": self.strict_events, "data_dir": str(self.data_dir.relative_to(self.root))}


class ConfigError(ValueError):
    pass


def _inside_root(root: Path, value: str) -> Path:
    p = (root / value).resolve()
    if root.resolve() not in (p, *p.parents):
        raise ConfigError(f"path {value!r} resolves outside the project folder (ADR-0009)")
    return p


def load(root: Path | None = None) -> Config:
    cfg = Config()
    if root is not None:
        cfg.root = Path(root)
        cfg.data_dir = cfg.root / "data"
    path = cfg.root / "config" / "jason.toml"
    if path.exists():
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        cfg.sources.append("config/jason.toml")
        rt = data.get("runtime", {})
        ob = data.get("observe", {})
        fb = data.get("fake_brain", {})
        if "data_dir" in rt:
            cfg.data_dir = _inside_root(cfg.root, rt["data_dir"])
        cfg.eventlog_rotate_mb = int(rt.get("eventlog_rotate_mb", cfg.eventlog_rotate_mb))
        cfg.strict_events = bool(rt.get("strict_events", cfg.strict_events))
        cfg.data_cap_gb = float(rt.get("data_cap_gb", cfg.data_cap_gb))
        cfg.disk_low_gb = float(rt.get("disk_low_gb", cfg.disk_low_gb))
        cfg.observe_host = str(ob.get("host", cfg.observe_host))
        cfg.observe_port = int(ob.get("port", cfg.observe_port))
        cfg.channel_port = int(data.get("channel", {}).get("port", cfg.channel_port))
        cfg.fake_brain = bool(fb.get("enabled", cfg.fake_brain))
        cfg.fake_brain_interval_s = float(fb.get("interval_s", cfg.fake_brain_interval_s))
        cfg.voice_enabled = bool(data.get("voice", {}).get("enabled", cfg.voice_enabled))
        try:
            cfg.live_keep_minutes = max(0.5, min(60.0, float(data.get("live", {}).get("keep_minutes",
                                                                                       cfg.live_keep_minutes))))
        except (TypeError, ValueError):
            pass
    env = os.environ
    if "JASON_OBSERVE_PORT" in env:
        cfg.observe_port = int(env["JASON_OBSERVE_PORT"])
        cfg.sources.append("env")
    if env.get("JASON_STRICT_EVENTS") in ("1", "true"):
        cfg.strict_events = True
        cfg.sources.append("env")
    if cfg.observe_host not in ("127.0.0.1", "localhost", "::1"):
        raise ConfigError("observe.host must be loopback (ADR-0009: dashboard is local-only)")
    return cfg
