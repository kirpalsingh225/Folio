"""Modal web deployment. Run with the separately installed Modal SDK."""

from pathlib import Path

import modal

ROOT = Path(__file__).parent
app = modal.App("folio")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install_from_requirements(str(ROOT / "requirements.txt"))
    .add_local_dir(str(ROOT / "folio"), "/root/folio", ignore=["**/__pycache__/**", "**/*.pyc"])
)


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("folio-web"), modal.Secret.from_name("folio-grafana")],
    cpu=(1.0, 1.0),
    memory=(1024, 1024),
    min_containers=0,
    max_containers=1,
    scaledown_window=60,
    timeout=180,
)
@modal.concurrent(max_inputs=8)
@modal.asgi_app()
def web():
    from folio.hosting import modal_settings
    from folio.api import create_app

    return create_app(modal_settings())
