"""Loopback-only local UI and JSON inference endpoint. No cloud inference."""

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pricing.predict import Predictor
from pricing.train import DEFAULT_MODEL


def make_server(predictor, port=8765):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body, content_type="application/json; charset=utf-8"):
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                self.reply(200, Path(__file__).with_name("index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/info":
                meta = predictor.metadata
                info = {key: meta[key] for key in ("date_min", "date_max", "choices", "models_by_brand", "evaluation", "limitations")}
                info["finetuning"] = meta.get("finetuning")
                self.reply(200, info)
            elif self.path == "/health":
                self.reply(200, {"status": "ok", "model_loaded": True})
            else:
                self.reply(404, {"error": "Not found"})

        def do_POST(self):
            if self.path != "/api/predict":
                self.reply(404, {"error": "Not found"})
                return
            origin = self.headers.get("Origin")
            allowed = {f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}
            if origin and origin not in allowed:
                self.reply(403, {"error": "Only local requests are accepted"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768:
                    raise ValueError("Invalid request size")
                car = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(car, dict):
                    raise ValueError("Expected a JSON object")
                with lock:
                    result = predictor.predict(car)
                self.reply(200, result)
            except (ValueError, TypeError, KeyError) as error:
                self.reply(400, {"error": str(error)})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL)
    args = parser.parse_args()
    server = make_server(Predictor(args.model_dir), args.port)
    print(f"Local car valuation: http://127.0.0.1:{server.server_port} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
