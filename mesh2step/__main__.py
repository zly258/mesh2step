"""Entrypoint for `python -m mesh2step` and frozen PyInstaller `Mesh2STEP.exe`."""

from __future__ import annotations

import multiprocessing
import sys


def _entry() -> int:
    multiprocessing.freeze_support()

    # Intercept isolated child worker invocations from frozen PyInstaller EXE
    if len(sys.argv) >= 2 and sys.argv[1] == "--safe-worker":
        from mesh2step.safe_worker import _main as worker_main
        return int(worker_main(sys.argv[2:]))

    from mesh2step.cli import main as cli_main

    # Double-clicking Mesh2STEP.exe with no args launches the Qt Fusion Desktop Workbench directly
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        return int(cli_main(["ui"]))

    return int(cli_main())


if __name__ == "__main__":
    raise SystemExit(_entry())
