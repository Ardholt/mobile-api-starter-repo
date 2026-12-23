"""Start the app with uvicorn on a free local port, fetch /openapi.json from it and write openapi.json.

Usage (from the repo root): python scripts/export_openapi.py [OUT_PATH]
"""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main(out: Path) -> None:
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning"],
        cwd=ROOT,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                if httpx.get(f"{base}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            raise SystemExit("server did not start")
        spec = httpx.get(f"{base}/openapi.json", timeout=5).json()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    out.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    ops = sum(len(m) for m in spec["paths"].values())
    print(f"wrote {out.name}: {len(spec['paths'])} paths, {ops} operations")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "openapi.json")
