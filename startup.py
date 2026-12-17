"""Manage automatic background startup on Windows.

    python startup.py install   (run at login + start now)
    python startup.py restart   (stop old copy + start now)
    python startup.py stop      (stop running copy)
    python startup.py remove    (disable auto-start + stop)
"""
import json
import os
import subprocess
import sys
import time
import winreg

APP_NAME = "iLearnU_Task_Bot"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BOT_SCRIPT = os.path.join(SCRIPT_DIR, "bot.py")


def open_run_key(access: int):
    try:
        return winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)
    except OSError:
        return winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)


def stop_running_bot() -> list[int]:
    """Stop any background python/pythonw process running bot.py in this folder."""
    norm_dir = os.path.normcase(SCRIPT_DIR)
    ps_cmd = (
        "Get-CimInstance Win32_Process "
        "-Filter \"Name = 'python.exe' OR Name = 'pythonw.exe'\" | "
        "Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return []

    if not out:
        return []

    procs = json.loads(out)
    if isinstance(procs, dict):
        procs = [procs]

    killed: list[int] = []
    for p in procs:
        pid = p.get("ProcessId")
        cmd = os.path.normcase(p.get("CommandLine") or "")
        if not pid or pid == os.getpid():
            continue
        if "bot.py" in cmd and (norm_dir in cmd or os.path.basename(norm_dir) in cmd):
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            killed.append(pid)

    if killed:
        time.sleep(0.5)
    return killed


def get_pythonw() -> str:
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return pythonw if os.path.exists(pythonw) else sys.executable


def main() -> None:
    if sys.platform != "win32":
        sys.exit("Auto-start script is for Windows only.")

    action = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    if action not in ("install", "restart", "stop", "remove"):
        sys.exit("Usage: python startup.py <install|restart|stop|remove>")

    if not os.path.exists(BOT_SCRIPT):
        sys.exit(f"Could not find bot.py in {SCRIPT_DIR}")

    if action == "stop":
        killed = stop_running_bot()
        print(f"Stopped bot process(es): {killed}" if killed else "Bot is not running.")
        return

    if action == "remove":
        with open_run_key(winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        killed = stop_running_bot()
        extra = f" Stopped process(es): {killed}." if killed else ""
        print(f"Auto-start removed.{extra}")
        return

    killed = stop_running_bot()
    pythonw = get_pythonw()

    if action == "install":
        with open_run_key(winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{pythonw}" "{BOT_SCRIPT}"')

    log_path = os.path.join(SCRIPT_DIR, "bot.log")
    with open(log_path, "a", encoding="utf-8") as log_file:
        subprocess.Popen(
            [pythonw, BOT_SCRIPT],
            cwd=SCRIPT_DIR,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )

    note = f" (stopped old process: {killed})" if killed else ""
    if action == "install":
        print(f"Done! The bot is now running in the background{note} and will auto-start at login.")
    else:
        print(f"Restarted the bot in the background{note}.")


if __name__ == "__main__":
    main()