"""The door of the server: key and size are looked at before a photo is taken in,
one page never takes longer than it may, and the engine is stopped and waited for."""
import asyncio
import importlib
import io
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "PNG")
    return out.getvalue()


@pytest.fixture()
def main(monkeypatch):
    monkeypatch.setenv("CHOIR_API_KEY", "test-key")
    monkeypatch.setenv("CHOIR_MAINTENANCE_FILE", "/nonexistent/choir-maintenance")
    import app.main as main
    importlib.reload(main)
    return main


def test_a_wrong_key_is_turned_away_before_the_photo_is_read(main):
    taken = []

    async def app(scope, receive, send):  # what stands behind the door: never reached
        taken.append(await receive())

    gate = main.Gate(app)
    sent = []

    async def receive():
        raise AssertionError("the body was read")

    async def send(message):
        sent.append(message)

    for path in ("/analyze", "/layout"):
        scope = {"type": "http", "method": "POST", "path": path, "headers": [(b"x-api-key", b"nope")]}
        asyncio.run(gate(scope, receive, send))
    assert not taken
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [401, 401]


def test_a_photo_said_to_be_too_large_is_turned_away_before_it_is_read(main):
    async def app(scope, receive, send):
        raise AssertionError("reached the server")

    sent = []

    async def receive():
        raise AssertionError("the body was read")

    async def send(message):
        sent.append(message)

    size = str(main.MAX_BODY_BYTES + 1).encode()
    scope = {"type": "http", "method": "POST", "path": "/analyze",
             "headers": [(b"x-api-key", b"test-key"), (b"content-length", size)]}
    asyncio.run(main.Gate(app)(scope, receive, send))
    assert sent[0]["status"] == 413


def test_a_photo_sent_without_its_size_is_stopped_once_too_large(main, monkeypatch):
    monkeypatch.setattr(main, "MAX_BODY_BYTES", 1000)
    reached = []

    async def app(scope, receive, send):
        while True:
            message = await receive()
            reached.append(len(message.get("body", b"")))
            if not message.get("more_body"):
                break

    chunks = iter([b"x" * 600, b"x" * 600, b"x" * 600])

    async def receive():
        return {"type": "http.request", "body": next(chunks), "more_body": True}

    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/layout", "headers": [(b"x-api-key", b"test-key")]}
    asyncio.run(main.Gate(app)(scope, receive, send))
    assert reached == [600]  # the second piece went over: it never reached the server
    assert sent[0]["status"] == 413


def test_the_door_lets_the_rest_through(main, monkeypatch):
    monkeypatch.setattr(main, "find_headings", lambda path: {"headings": [], "height": 30, "width": 40})
    client = TestClient(main.app)
    assert client.get("/health").status_code == 200
    assert client.post("/analyze", files={"photo": ("a.png", _png())}).status_code == 401
    answer = client.post("/layout", files={"photo": ("a.png", _png())}, headers={"X-API-Key": "test-key"})
    assert answer.status_code == 200 and answer.json()["width"] == 40


def test_no_list_of_the_server_s_functions_is_given(main):
    client = TestClient(main.app)
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_only_the_app_s_own_pages_may_call_from_a_web_view(main):
    client = TestClient(main.app)
    asked = {"Origin": "http://localhost", "Access-Control-Request-Method": "POST"}
    assert client.options("/analyze", headers=asked).headers.get("access-control-allow-origin") == "http://localhost"
    stranger = {"Origin": "https://example.com", "Access-Control-Request-Method": "POST"}
    assert client.options("/analyze", headers=stranger).headers.get("access-control-allow-origin") is None


def test_a_page_whose_time_is_up_is_not_read_further(main):
    with pytest.raises(HTTPException) as refused:
        main._left(0.0)
    assert refused.value.status_code == 504
    assert main._left(None) == main.TIMEOUT_SECONDS


def test_an_engine_that_takes_too_long_is_stopped_and_waited_for(main, monkeypatch, tmp_path):
    image = tmp_path / "photo.jpg"
    image.write_bytes(b"")
    seen = {}

    real = asyncio.create_subprocess_exec

    async def start(*command, **options):  # an engine that never finishes
        process = await real(sys.executable, "-c", "import time; time.sleep(60)", **options)
        seen["process"] = process
        return process

    monkeypatch.setattr(main.asyncio, "create_subprocess_exec", start)

    async def run():
        loop = asyncio.get_running_loop()
        with pytest.raises(HTTPException) as refused:
            await main._run_engine_once(image, deadline=loop.time() + 0.5)
        return refused.value.status_code

    assert asyncio.run(run()) == 504
    assert seen["process"].returncode is not None  # stopped, and waited for: nothing left running
