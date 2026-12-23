"""The harness with a scripted model, for the browser tests of ui/. Run by Playwright: python tests/ui_server.py <port> [<folder>]

The folder (an empty one, made by the caller, who tells the tests of it) holds its data and is removed at the end."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

home = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="xnloom-ui-")
# xnloom's own files apart from the folders it works in: those are never opened inside them (policy.too_wide).
os.environ["XNLOOM_HOME"] = str(Path(home, "xnloom"))

import uvicorn  # noqa: E402
from conftest import ModelServer, last_text  # noqa: E402

from xnloom.config import ProviderConfig  # noqa: E402
from xnloom.providers import discover  # noqa: E402
from xnloom.server.app import create_app  # noqa: E402
from xnloom.server.devices import Network  # noqa: E402
from xnloom.server import local  # noqa: E402
from xnloom.server.local import ui_folder  # noqa: E402
from xnloom.server.runtime import Harness  # noqa: E402


def held():
    """An answer for the tests that stop it: a few words at once, then one every half second. It does not end before they stop
    it, and the status card below it stays still long enough to be clicked; without them it ends after about 45 s."""
    for i in range(100):
        yield f"word{i} "
        if i >= 10:
            time.sleep(0.5)


def slowly():
    """400 words, one by one (about 8 s). While the file "hold" is in the server's folder, the answer waits after the first ten
    until the test that made it removes it (a minute at most), so that the test does not race the end of the answer."""
    for i in range(400):
        yield f"word{i} "
        until = time.monotonic() + 60
        while i == 9 and Path(home, "hold").exists() and time.monotonic() < until:
            time.sleep(0.05)


def answer(request):
    text = last_text(request)
    asked = max(i for i, m in enumerate(request["messages"]) if m["role"] == "user")
    if "with a plan" in str(request["messages"][asked]["content"]):
        done = len(request["messages"][asked + 1:]) // 2
        steps = [{"tool": "update_plan", "arguments": {"steps": [{"text": "Write the notes", "status": "active"}, {"text": "Check them", "status": "pending"}]}},
                 {"tool": "write_file", "arguments": {"path": "docs/notes.md", "content": "# Notes\n\nFirst line\n"}},
                 {"tool": "edit_file", "arguments": {"path": "main.py", "old": "one", "new": "two"}},
                 {"tool": "update_plan", "arguments": {"steps": [{"text": "Write the notes", "status": "done"}, {"text": "Check them", "status": "done"}]}}]
        return steps[done] if done < len(steps) else "Both files are ready."
    if "follow along" in str(request["messages"][asked]["content"]):      # two steps, then a long answer that comes slowly
        done = len(request["messages"][asked + 1:]) // 2
        steps = [{"tool": "list_files", "arguments": {}}, {"tool": "read_file", "arguments": {"path": "README.md"}}]
        if done < len(steps):
            return steps[done]
        many = 150 if "read above" in str(request["messages"][asked]["content"]) else 60
        return [piece for i in range(many) for piece in (f"Paragraph {i} ", "of the answer, ", "which comes slowly, ", "a few words at a time.\n\n")]
    if request["messages"][-1]["role"] == "tool":
        return "The picture is saved." if "picture" in str(request["messages"][asked]["content"]) else "The file is written."
    if "make a picture" in text:
        return {"tool": "generate_image", "arguments": {"prompt": "A lighthouse on a cliff at dusk" + (" slowly" if "slowly" in text else ""), "size": "1024x1024"}}
    if text.startswith("Make the picture again with the same prompt: "):
        return {"tool": "generate_image", "arguments": {"prompt": text.split(": ", 1)[1], "size": "1024x1024"}}
    if "change this picture" in text:
        return {"tool": "edit_image", "arguments": {"instruction": "Make the sky purple", "image": "attached:1"}}
    if text.startswith("Edit images/"):
        return {"tool": "edit_image", "arguments": {"instruction": "Make the sky purple", "image": text.split()[1].rstrip(":")}}
    if "write a file" in text:
        return {"tool": "write_file", "arguments": {"path": "hello.txt", "content": "Hello\n"}}
    if "until I stop it" in text:
        return held()
    if "slowly" in text:
        return slowly()
    if "measured" in text:      # one test at a time: these times come with this answer only
        server.timings = {"prompt_n": 100, "prompt_ms": 50.0, "predicted_ms": 1000.0}
        return [f"piece{i} " for i in range(150)]
    server.timings = None
    if "dangerous" in text:
        return "<script>window.hacked = 1</script> [link](javascript:alert(1)) ![p](https://tracker.example/x.png)\n\n```python\nprint('hi')\n```"
    return f"You said: {text}"


server = ModelServer()
server.answer, server.delay = answer, 0.02
server.models = [{"id": "qwen3-coder:30b", "context_length": 32000}, {"id": "small-model:4b", "context_length": 8000}]
# A second model server stands for one that already runs on this computer, so that the models page finds it.
other = ModelServer()
other.models = [{"id": "gemma-3:12b", "context_length": 32000}]
discover.PLACES = [("lmstudio", other.url, "/models", "LM Studio"), ("vllm", "http://127.0.0.1:9/v1", "/models", "vLLM")]


class Searx(BaseHTTPRequestHandler):
    """Stands for a SearXNG server, so that web search can be chosen and tried in the settings."""
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"results": [{"title": "xnloom, by Xnett", "url": "https://xnloom.example/", "content": "A local-first AI harness."},
                                       {"title": "Second page", "url": "https://second.example/", "content": "More."}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def picture(width=96, height=64, colour=(40, 90, 200)) -> bytes:
    """A real PNG of one colour."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + bytes(colour) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class Pictures(BaseHTTPRequestHandler):
    """Stands for a server with the OpenAI images API. A prompt with "slowly" takes ten seconds, long enough to be stopped in a slow browser."""
    def log_message(self, *a):
        pass

    def _send(self, data: dict):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"data": []})

    def do_POST(self):
        import base64
        import time
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        edit = self.path.endswith("/edits")
        if b"slowly" in raw:
            time.sleep(10)
        made = picture(colour=(150, 60, 200) if edit else (40, 90, 200))
        self._send({"created": 1, "data": [{"b64_json": base64.b64encode(made).decode()}]})


