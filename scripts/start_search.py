"""Start optional local SearXNG. Default DDGS search does not need this service."""

import secrets
import shutil
import subprocess
from pathlib import Path


def main():
    docker = shutil.which("docker")
    if not docker:
        raise SystemExit(
            "Docker is not installed. Folio's default SEARCH_PROVIDER=ddgs works without it. Install Docker Desktop only if you want optional SearXNG."
        )
    root = Path(__file__).resolve().parents[1]
    config = root / ".data" / "searxng" / "settings.yml"
    config.parent.mkdir(parents=True, exist_ok=True)
    if not config.exists():
        config.write_text(
            "use_default_settings: true\nsearch:\n  formats: [html, json]\nserver:\n"
            f"  secret_key: '{secrets.token_hex(32)}'\n"
            "  limiter: false\n  public_instance: false\n  bind_address: '0.0.0.0'\n  port: 8080\n"
            "outgoing:\n  request_timeout: 8.0\n",
            encoding="utf-8",
        )
    subprocess.run([docker, "compose", "-f", str(root / "compose.research.yml"), "up", "-d"], cwd=root, check=True)
    print("SearXNG: http://127.0.0.1:8888. Set SEARCH_PROVIDER=searxng in .env and restart Folio.")


if __name__ == "__main__":
    main()
