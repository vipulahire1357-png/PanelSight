"""Windows LAN launcher. Run through Start PanelSight LAN.bat."""
import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
PORT = 8000


def usable_addresses(values):
    addresses = set()
    for value in values:
        try:
            address = ipaddress.IPv4Address(value.strip())
        except ValueError:
            continue
        if not (address.is_loopback or address.is_unspecified or address.is_multicast
                or address.is_reserved):
            addresses.add(address)
    return [str(address) for address in sorted(addresses)]


def network_addresses():
    # Connected Windows interfaces include Wi-Fi, Ethernet and mobile hotspots.
    command = (
        "$ErrorActionPreference='Stop'; "
        "$connected = @(Get-NetIPInterface -AddressFamily IPv4 | "
        "Where-Object ConnectionState -eq 'Connected' | Select-Object -ExpandProperty InterfaceIndex); "
        "Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | "
        "Where-Object { $_.InterfaceIndex -in $connected -and -not $_.SkipAsSource } | "
        "Select-Object -ExpandProperty IPAddress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=20, check=True,
        )
        return usable_addresses(result.stdout.splitlines())
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Cannot enumerate connected Windows interfaces. Check that "
                           "PowerShell and the NetTCPIP module are available.") from exc


def check_port():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if os.name == "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("0.0.0.0", PORT))
    except OSError as exc:
        raise RuntimeError(f"Port {PORT} cannot be bound. Check for another listener with "
                           f"'netstat -ano | findstr :{PORT}' and close the conflicting "
                           "application if appropriate.") from exc


def validate_runtime(env):
    db = Path(env.get("PANEL_DB_PATH", ROOT / "db.sqlite3"))
    if not db.is_file():
        raise RuntimeError(f"Database not found: {db}. Restore or configure the existing "
                           "database before starting. No database was created.")
    for args in (["check"], ["migrate", "--check"]):
        result = subprocess.run([sys.executable, "manage.py", *args], cwd=ROOT, env=env)
        if result.returncode:
            raise RuntimeError("Django validation failed. Resolve the error above before "
                               "starting. The launcher does not run migrations.")


def wait_until_ready(process):
    # A static file verifies HTTP and static serving without invoking application
    # views, which can resume queued work.
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("The server exited during startup. Check its output above.")
        try:
            with opener.open(f"http://127.0.0.1:{PORT}/static/webapp/js/crop.js", timeout=1) as response:
                if response.status == 200 and process.poll() is None:
                    return
        except (OSError, URLError):
            pass
        time.sleep(0.25)
    raise RuntimeError("The server did not respond within 30 seconds. Check the output above.")


def main():
    os.chdir(ROOT)
    load_dotenv(ROOT / ".env", override=False)
    addresses = network_addresses()
    if not addresses:
        raise RuntimeError("No connected IPv4 address was found. Connect to Wi-Fi, "
                           "Ethernet or a hotspot and try again.")
    env = os.environ.copy()
    hosts = [h.strip() for h in env.get(
        "PANEL_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver"
    ).split(",") if h.strip()]
    if "*" in hosts:
        raise RuntimeError("Remove the wildcard from PANEL_ALLOWED_HOSTS before LAN startup.")
    env["PANEL_ALLOWED_HOSTS"] = ",".join(dict.fromkeys([*hosts, "localhost", "127.0.0.1", *addresses]))
    env["PANEL_LAN_MODE"] = "1"
    check_port()
    validate_runtime(env)
    if not env.get("ABBY_API_KEY", "").strip():
        print("WARNING: ABBY_API_KEY is not set. Live inference requires ABBY configuration.", flush=True)
    print("Starting PanelSight on the trusted LAN. This prototype has no login or role restrictions.",
          flush=True)
    process = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", f"0.0.0.0:{PORT}", "--noreload", "--insecure"],
        cwd=ROOT, env=env,
    )
    try:
        wait_until_ready(process)
        print("\n========================================\n           ABB PanelSight\n========================================")
        print(f"Server Status : RUNNING\n\nLocal URL:\nhttp://localhost:{PORT}\n\nLAN URLs:")
        for address in addresses:
            print(f"http://{address}:{PORT}")
        print("Open a reachable LAN URL on your tablet. Use only on a trusted network.")
        print("Press Ctrl+C to stop.\n========================================", flush=True)
        return process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nPanelSight stopped.")
    except (RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
