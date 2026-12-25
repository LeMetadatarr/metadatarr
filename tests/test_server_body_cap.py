# SPDX-License-Identifier: Apache-2.0
"""The size limit of a request body. Offline: no provider is registered."""
from __future__ import annotations

import asyncio
import json
from typing import List

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from metadatarr.resolve import base as resolve_base  # noqa: E402
from metadatarr.server.app import create_app  # noqa: E402
from metadatarr.server.config import ServerConfig, ServerConfigError  # noqa: E402

MIB = 1024 * 1024
LIMIT = 4 * MIB
JSON_PATHS = [
    "/resolve", "/api/v1/resolve", "/api/v1/resolve/batch", "/candidates",
    "/api/v1/candidates", "/api/v1/identify/video", "/enrich", "/api/v1/enrich",
]
JSON = "application/json"
FORM = "application/x-www-form-urlencoded"


@pytest.fixture(autouse=True)
def no_providers(monkeypatch):
    monkeypatch.setattr(resolve_base, "_REGISTRY", {})


def post_in_chunks(app, path: str, content_type: str, chunks: List[bytes],
                   root_path: str = ""):
    """POST with no Content-Length. Returns the status, the answer and the
    number of bytes that the app read."""
    read, sent = 0, []

    async def receive():
        nonlocal read
        if not chunks:
            return {"type": "http.disconnect"}
        part = chunks.pop(0)
        read += len(part)
        return {"type": "http.request", "body": part, "more_body": bool(chunks)}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": root_path + path,
             "raw_path": (root_path + path).encode(), "query_string": b"",
             "root_path": root_path, "scheme": "http", "http_version": "1.1",
             "server": ("t", 80), "client": ("198.51.100.1", 1),
             "headers": [(b"host", b"t"), (b"content-type", content_type.encode())]}
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body, read


@pytest.mark.parametrize("path", JSON_PATHS + ["/ui/resolve"])
def test_a_body_above_four_mebibytes_is_refused_on_each_post_route(path):
    r = TestClient(create_app(ServerConfig())).post(
        path, content=b" " * (LIMIT + 1), headers={"content-type": JSON})

    assert r.status_code == 413
    assert r.json() == {"detail": "request body too large"}


@pytest.mark.parametrize("path, content_type", [("/api/v1/candidates", JSON),
                                                ("/ui/resolve", FORM)])
@pytest.mark.parametrize("root_path", ["", "/md"])
def test_a_body_with_no_length_is_read_only_to_the_limit(path, content_type, root_path):
    chunks = [b"title=a&x=" if content_type == FORM else b'{"title": "'] + [b"a" * 1024] * 64

    status, body, read = post_in_chunks(create_app(ServerConfig(max_body_bytes=4096)),
                                        path, content_type, chunks, root_path)

    assert (status, json.loads(body)) == (413, {"detail": "request body too large"})
    assert read <= 4096 + 1024


def test_a_file_part_on_the_web_form_is_refused_too():
    r = TestClient(create_app(ServerConfig())).post(
        "/ui/resolve", data={"title": "a"}, files={"x": ("x", b"a" * (5 * MIB))})

    assert r.status_code == 413


def test_a_full_batch_with_long_values_is_far_below_the_limit():
    # json.dumps writes each of these characters as six bytes.
    item = {"title": "曲" * 300, "artist": "歌" * 300, "aka": ["別" * 20] * 100,
            "year": 1973, "medium": "music"}
    body = json.dumps({"items": [item] * 100}).encode()

    r = TestClient(create_app(ServerConfig())).post(
        "/api/v1/resolve/batch", content=body, headers={"content-type": JSON})

    assert MIB < len(body) < LIMIT / 2
    assert r.status_code == 200
    assert len(r.json()["results"]) == 100


def test_the_limit_comes_from_the_environment():
    config = ServerConfig.from_env({"METADATARR_MAX_BODY_BYTES": "8000000"})
    body = json.dumps({"title": "a" * (5 * MIB)}).encode()

    r = TestClient(create_app(config)).post(
        "/api/v1/candidates", content=body, headers={"content-type": JSON})

    assert r.status_code == 200
    assert ServerConfig.from_env({}).max_body_bytes == LIMIT
    with pytest.raises(ServerConfigError, match="METADATARR_MAX_BODY_BYTES"):
        ServerConfig.from_env({"METADATARR_MAX_BODY_BYTES": "0"})


@pytest.mark.parametrize("path", ["/identify/audio", "/api/v1/identify/audio"])
def test_an_audio_upload_keeps_its_own_limit(path):
    client = TestClient(create_app(ServerConfig(max_body_bytes=10)))

    r = client.post(path, files={"file": ("a.mp3", b"x" * 2 * MIB, "audio/mpeg")})

    assert r.status_code != 413
