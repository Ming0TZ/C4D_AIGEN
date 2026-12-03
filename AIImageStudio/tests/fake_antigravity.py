"""In-process stand-in for Antigravity's local ConversationService, used by the tests."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "test-csrf-token"
PREFIX = "/product.v1.ConversationService/"
LS_PREFIX = "/exa.language_server_pb.LanguageServerService/"


class FakeAntigravity:
    def __init__(self, token=TOKEN, conversation_id="conv-0001"):
        self.token = token
        self.conversation_id = conversation_id
        self.create_ids = []
        self.created = []
        self.requests = []
        self.tick = 0
        self.main_state = lambda tick: "RUN_STATE_RUNNING"
        self.child_states = lambda tick: []
        self.force_stop_error = None
        self.on_force_stop = None
        # Seconds a method takes to answer, for an Antigravity that hangs.
        self.delays = {}
        # How many of the next calls of a method fail with HTTP 500.
        self.failures = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                headers = {k.lower(): v for k, v in self.headers.items()}
                if (headers.get("content-type") != "application/json"
                        or headers.get("connect-protocol-version") != "1"
                        or headers.get("x-antigravity-csrf-token") != fake.token):
                    return self._send(403, {"code": "permission_denied", "message": "invalid csrf token"})
                method = self.path
                for prefix in (PREFIX, LS_PREFIX):
                    if self.path.startswith(prefix):
                        method = self.path[len(prefix):]
                body = json.loads(raw.decode("utf-8") or "{}")
                fake.requests.append({"method": method, "path": self.path, "body": body, "headers": headers,
                                      "tick": fake.tick})
                if fake.delays.get(method):
                    time.sleep(fake.delays[method])
                if fake.failures.get(method, 0) > 0:
                    fake.failures[method] -= 1
                    return self._send(500, {"code": "unavailable", "message": "busy"})
                status, payload = fake.respond(method, body)
                try:
                    self._send(status, payload)
                except OSError:
                    pass  # the client gave up waiting

            def _send(self, status, payload):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def methods(self):
        return [r["method"] for r in self.requests]

    def respond(self, method, body):
        tick = self.tick
        if method == "CreateConversation":
            cid = self.create_ids.pop(0) if self.create_ids else self.conversation_id
            self.created.append(cid)
            return 200, {"conversation": {"id": cid, "metadata": {"tags": body.get("tags", [])},
                                          "state": {"runState": "RUN_STATE_RUNNING"}}}
        if method == "GetConversation":
            return 200, {"id": body["conversationId"], "state": {"runState": self.main_state(tick)}}
        if method == "ListConversations":
            parent = body.get("parentConversationId")
            if not parent:
                return 200, {"conversations": []}
            children = [{"id": "child-%d" % i, "metadata": {"parentConversationId": parent}, "state": {"runState": s}}
                        for i, s in enumerate(self.child_states(tick))]
            return 200, {"conversations": children}
        if method == "UpdateConversation":
            return 200, {"id": body["conversationId"], "annotations": body.get("annotations", {})}
        if method == "ForceStopCascadeTree":
            if self.force_stop_error:
                return 500, {"code": "unknown", "message": self.force_stop_error}
            if self.on_force_stop:
                self.on_force_stop(body["conversationId"])
            return 200, {"stoppedConversationIds": [body["conversationId"]]}
        return 404, {"code": "unimplemented"}


def write_hub(daemon_dir, port, pid=None, token=TOKEN, age=0.0, name=None):
    os.makedirs(daemon_dir, exist_ok=True)
    path = os.path.join(daemon_dir, name or "hub_%d.json" % port)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid() if pid is None else pid, "httpsPort": port - 1, "httpPort": port,
                   "lsVersion": "2.36.0", "csrfToken": token}, f)
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path
