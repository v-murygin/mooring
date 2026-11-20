"""The internal listener: reachable from the Docker network only, never routed
publicly. Stub; task P2 adds its routes."""
from fastapi import FastAPI

internal_app = FastAPI(debug=False, docs_url=None, redoc_url=None, openapi_url=None)
