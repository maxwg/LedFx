"""Consequential watchdog tests without opening windows or changing real processes."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from scripts import windows_startup as startup


def main():
    with TemporaryDirectory(prefix="ledfx-watchdog-") as directory:
        root = Path(directory)
        receipt = root / "windows-controller-status.json"
        receipt.write_text(json.dumps({"pid": 123}))
        os.utime(receipt, (1000, 1000))
        assert not startup.heartbeat_stale(receipt, 123, now=1089)
        assert startup.heartbeat_stale(receipt, 123, now=1091)
        assert startup.heartbeat_stale(receipt, 999, now=1001)
        receipt.write_text("bad JSON")
        assert startup.heartbeat_stale(receipt, 123, now=1001)
        settings = root / "windows-startup.json"
        settings.write_text(json.dumps({"python": "C:/test/python.exe"}))
        worker = SimpleNamespace(pid=123, terminate=Mock(), wait=Mock())
        with patch.object(startup, "CONFIG_DIR", root), patch.object(startup, "SETTINGS", settings), \
             patch.object(startup, "setup_logging"), patch.object(startup, "acquire_mutex", return_value=1):
            maintenance = root / "windows-maintenance.json"
            maintenance.write_text(json.dumps({"expires": 1100}))
            assert startup.maintenance_active(now=1000)
            assert not startup.maintenance_active(now=1100)
            assert not startup.maintenance_active(now=800)
            maintenance.unlink()

            # Dead controller is immediately replaced, with hidden output retained.
            with patch.object(startup, "controller_workers", return_value=[]), \
                 patch.object(startup.subprocess, "Popen", return_value=SimpleNamespace(pid=900)) as launch, \
                 patch.object(startup.time, "sleep", side_effect=StopIteration):
                try:
                    startup.watch()
                except StopIteration:
                    pass
                assert launch.call_count == 1
                assert launch.call_args.args[0][-1] == "--run"
                assert launch.call_args.kwargs["creationflags"] == startup.subprocess.CREATE_NO_WINDOW
                assert launch.call_args.kwargs["stderr"] == startup.subprocess.STDOUT

            # Stale receipt must persist for 45s before a worker is interrupted.
            with patch.object(startup, "controller_workers", return_value=[worker]), \
                 patch.object(startup.subprocess, "Popen", return_value=SimpleNamespace(pid=901)) as launch, \
                 patch.object(startup.time, "monotonic", side_effect=[0, 46]), \
                 patch.object(startup.time, "sleep", side_effect=[None, StopIteration]):
                try:
                    startup.watch()
                except StopIteration:
                    pass
                worker.terminate.assert_called_once()
                worker.wait.assert_called_once_with(10)
                launch.assert_called_once()
        print("PASS: dead/stalled controller recovery, resume grace, hidden launch, malformed heartbeat, bounded maintenance")


if __name__ == "__main__":
    main()
