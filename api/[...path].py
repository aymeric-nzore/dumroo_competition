"""Vercel Python entrypoint exposing the FastAPI app below /api."""

from fastapi import FastAPI

from src.api.main import app as clinical_app

app = FastAPI(title="Dumroo Clinical Platform API")
app.mount("/api", clinical_app)
