"""Save a complete pre-Astra source/config/controller snapshot without changing it."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from datetime import datetime
from urllib.request import build_opener, ProxyHandler
import winreg

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path(os.environ["APPDATA"]) / ".ledfx"


def main():
    destination = CONFIG / "backups" / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-astra")
    destination.mkdir(parents=True, exist_ok=False)
    for path in sorted(ROOT.joinpath("ledfx").rglob("*.py")):
        relative = path.relative_to(ROOT)
        target = destination / "source" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    for folder in ("scripts", "docs"):
        for path in (ROOT / folder).glob("*"):
            if path.is_file() and path.suffix in (".py", ".rst"):
                target = destination / "source" / folder / path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
    for name in ("pyproject.toml", "poetry.lock"):
        shutil.copy2(ROOT / name, destination / "source" / name)
    for path in CONFIG.iterdir():
        if path.is_file() and (path.suffix == ".json" or ".log" in path.name):
            target = destination / "config" / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
        command = winreg.QueryValueEx(key, "LedFx Erdtree")[0]
    (destination / "startup-entry.json").write_text(json.dumps({"name": "LedFx Erdtree", "command": command}, indent=2))
    for args, filename in ((["rev-parse", "HEAD"], "git-head.txt"), (["diff", "--binary"], "working-tree.patch")):
        data = subprocess.check_output(["git", *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        (destination / filename).write_bytes(data)
    opener = build_opener(ProxyHandler({}))
    observations = {}
    for remote, filename in (
        ("http://127.0.0.1:1234/api/config", "ledfx-live-config.json"),
        ("http://wled.local/json", "wled-state-info.json"),
        ("http://wled.local/json/cfg", "wled-config.json"),
        ("http://wled.local/ledmap.json", "wled-ledmap.json"),
        ("http://wled.local/presets.json", "wled-presets.json"),
    ):
        try:
            data = opener.open(remote, timeout=5).read()
            json.loads(data)  # Refuse HTML error pages.
            (destination / filename).write_bytes(data)
            observations[filename] = "saved"
        except Exception as exc:
            observations[filename] = type(exc).__name__
    manifest = {str(p.relative_to(destination)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in destination.rglob("*") if p.is_file()}
    (destination / "manifest.json").write_text(json.dumps({"files": manifest, "observations": observations}, indent=2))
    print(json.dumps({"backup": str(destination), "files": len(manifest), "wled": observations}, indent=2))


if __name__ == "__main__":
    main()
