"""Stands in for the online service of the assistant in the tests: the page where one signs in, the exchange of the code, the list of models and
the answers. What it answers is a script: a list of turns, each words or calls of tools, or an error."""
import base64
import hashlib
import http.server
import json
import threading
import time
import urllib.parse

MODELS = [{"id": f"{n}:free", "created": c, "context_length": 200_000, "architecture": {"input_modalities": k, "output_modalities": ["text"]}, "supported_parameters": ["tools"]}
          for n, c, k in (("z-ai/glm-9", 2, ["text"]), ("google/gemma-9-31b-it", 3, ["text", "image"]), ("nvidia/nemotron-9-ultra", 4, ["text"]), ("unknown/thing", 9, ["text"]))]
MODELS += [{"id": "z-ai/glm-10", "created": 9, "context_length": 200_000, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}, "supported_parameters": ["tools"]}, {"id": "broken"}]


def call(name, n=0, **args):
    return {"index": n, "id": f"c{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Service(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.script, self.asked, self.codes, self.keys, self.pace = [], [], {}, set(), 0.0
        self.site = f"http://127.0.0.1:{self.server_port}"
        threading.Thread(target=self.serve_forever, args=(0.03,), daemon=True).start()

    def end(self):
        self.shutdown()
        self.server_close()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def give(self, status, body, kind="application/json", **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), **headers}.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        at = urllib.parse.urlsplit(self.path)
        if at.path == "/auth":                                     # the person presses Authorize at once
            q = dict(urllib.parse.parse_qsl(at.query))
            code = f"code{len(self.server.codes)}"
            self.server.codes[code] = q["code_challenge"]
            back = q["callback_url"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"]})
            self.give(302, b"", Location=back)
        elif at.path == "/api/v1/models":
            self.give(200, {"data": MODELS})
        else:
            self.give(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/v1/auth/keys":
            made = base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if body.get("code_challenge_method") != "S256" or self.server.codes.pop(body["code"], None) != made:
                return self.give(403, {"error": {"message": "Invalid code or code_verifier"}})
            self.server.keys.add("pretend-permission")
            return self.give(200, {"key": "pretend-permission"})
        self.server.asked.append(body)
        if self.headers["Authorization"].removeprefix("Bearer ") not in self.server.keys:
            return self.give(401, {"error": {"code": 401, "message": "No auth credentials found"}})
        turn = self.server.script.pop(0) if self.server.script else "I have nothing more to say."
        if isinstance(turn, tuple):                                # (status, message, headers)
            return self.give(turn[0], {"error": {"code": turn[0], "message": turn[1]}}, **(turn[2] if len(turn) > 2 else {}))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(piece):
            self.wfile.write(b"data: " + (piece if isinstance(piece, bytes) else json.dumps(piece).encode()) + b"\n\n")
            self.wfile.flush()
        try:
            self.wfile.write(b": AT WORK\n\n")
            if isinstance(turn, dict):                             # {"cut": words} breaks off, {"error": …} fails half-way
                send({"choices": [{"delta": {"content": turn.get("cut", "Well")}}]})
                if "error" in turn:
                    send({"error": turn["error"], "choices": [{"delta": {"content": ""}, "finish_reason": "error"}]})
                return
            if isinstance(turn, str):
                turn = [turn]
            for part in turn:
                if isinstance(part, str):
                    for word in part.replace(" ", " \0").split("\0"):
                        send({"choices": [{"delta": {"content": word}}]})
                        time.sleep(self.server.pace)
                else:                                              # the arguments of a call come in pieces
                    whole = part["function"]["arguments"]
                    send({"choices": [{"delta": {"tool_calls": [part | {"function": part["function"] | {"arguments": whole[:7]}}]}}]})
                    if whole[7:]:
                        send({"choices": [{"delta": {"tool_calls": [{"index": part["index"], "function": {"arguments": whole[7:]}}]}}]})
            send({"choices": [{"delta": {}, "finish_reason": "stop"}]})
            send(b"[DONE]")
        except OSError:
            pass
