"""Run with: uvicorn app:app --reload"""

from folio.api import create_app

app = create_app()
