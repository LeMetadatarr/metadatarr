# SPDX-License-Identifier: Apache-2.0
"""FastAPI app factory + uvicorn entry point."""
from __future__ import annotations

import logging
from pathlib import Path

LOG = logging.getLogger("metadatarr.server.app")


def _require_fastapi():
    try:
        import fastapi  # noqa: F401
        import jinja2  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError as e:
        raise RuntimeError(
            "fastapi + uvicorn + jinja2 are required for the server — "
            "install with `pip install metadatarr[server]`"
        ) from e


def create_app(config=None):
    """Build the metadatarr FastAPI app: JSON API + WebUI + static assets.

    *config* is a :class:`~metadatarr.server.config.ServerConfig`; when
    omitted it is read from the ``METADATARR_*`` environment variables.
    """
    _require_fastapi()
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles
    from fastapi.templating import Jinja2Templates

    from metadatarr.server.config import ServerConfig
    from metadatarr.server.routes import register_routes
    from metadatarr.server.security import (
        UPLOAD_OVERHEAD_ALLOWANCE,
        BodyCapMiddleware,
        install_access_control,
    )
    from metadatarr.server.web import register_web
    from metadatarr.version import __version__

    if config is None:
        config = ServerConfig.from_env()

    here = Path(__file__).parent
    static_dir = here / "static"
    templates_dir = here / "templates"

    app = FastAPI(
        title="metadatarr",
        description="Cross-source media metadata resolver — HTTP surface.",
        version=__version__,
    )
    app.add_middleware(BodyCapMiddleware, limit=config.max_body_bytes,
                       upload_limit=config.max_upload_bytes + UPLOAD_OVERHEAD_ALLOWANCE)
    install_access_control(app, config)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    # ``root`` prefixes every address a page names; empty without a root_path.
    templates = Jinja2Templates(
        directory=str(templates_dir),
        context_processors=[lambda request: {"root": request.scope.get("root_path", "").rstrip("/")}])

    register_routes(app, templates, config)
    register_web(app, templates)
    fastapi_schema = app.openapi

    def openapi():
        # FastAPI describes its own 422, which differs from ours
        schema = fastapi_schema()
        schemas = schema["components"]["schemas"]
        for name in ("input", "ctx"):
            schemas["ValidationError"]["properties"].pop(name, None)
        schemas["HTTPValidationError"]["properties"]["errors_omitted"] = {
            "type": "integer", "title": "Errors Omitted"}
        return schema

    app.openapi = openapi
    return app


# The client address is the TCP peer: uvicorn must not trust X-Forwarded-For,
# which any client could forge to look like an exempt address.
UVICORN_OPTIONS = {"proxy_headers": False, "forwarded_allow_ips": ""}


def run(*, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Block on uvicorn serving the metadatarr app."""
    _require_fastapi()
    import uvicorn

    from metadatarr.server.config import ServerConfig

    config = ServerConfig.from_env()
    app = create_app(config)
    options = dict(UVICORN_OPTIONS)
    if config.root_path:
        options["root_path"] = config.root_path
    uvicorn.run(app, host=host, port=port, log_level="info", **options)
