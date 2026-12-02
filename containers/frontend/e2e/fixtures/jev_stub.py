"""Serve deterministic Jev replies inside the disposable Compose network."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

counts = {"matching": 0, "fusion": 0}


class Handler(BaseHTTPRequestHandler):
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/counts":
            self.reply(counts)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/decisions":
            return self.send_error(404)
        if self.headers.get("Authorization") != "Bearer local-system-test":
            return self.send_error(401)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        answers = {}
        for name, question in request["questions"].items():
            if question["type"] == "choice":
                first, *others = question["criteria"]
                probabilities = {first: 1.0, **dict.fromkeys(others, 0.0)}
                answers[name] = {"choice": first, "probabilities": probabilities}
            elif question["type"] == "noul":
                answers[name] = {"noul": 0.9}
            else:
                return self.send_error(400)
        counts["matching" if "candidates" in request["state"] else "fusion"] += 1
        self.reply({
            "model": "typesafe/jev-1.13-20260917",
            "answers": answers,
            "usage": {"input_tokens": 10, "output_tokens": 2, "cost": 0.0},
        })

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
