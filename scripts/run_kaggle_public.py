#!/usr/bin/env python3
"""Run VoxCPM's Gradio UI in Kaggle and expose it with a Cloudflare Quick Tunnel.

This is intended for temporary testing only. The resulting URL is public to
anyone who has it unless CLOUDFLARE_ALLOWED_MAIL is set.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = int(os.environ.get("VOXCPM_PORT", "7860"))
DEVICE = os.environ.get("VOXCPM_DEVICE", "cuda")
APP_FILE = os.environ.get("VOXCPM_APP", "app.py")
APP_LOG = Path("/tmp/voxcpm-gradio.log")
TUNNEL_LOG = Path("/tmp/voxcpm-cloudflared.log")
URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def get_cloudflared() -> str:
    found = shutil.which("cloudflared")
    if found:
        return found

    binary = Path("/tmp/cloudflared")
    download_url = (
        "https://github.com/cloudflare/cloudflared/releases/latest/download/"
        "cloudflared-linux-amd64"
    )
    print("cloudflared not found; downloading the official Linux binary...", flush=True)
    urllib.request.urlretrieve(download_url, binary)
    binary.chmod(0o755)
    return str(binary)


def wait_for_app(timeout: int = 900) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=4) as response:
                if response.status < 500:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(2)
    return False


def tail(path: Path, lines: int = 30) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return "(log not available)"


def main() -> int:
    if not (ROOT / APP_FILE).is_file():
        print(f"App file not found: {ROOT / APP_FILE}", file=sys.stderr)
        return 2

    app_log_handle = APP_LOG.open("w")
    app = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / APP_FILE),
            "--host",
            "0.0.0.0",
            "--port",
            str(PORT),
            "--device",
            DEVICE,
        ],
        cwd=ROOT,
        stdout=app_log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    print(f"Starting VoxCPM app (PID {app.pid}) on port {PORT}...", flush=True)
    if not wait_for_app():
        print("VoxCPM did not become ready. Recent app log:", file=sys.stderr)
        print(tail(APP_LOG), file=sys.stderr)
        return 1

    try:
        cloudflared = get_cloudflared()
    except Exception as exc:
        print(f"Could not obtain cloudflared: {exc}", file=sys.stderr)
        return 1

    tunnel_args = [cloudflared, "tunnel", "--url", f"http://127.0.0.1:{PORT}"]
    allowed_mail = os.environ.get("CLOUDFLARE_ALLOWED_MAIL", "").strip()
    if allowed_mail:
        tunnel_args.extend(["--allowed-mail", allowed_mail])

    tunnel_log_handle = TUNNEL_LOG.open("w")
    tunnel = subprocess.Popen(
        tunnel_args,
        stdout=tunnel_log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    print("Starting temporary Cloudflare tunnel...", flush=True)

    deadline = time.monotonic() + 90
    public_url = None
    while time.monotonic() < deadline:
        if tunnel.poll() is not None:
            break
        match = URL_PATTERN.search(tail(TUNNEL_LOG, 100))
        if match:
            public_url = match.group(0)
            break
        time.sleep(1)

    if not public_url:
        print("Could not obtain a trycloudflare.com URL. Recent tunnel log:", file=sys.stderr)
        print(tail(TUNNEL_LOG), file=sys.stderr)
        print(f"App log: {APP_LOG}", file=sys.stderr)
        return 1

    print("\nVoxCPM public URL:", flush=True)
    print(public_url, flush=True)
    print("Keep this Kaggle session running. Stop the tunnel process to disable the URL.", flush=True)
    if not allowed_mail:
        print("WARNING: Anyone who has this URL can access the app and submit audio-generation requests.", flush=True)
    print(f"App log: {APP_LOG} | Tunnel log: {TUNNEL_LOG}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
