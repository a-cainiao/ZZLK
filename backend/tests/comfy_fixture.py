"""Loopback ComfyUI contract fixture. No models or external network access."""
import json
import re
import struct
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "comfyui"


def _png(width, height):
    def chunk(kind, content):
        return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))
    header = struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)
    content = zlib.compress((b"\x00" + b"\x9c\x84\xd0" * width) * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", content) + chunk(b"IEND", b"")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        target = urlsplit(self.path)
        path = target.path
        self.server.calls.append(path)
        if path.startswith("/object_info/"):
            kind = path.split("/")[-1]
            fields = self.server.models.get(kind, {}) if self.server.installed else {}
            return self.reply({kind: {"input": {"required": fields}}})
        if path.startswith("/history/"):
            code = path.split("/")[-1]
            if self.server.disconnected:
                return self.reply({}, 503)
            if code not in self.server.results:
                return self.reply({}, 404)
            key, filename = self.server.results[code]
            if self.server.invalid_output:
                filename = "unrelated.png"
            entry = [{"filename": filename, "type": "output", "subfolder": ""}]
            return self.reply({code: {"status": {"completed": True}, "outputs": {key: {"images": entry}}}})
        if path == "/view":
            name = parse_qs(target.query)["filename"][0]
            return self.reply(self.server.files[name])
        return self.reply({}, 404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append(self.path)
        if self.path == "/upload/image":
            name = re.search(rb'filename="([^"]+)"', body).group(1).decode()
            self.server.uploads.append(name)
            return self.reply(dict(name=name, subfolder="", type="input"))
        if self.path == "/prompt":
            graph = json.loads(body)["prompt"]
            self.server.prompts.append(graph)
            code = f"job-{len(self.server.prompts)}"
            key, block = next((k, b) for k, b in graph.items() if b["class_type"].startswith("Save"))
            video = block["class_type"] == "SaveVideo"
            size = next(b["inputs"] for b in graph.values() if "width" in b["inputs"])
            name = block["inputs"]["filename_prefix"] + ("_00001_.mp4" if video else "_00001_.png")
            self.server.results[code] = (key, name)
            self.server.files[name] = self.server.video if video else _png(size["width"], size["height"])
            return self.reply(dict(prompt_id=code, number=1))
        return self.reply({}, 404)


class Fixture(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.installed = True
        self.invalid_output = self.disconnected = False
        self.calls, self.uploads, self.prompts = [], [], []
        self.results, self.files, self.models, self.video = {}, {}, {}, b""
        for path in EXAMPLES.glob("*.json"):
            for block in json.loads(path.read_bytes())["graph"].values():
                for field, value in block["inputs"].items():
                    if field.endswith("_name"):
                        self.models[block["class_type"]] = {field: [[value]]}
        self.thread = threading.Thread(target=self.serve_forever, kwargs=dict(poll_interval=.04), daemon=True)
        self.thread.start()

    def env(self):
        return dict(CANVAS_COMFY_ENABLED="true", CANVAS_COMFY_PORT=str(self.server_port),
                    CANVAS_COMFY_WORKFLOWS=str(EXAMPLES), STUDIO_WORKERS_GPU="1")

    def __exit__(self, *args):
        self.shutdown()
        self.thread.join(2)
        self.server_close()
