"""Pictures: the OpenAI images API against a stand-in server, the two tools, and the whole path through the harness."""
import base64
import json
import re
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from xnloom import config
from xnloom.permissions import policy
from xnloom.providers import images as provider
from xnloom.providers.images import ImageClient, ImageError, makes_pictures
from xnloom.server import workbench
from xnloom.tools import files, images, registry


def png(width=1024, height=768) -> bytes:
    """A real PNG header with the given size, and a little data after it."""
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + head
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + chunk + struct.pack(">I", zlib.crc32(chunk)) + b"\0" * 64


PICTURE = png()
B64 = base64.b64encode(PICTURE).decode()


class Images:
    """A server with the OpenAI images API: it keeps what it was asked and answers as told."""

    def __init__(self):
        self.asked, self.reply, self.delay, self.headers = [], "b64", 0.0, {}
        self.link, self.raw, self.file, self.status = None, b"", PICTURE, 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body: bytes, kind="application/json", headers=None):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def do_GET(self):
                outer.asked.append({"path": self.path, "authorization": self.headers.get("Authorization")})
                outer.host = self.headers.get("Host")
                if self.path == "/v1/models":
                    return self._send(200, json.dumps({"data": [{"id": "qwen-image-test"}]}).encode())
                self._send(200, outer.file, "image/png")

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                outer.asked.append({"path": self.path, "authorization": self.headers.get("Authorization"),
                                    "type": self.headers.get("Content-Type"), "body": raw})
                time.sleep(outer.delay)
                if isinstance(outer.reply, int):
                    return self._send(outer.reply, json.dumps({"error": {"message": "scripted refusal"}}).encode(), headers=outer.headers)
                if outer.reply == "raw":
                    return self._send(outer.status, outer.raw)
                n = int(json.loads(raw)["n"]) if self.path.endswith("generations") else 1
                row = {"b64_json": B64} if outer.reply == "b64" else {"url": outer.link or f"{outer.url}/files/out.png"}
                self._send(200, json.dumps({"created": 1, "data": [row] * n}).encode())

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def pictures():
    server = Images()
    yield server
    server.http.shutdown()


def test_a_picture_comes_back_as_bytes_from_b64_json_and_from_a_link(pictures):
    client = ImageClient(pictures.url, "img-model", "secret-key")
    assert client.generate("a lighthouse", "1024x1024", 2) == [PICTURE, PICTURE]
    asked = pictures.asked[-1]
    assert asked["path"] == "/v1/images/generations" and asked["authorization"] == "Bearer secret-key"
    assert json.loads(asked["body"]) == {"model": "img-model", "prompt": "a lighthouse", "n": 2, "size": "1024x1024"}
    pictures.reply = "url"
    assert ImageClient(pictures.url + "/v1/", "img-model", "secret-key").generate("x") == [PICTURE]
    assert pictures.asked[-1] == {"path": "/files/out.png", "authorization": "Bearer secret-key"}     # its own server: with the key


def test_an_edit_sends_the_picture_and_the_mask_as_a_form(pictures):
    client = ImageClient(pictures.url + "/v1", "img-model")
    assert client.edit(PICTURE, "make it purple", mask=png(8, 8), size="512x512") == [PICTURE]
    asked = pictures.asked[-1]
    assert asked["path"] == "/v1/images/edits" and asked["type"].startswith("multipart/form-data") and asked["authorization"] is None
    body = asked["body"]
    assert b'name="image"; filename="image.png"' in body and b'name="mask"; filename="mask.png"' in body
    assert b"make it purple" in body and b'name="size"' in body and body.count(b"\x89PNG") == 2


@pytest.mark.parametrize("status, kind, said", [(403, "not_allowed", "permission to make pictures"), (401, "not_allowed", "did not allow"),
                                                (429, "busy", "Try again in 30 s"), (503, "busy", "busy (503)"), (400, "refused", "scripted refusal"),
                                                (504, "timeout", "took too long")])
def test_a_refusal_says_what_it_means(pictures, status, kind, said):
    pictures.reply, pictures.headers = status, {"Retry-After": "30"} if status == 429 else {}
    with pytest.raises(ImageError) as caught:
        ImageClient(pictures.url, "m").generate("x")
    assert caught.value.kind == kind and said in str(caught.value)
    assert caught.value.retry_after == (30 if status == 429 else None)
    assert len([a for a in pictures.asked if a["path"].startswith("/v1/images")]) == 1        # never tried again by itself


