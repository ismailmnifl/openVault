from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT_DIR / "server"
LOGS_DIR = ROOT_DIR / "logs"
MUTEX_NAME = "Global\\openVaultServerSingleInstance"


def acquire_single_instance() -> bool:
    if os.name != "nt":
        return True
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    last_err = ctypes.windll.kernel32.GetLastError()
    if not handle or last_err == 183:  # ERROR_ALREADY_EXISTS
        return False
    return True


def install_autostart() -> None:
    if os.name != "nt":
        print("Autostart shortcut helper is Windows-only.")
        return
    startup_dir = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    startup_dir.mkdir(parents=True, exist_ok=True)
    vbs_path = startup_dir / "openVault.vbs"
    pythonw = SERVER_DIR / ".venv" / "Scripts" / "pythonw.exe"
    launcher = SERVER_DIR / "service_launcher.py"
    vbs_content = (
        'Set WshShell = CreateObject("WScript.Shell")\n'
        f'WshShell.Run """{pythonw}"" ""{launcher}""", 0, False\n'
    )
    vbs_path.write_text(vbs_content, encoding="utf-8")
    print(f"Installed Windows Startup launcher at: {vbs_path}")


def remove_autostart() -> None:
    if os.name != "nt":
        return
    vbs_path = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "openVault.vbs"
    if vbs_path.exists():
        vbs_path.unlink()
        print("Removed Windows Startup launcher.")


def maybe_enable_tailscale_serve(port: int = 8420) -> None:
    if shutil.which("tailscale"):
        try:
            subprocess.run(["tailscale", "serve", "--bg", str(port)], capture_output=True, timeout=10)
        except Exception:
            pass


def run_supervisor(use_tailscale: bool = False) -> None:
    if not acquire_single_instance():
        print("openVault server is already running.")
        sys.exit(0)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOGS_DIR / "supervisor.log"
    if use_tailscale:
        maybe_enable_tailscale_serve()

    python_exe = str(SERVER_DIR / ".venv" / "Scripts" / "python.exe")
    if not Path(python_exe).exists():
        python_exe = sys.executable

    backoff = 2
    while True:
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Starting openVault server...\n")
            proc = subprocess.Popen(
                [python_exe, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8420"],
                cwd=str(SERVER_DIR),
                stdout=lf,
                stderr=lf,
            )
            code = proc.wait()
            lf.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Server exited with code {code}\n")

        if code == 0:
            break
        time.sleep(backoff)
        backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="openVault background service supervisor")
    parser.add_argument("--install-autostart", action="store_true")
    parser.add_argument("--remove-autostart", action="store_true")
    parser.add_argument("--tailscale", action="store_true")
    args = parser.parse_args()

    if args.install_autostart:
        install_autostart()
    elif args.remove_autostart:
        remove_autostart()
    else:
        run_supervisor(use_tailscale=args.tailscale)