pictures = ThreadingHTTPServer(("127.0.0.1", 0), Pictures)
threading.Thread(target=pictures.serve_forever, daemon=True).start()
searx = ThreadingHTTPServer(("127.0.0.1", 0), Searx)
threading.Thread(target=searx.serve_forever, daemon=True).start()
harness = Harness()
harness.config.providers.append(ProviderConfig("local", "openai-compatible", server.url))
harness.config.providers.append(ProviderConfig("pictures", "openai-compatible", f"http://127.0.0.1:{pictures.server_address[1]}/v1"))
harness.config.image_model, harness.config.image_seconds = "pictures/picture-model", 60
harness.save_config()
project = Path(home, "demo-project")
project.mkdir()
(project / "main.py").write_text("def greet():\n    return 'one'\n")
(project / "README.md").write_text("# Demo\n\nA **small** project\n")
(project / "src").mkdir()
(project / "src" / "deep.ts").write_text("export const deep = 1\r\nexport const more = 2\r\n")
for command in (["init", "-q", "-b", "main"], ["config", "user.name", "Demo"], ["config", "user.email", "demo@example.org"], ["add", "."], ["commit", "-qm", "First version"]):
    subprocess.run(["git", *command], cwd=project, check=True)
Path(home, "project-path").write_text(str(project))
Path(home, "searxng-url").write_text(f"http://127.0.0.1:{searx.server_address[1]}")
Path(home, "model-url").write_text(server.url)     # for a harness the tests set up elsewhere (agents.spec.ts: the one over SSH)
# "The other computer" reached over SSH: this one, with a home of its own, and a stand-in for ssh (fake_ssh.py).
there = Path(home, "other-computer")
(there / "work" / "app").mkdir(parents=True)
(there / "work" / "notes").mkdir()
ssh = Path(home, "ssh")
ssh.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("fake_ssh.py")}" "$@"\n')
ssh.chmod(0o755)
there_xnloom = there / ".local" / "share" / "xnloom"     # as by default: apart from the folders opened there
os.environ.update(XNLOOM_SSH=str(ssh), FAKE_SSH_HOME=str(there), FAKE_XNLOOM_HOME=str(there_xnloom), FAKE_SSH_LOG=str(Path(home, "ssh.log")))
# Tailscale on this computer: a stand-in for its command (fake_tailscale.py), signed in, where port 443 serves something else already.
fake_bin = Path(home, "fake-bin")
fake_bin.mkdir()
(fake_bin / "tailscale").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("fake_tailscale.py")}" "$@"\n')
(fake_bin / "tailscale").chmod(0o755)
TAILNET_NAME = "build-box.tailnet-example.ts.net"
Path(home, "tailscale.json").write_text(json.dumps({
    "status": {"BackendState": "Running", "Self": {"DNSName": TAILNET_NAME + "."}, "CertDomains": [TAILNET_NAME],
               "CurrentTailnet": {"MagicDNSEnabled": True}},
    "serve": {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{TAILNET_NAME}:443": {"Handlers": {"/": {"Text": "something else"}}}}}}))
os.environ.update(FAKE_TAILSCALE=str(Path(home, "tailscale.json")), PATH=f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}")
port = int(sys.argv[1])
SUBPATH = "/xnloom"


class ProxyStandIn:
    """Stands for the TLS proxy in front of xnloom that a phone reaches: at /xnloom/ it passes requests on to the harness's
    root, with the headers a proxy adds, as from a phone at 198.51.100.20. Everything else reaches the harness as from this
    computer. (Without TLS here: the browser of the tests trusts 127.0.0.1 as it would trust https.)"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == SUBPATH:
            await send({"type": "http.response.start", "status": 301, "headers": [(b"location", SUBPATH.encode() + b"/")]})
            return await send({"type": "http.response.body", "body": b""})
        if scope["type"] == "http" and scope["path"].startswith(SUBPATH + "/"):
            host = dict(scope["headers"]).get(b"host", b"")
            scope = {**scope, "path": scope["path"][len(SUBPATH):], "raw_path": scope["raw_path"][len(SUBPATH):],
                     "headers": [*scope["headers"], (b"x-forwarded-for", b"198.51.100.20"), (b"x-forwarded-proto", b"http"), (b"x-forwarded-host", host)]}
        await self.app(scope, receive, send)


signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))      # uvicorn raises the signal again after its shutdown; exit normally then
try:
    network = Network(f"http://127.0.0.1:{port}{SUBPATH}/")
    app = create_app(harness, "test-token", ui=ui_folder(), terminals=True, network=network)
    # As `xnloom serve` runs it: a listener for Tailscale starts when Tailscale is turned on.
    sockets = [local._listen("127.0.0.1", port)]
    serving = local._server(uvicorn.Config(ProxyStandIn(app), log_level="warning", proxy_headers=False))   # `server` is the model's

    def opener(tailscale_port):
        sockets.append(local._listen("127.0.0.1", tailscale_port))
        network.listen_for_tailscale(sockets[-1].getsockname())
        serving.add(sockets[-1])
        return sockets[-1].getsockname()[:2]
    network.opener = opener
    serving.run(sockets=sockets[:1])
finally:      # Playwright stops the server with SIGTERM, and the folder goes with it, and xnloom on "the other computer"
    if (there_xnloom / "server.json").exists():
        try:
            os.kill(json.loads((there_xnloom / "server.json").read_text())["pid"], signal.SIGTERM)
        except (OSError, ValueError, KeyError):
            pass
    shutil.rmtree(home, ignore_errors=True)
