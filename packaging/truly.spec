# PyInstaller recipe for Truly.exe (one file, console window, Truly icon).
#     pip install pyinstaller==6.16.0 pywebview==6.2.1
#     pyinstaller packaging/truly.spec --distpath dist --workpath build
# Bundles: the core and dashboard code, the brain prompts, the built dashboard (HTML/JS/CSS), the
# GPU-voice worker script (it runs as a separate process, so it ships as a .py file), the core
# persona (voice-contract.md), default config + living persona (written to the app folder on first run only),
# and the icon. Models, runtimes and data stay in the app folder (ADR-0009).
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
sys.path[:0] = [str(ROOT / "core"), str(ROOT / "observe"), str(ROOT / "packaging")]

# The whole standard library goes in: sherpa-onnx (runtime/pylib) is loaded from the app folder at run time,
# so PyInstaller can't see what it imports.
SKIP = {"tkinter", "_tkinter", "turtle", "turtledemo", "idlelib", "test", "lib2to3", "ensurepip", "venv",
        "antigravity", "this", "__phello__", "pydoc_data", "_pyrepl"}
hidden = []
for name in sorted(sys.stdlib_module_names):
    if name in SKIP or name.startswith("_test") or name.startswith("_xx"):
        continue
    try:
        mod = __import__(name)
    except Exception:
        continue
    hidden.append(name)
    if hasattr(mod, "__path__"):
        hidden += collect_submodules(name, filter=lambda n: not set(n.split(".")) & {"test", "tests", "idle_test"})
hidden += collect_submodules("jason") + collect_submodules("jason_observe")
hidden += ["truly_window", "truly_tray"]
# Truly's window (ADR-0019): pywebview on Windows' WebView2. pyinstaller-hooks-contrib's hooks bring its DLLs.
if sys.platform == "win32":
    hidden += collect_submodules("webview") + ["clr", "clr_loader", "pythonnet"]

J = ROOT / "core" / "jason"
datas = [
    (str(J / "l3_brain" / "prompts"), "jason/l3_brain/prompts"),
    (str(J / "voice" / "qwen_worker.py"), "jason/voice"),
    (str(ROOT / "observe" / "jason_observe" / "static"), "jason_observe/static"),
    (str(ROOT / "docs" / "02-layers" / "voice-contract.md"), "docs/02-layers"),
    (str(ROOT / "config" / "jason.toml"), "defaults/config"),
    (str(ROOT / "config" / "policy.toml"), "defaults/config"),
    (str(ROOT / "persona" / "living.md"), "defaults/persona"),
    (str(ROOT / "packaging" / "assets" / "truly.ico"), "assets"),
    (str(ROOT / "packaging" / "assets" / "truly-listening.ico"), "assets"),   # tray icon while the mic is on
]

a = Analysis(
    [str(ROOT / "packaging" / "truly_main.py")],
    pathex=[str(ROOT / "core"), str(ROOT / "observe"), str(ROOT / "packaging")],
    datas=datas,
    hiddenimports=hidden,
    excludes=sorted(SKIP - {"pydoc_data"}),
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Truly",
    icon=str(ROOT / "packaging" / "assets" / "truly.ico"),
    version=str(ROOT / "packaging" / "version_info.txt") if (ROOT / "packaging" / "version_info.txt").exists() else None,
    console=True,
    upx=False,
    debug=False,
    strip=False,
    runtime_tmpdir=None,
)