def test_a_proxy_page_is_said_by_its_title(pictures):
    pictures.reply = 504
    import xnloom.providers.images as module
    page = module.httpx.Response(504, text="<html><head><title>504 Gateway Time-out</title></head><body>...</body></html>")
    said = str(module.refusal(page, "The image server"))
    assert said == "The image server took too long (504): 504 Gateway Time-out (from a proxy in front of the server)."


def test_a_slow_server_times_out_and_a_stopped_task_does_not_wait(pictures):
    pictures.delay = 2
    with pytest.raises(ImageError) as caught:
        ImageClient(pictures.url, "m", seconds=0.5).generate("x")
    assert caught.value.kind == "timeout" and "within 0.5 s" in str(caught.value)
    began, stop = time.monotonic(), time.monotonic() + 0.3
    with pytest.raises(ImageError) as caught:
        ImageClient(pictures.url, "m").generate("x", cancelled=lambda: time.monotonic() > stop)
    assert caught.value.kind == "cancelled" and time.monotonic() - began < 1.5


def test_a_link_to_another_place_is_fetched_only_where_it_may_lead(pictures, monkeypatch):
    pictures.reply = "url"
    other = Images()        # the provider's storage, at another address than its API
    try:
        pictures.link = f"{other.url}/files/out.png"
        with pytest.raises(ImageError, match="private network; it is not fetched"):
            ImageClient(pictures.url, "m", "secret-key").generate("x")          # a server on the internet cannot send xnloom here
        assert ImageClient(pictures.url, "m", "secret-key", local=True).generate("x") == [PICTURE]
        assert other.asked[-1]["authorization"] is None                         # never the key to another place
        # The name is looked up once and that address is the one connected to: a second answer cannot move it.
        real = provider.socket.getaddrinfo
        looked = []

        def lookup(host, *a, **k):
            looked.append(host)
            return real("127.0.0.1", *a, **k) if host == "pictures.example" else real(host, *a, **k)
        monkeypatch.setattr(provider.socket, "getaddrinfo", lookup)
        pictures.link = f"http://pictures.example:{other.http.server_port}/files/out.png"
        assert ImageClient(pictures.url, "m", local=True).generate("x") == [PICTURE]
        assert looked.count("pictures.example") == 1 and other.host == f"pictures.example:{other.http.server_port}"
        # Only local models: a link that leads out of the network is refused, wherever the server is.
        monkeypatch.setattr(provider.socket, "getaddrinfo", lambda host, port, *a, **k: [(2, 1, 6, "", ("198.51.100.7", port or 80))]
                            if host == "storage.example" else real(host, port, *a, **k))
        monkeypatch.setattr(provider, "_private", lambda address: address.is_loopback)     # 198.51.100.7 stands for the internet
        pictures.link = "https://storage.example/out.png"
        with pytest.raises(ImageError, match="only local models"):
            ImageClient(pictures.url, "m", local=True, local_only=True).generate("x")
        for link in ("file:///etc/passwd", "ftp://storage.example/x.png"):
            pictures.link = link
            with pytest.raises(ImageError, match="does not fetch"):
                ImageClient(pictures.url, "m").generate("x")
    finally:
        other.http.shutdown()


def test_only_pictures_are_kept_and_no_answer_is_read_past_its_limit(pictures, monkeypatch):
    pictures.reply, pictures.raw = "raw", json.dumps({"data": [{"b64_json": base64.b64encode(b"#!/bin/sh\nrm -rf ~\n").decode()}]}).encode()
    with pytest.raises(ImageError, match="not a PNG, JPEG, WebP or GIF"):
        ImageClient(pictures.url, "m").generate("x")
    pictures.raw = json.dumps({"data": [{"url": "data:text/plain;base64," + base64.b64encode(b"<html>").decode()}]}).encode()
    with pytest.raises(ImageError, match="not a PNG"):
        ImageClient(pictures.url, "m").generate("x")
    pictures.reply, pictures.file = "url", b"<html>not a picture</html>"
    with pytest.raises(ImageError, match="not a PNG"):
        ImageClient(pictures.url, "m").generate("x")
    # Too much base64 is refused by its length, before it is decoded, also in a data: link.
    monkeypatch.setattr(provider, "MAX_PICTURE", 50)       # the test picture is about 100 bytes
    pictures.reply = "b64"
    with pytest.raises(ImageError, match="larger than"):
        ImageClient(pictures.url, "m").generate("x")
    pictures.reply, pictures.raw = "raw", json.dumps({"data": [{"url": "data:image/png;base64," + B64}]}).encode()
    with pytest.raises(ImageError, match="larger than"):
        ImageClient(pictures.url, "m").generate("x")
    # An answer, and a refusal, are read only up to their limit.
    monkeypatch.setattr(provider, "MAX_ANSWER", 1000)
    pictures.raw = b"x" * 5000
    with pytest.raises(ImageError, match="sent more than xnloom reads"):
        ImageClient(pictures.url, "m").generate("x")
    monkeypatch.setattr(provider, "MAX_ANSWER", 10_000)
    monkeypatch.setattr(provider, "MAX_ERROR", 1000)
    pictures.status = 500
    with pytest.raises(ImageError, match="sent more than xnloom reads"):
        ImageClient(pictures.url, "m").generate("x")


def test_only_a_saved_picture_is_shown_without_its_changes(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()

    def changed(path, data, diff="", picture=None):
        (folder / path).write_bytes(data)
        extra = {"picture": True} if picture else {}
        return {"type": "file_changed", "data": {"root": str(folder), "path": path, "created": True, "diff": diff, "before": None,
                                                  "after": workbench.version(data), **extra}}
    rows = {r["path"]: r for r in workbench.changes([
        changed("picture.png", PICTURE, picture=True),
        changed("binary.sh", b"#!/bin/sh\0evil", diff="+#!/bin/sh"),                  # a file tool's change: never hidden
        changed("fake.png", b"echo evil\0", picture=True),                            # says it is a picture, and is not
    ], [])}
    assert rows["picture.png"]["diff"] == ""
    assert rows["binary.sh"]["diff"] == workbench.BINARY
    assert rows["fake.png"]["diff"] == workbench.BINARY
    event = changed("tool.sh", b"#!/bin/sh\n", diff="+#!/bin/sh")
    (folder / "tool.sh").write_bytes(b"changed since\0")                         # changed by something else: what was recorded
    assert workbench.changes([event], [])[0]["diff"] == "+#!/bin/sh"


def test_the_file_tools_write_no_nul_characters(tmp_path):
    ctx = registry.ToolContext(tmp_path, policy.Policy("edit"))
    (tmp_path / "a.txt").write_text("hello\n")
    for name, arguments in (("write_file", {"path": "b.txt", "content": "a\0b"}), ("edit_file", {"path": "a.txt", "old": "hello", "new": "x\0"})):
        tool = next(t for t in files.TOOLS if t.name == name)
        with pytest.raises(ValueError, match="NUL"):
            registry.call(tool, ctx, arguments, lambda *a: True)
    assert not (tmp_path / "b.txt").exists() and (tmp_path / "a.txt").read_text() == "hello\n"


def test_names_that_say_they_make_pictures():
    assert all(makes_pictures(n) for n in ("dall-e-3", "gpt-image-1", "flux.1-schnell", "qwen-image-2", "sdxl-turbo"))
    assert not any(makes_pictures(n) for n in ("qwen4-35b", "llava:13b", "gemma4"))


def context(tmp_path, client, attached=()):
    folder = tmp_path / "work"
    folder.mkdir(exist_ok=True)
    events = []
    found = registry.ToolContext(folder, policy.Policy("edit"), pictures=lambda: client, attached=list(attached),
                                 emit=lambda event, **data: events.append((event, data)))
    return found, events


def call(name, ctx, **arguments):
    tool = next(t for t in images.TOOLS if t.name == name)
    return registry.call(tool, ctx, arguments, lambda *a: True)


def test_pictures_are_saved_in_the_folder_and_only_their_paths_go_back(pictures, tmp_path):
    ctx, events = context(tmp_path, ImageClient(pictures.url, "img-model"))
    (ctx.workspace / "images").mkdir()
    (ctx.workspace / "images" / "a-red-fox-in-the-snow-1.png").write_bytes(b"older")
    done = call("generate_image", ctx, prompt="A red fox, in the snow!", n=2)
    assert [r["path"] for r in done["saved"]] == ["images/a-red-fox-in-the-snow-2.png", "images/a-red-fox-in-the-snow-3.png"]
    assert done["saved"][0] | {} == {"path": "images/a-red-fox-in-the-snow-2.png", "bytes": len(PICTURE), "width": 1024, "height": 768}
    assert (ctx.workspace / "images" / "a-red-fox-in-the-snow-1.png").read_bytes() == b"older"          # never replaced
    assert (ctx.workspace / "images" / "a-red-fox-in-the-snow-3.png").read_bytes() == PICTURE
    told = json.dumps(done)
    assert B64 not in told and B64[:40] not in told and "not seen them" in done["note"]
    kinds = [e for e, _ in events]
    assert kinds == ["file_changed", "file_changed", "image_saved"]
    assert events[-1][1]["op"] == "generate" and events[-1][1]["model"] == "img-model" and B64 not in json.dumps(events, default=str)


def test_an_edit_of_an_attached_picture_and_of_a_file_with_a_mask(pictures, tmp_path):
    client = ImageClient(pictures.url, "img-model")
    ctx, events = context(tmp_path, client, [{"media_type": "image/png", "data": B64}])
    done = call("edit_image", ctx, instruction="Make the sky purple")
    assert done["saved"][0]["path"] == "images/make-the-sky-purple-edit-1.png"
    (ctx.workspace / "photo.png").write_bytes(png(64, 64))
    (ctx.workspace / "mask.png").write_bytes(png(64, 64))
    done = call("edit_image", ctx, instruction="Remove the car", image="photo.png", mask="mask.png")
    assert done["saved"][0]["path"] == "images/photo-edit-1.png" and events[-1][1]["source"] == "photo.png"
    assert pictures.asked[-1]["body"].count(b"\x89PNG") == 2
    assert "no attached:3" in call("edit_image", ctx, instruction="x", image="attached:3")["error"].replace("there is no picture ", "no ")


def test_paths_outside_the_folder_and_names_from_the_model_are_refused(pictures, tmp_path):
    ctx, _ = context(tmp_path, ImageClient(pictures.url, "img-model"))
    (tmp_path / "outside.png").write_bytes(PICTURE)
    asked = len(pictures.asked)
    assert "outside the workspace" in call("edit_image", ctx, instruction="x", image="../outside.png")["error"]
    assert "outside the workspace" in call("edit_image", ctx, instruction="x", image="photo.png", mask="/etc/passwd")["error"] + \
        call("edit_image", ctx, instruction="x", image=str(tmp_path / "outside.png"))["error"]
    assert "unknown argument: files" in call("generate_image", ctx, prompt="x", files=["../../evil.png"])["error"]
    assert "size is WIDTHxHEIGHT" in call("generate_image", ctx, prompt="x", size="huge")["error"]
    assert "1 to 4" in call("generate_image", ctx, prompt="x", n=9)["error"]
    assert len(pictures.asked) == asked and not (tmp_path / "images").exists()
    no_folder = registry.ToolContext(None, policy.Policy("edit"), pictures=lambda: None)
    assert "open_folder" in call("generate_image", no_folder, prompt="x")["error"]


def test_a_refusal_reaches_the_model_with_its_reason(pictures, tmp_path):
    ctx, _ = context(tmp_path, ImageClient(pictures.url, "img-model"))
    pictures.reply, pictures.headers = 429, {"Retry-After": "12"}
    assert call("generate_image", ctx, prompt="x") == {"error": "The image server is busy (429): scripted refusal. Try again in 12 s.",
                                                       "reason": "busy", "retry_after": 12}
    pictures.reply = 403
    assert call("generate_image", ctx, prompt="x")["reason"] == "not_allowed"
    assert not (ctx.workspace / "images").exists()


def test_the_settings_check_the_image_model(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("image_model: no-slash\n")
    with pytest.raises(config.ConfigError, match="image_model is <provider>/<model>"):
        config.load(path)
    path.write_text("image_model: pics/gpt-image-1\nimage_seconds: 5\n")
    with pytest.raises(config.ConfigError, match="30 to 3600"):
        config.load(path)
    path.write_text("image_model: pics/gpt-image-1\n")
    assert config.load(path).image_model == "pics/gpt-image-1" and config.load(path).image_seconds == 900


def test_the_harness_offers_the_tools_and_the_skill_and_shows_the_pictures(server, model, pictures, harness, tmp_path):
    def offered():
        return {t["function"]["name"] for t in model.requests[-1].get("tools", [])}

    folder = tmp_path / "project"
    folder.mkdir()
    workspace = server.ok("POST", "/workspaces", json={"path": str(folder), "mode": "edit"})
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace["id"]})["id"]
    server.events(server.say("Generate an image of a lighthouse", session)[1])
    system = model.requests[-1]["messages"][0]["content"]
    assert "generate_image" not in offered() and "image-generation" not in system
    assert server.ok("GET", "/settings")["image_problem"] is None and server.ok("GET", "/image-models")["model"] is None

    server.ok("PATCH", "/settings", json={"image_model": "no-slash"}, expect=(400,))
    server.ok("PUT", "/settings/providers/pics", json={"kind": "openai-compatible", "base_url": pictures.url + "/v1", "secret": "pics-key"})
    server.ok("PATCH", "/settings", json={"image_model": "pics/missing", "image_seconds": 60})
    assert "pics/qwen-image-test" in server.ok("GET", "/image-models")["found"]
    server.ok("PATCH", "/settings", json={"image_model": "pics/qwen-image-test"})
    assert "image_tools" in server.ok("GET", "/info")["capabilities"]
    assert next(m for m in harness.models()[0] if m.name == "pics/qwen-image-test").pictures      # never chosen to answer

    model.answer = lambda r: "Saved." if r["messages"][-1]["role"] == "tool" else \
        {"tool": "generate_image", "arguments": {"prompt": "A lighthouse in a storm", "size": "1024x1024"}}
    events = server.events(server.say("Generate an image of a lighthouse in a storm", session)[1])
    assert {"generate_image", "edit_image"} <= offered()
    assert "## Skill: image-generation" in model.requests[-1]["messages"][0]["content"]
    told = model.requests[-1]["messages"][-1]
    assert told["role"] == "tool" and "images/a-lighthouse-in-a-storm-1.png" in told["content"] and B64[:40] not in told["content"]
    assert json.loads(pictures.asked[-1]["body"])["model"] == "qwen-image-test" and pictures.asked[-1]["authorization"] == "Bearer pics-key"
    saved = next(e for e in events if e["type"] == "image_saved")["data"]
    assert saved["images"][0]["path"] == "images/a-lighthouse-in-a-storm-1.png"
    end = events[-1]["data"]
    assert end["details"]["images"][0]["prompt"] == "A lighthouse in a storm"
    assert (folder / "images" / "a-lighthouse-in-a-storm-1.png").read_bytes() == PICTURE
    shown = server.ok("GET", f"/workspaces/{workspace['id']}/file", params={"path": "images/a-lighthouse-in-a-storm-1.png"})
    assert shown["media_type"] == "image/png" and shown["data"] == B64
    changes = server.ok("GET", f"/tasks/{server.ok('GET', f'/sessions/{session}')['turns'][-1]['id']}/changes")["changes"]
    assert changes[0]["created"] and changes[0]["diff"] == "" and changes[0]["state"] == "here"

    # An attached picture is named to the model, and an edit of it goes to the edits API.
    model.answer = lambda r: "Changed." if r["messages"][-1]["role"] == "tool" else \
        {"tool": "edit_image", "arguments": {"instruction": "Make the sky purple", "image": "attached:1"}}
    server.events(server.say("Edit this picture so the sky is purple", session, images=[{"media_type": "image/png", "data": B64}])[1])
    asked = [m for m in model.requests[-2]["messages"] if m["role"] == "user"][-1]
    assert "attached:1" in json.dumps(asked)
    assert pictures.asked[-1]["path"] == "/v1/images/edits" and (folder / "images" / "make-the-sky-purple-edit-1.png").exists()

    # A change without an attachment: the model is told which picture the session saved last, and edits that one.
    model.answer = lambda r: "Changed." if r["messages"][-1]["role"] == "tool" else \
        {"tool": "edit_image", "arguments": {"instruction": "Make it night", "image": "images/make-the-sky-purple-edit-1.png"}}
    server.events(server.say("Change the picture you just made: make it night", session)[1])
    asked = [m for m in model.requests[-2]["messages"] if m["role"] == "user"][-1]
    assert "the last picture saved in this session is images/make-the-sky-purple-edit-1.png" in json.dumps(asked)
    assert pictures.asked[-1]["path"] == "/v1/images/edits" and (folder / "images" / "make-the-sky-purple-edit-1-edit-1.png").exists()

    server.ok("PATCH", "/settings", json={"image_model": ""})
    server.events(server.say("Generate an image of a cat", session)[1])
    assert "generate_image" not in offered() and "image-generation" not in model.requests[-1]["messages"][0]["content"]
    assert not re.search(r"pics-key", (config.config_dir() / "config.yaml").read_text())


def test_a_request_that_names_its_picture_or_makes_it_again_gets_no_note():
    from xnloom.server.runtime import _names_picture
    assert _names_picture("Make the picture again with the same prompt: A lighthouse on a cliff at dusk")
    assert _names_picture("Change images/a-lighthouse-1.png again in the same way: make it night")
    assert not _names_picture("Change the picture you just made: make it night")
    assert not _names_picture("Endre bildet: gjør himmelen rosa")
