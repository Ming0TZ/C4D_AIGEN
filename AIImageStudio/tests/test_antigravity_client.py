import os
import socket
import subprocess
import sys
import tempfile
import unittest

from imgstudio.engines import antigravity
from tests.fake_antigravity import TOKEN, FakeAntigravity, write_hub


def closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class PidAliveTest(unittest.TestCase):
    def test_own_process_is_alive(self):
        self.assertTrue(antigravity.pid_alive(os.getpid()))

    def test_exited_process_and_invalid_pids(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.assertFalse(antigravity.pid_alive(proc.pid))
        self.assertFalse(antigravity.pid_alive(0))
        self.assertFalse(antigravity.pid_alive(-5))


class FindHubTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = os.path.join(self.tmp.name, "daemon")
        self.fake = FakeAntigravity().start()

    def tearDown(self):
        self.fake.stop()
        self.tmp.cleanup()

    def test_skips_dead_and_unreachable_hubs(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        write_hub(self.daemon, self.fake.port, age=30)
        write_hub(self.daemon, closed_port(), age=20)
        write_hub(self.daemon, self.fake.port, pid=dead.pid, age=10, name="hub_newest.json")
        hub = antigravity.find_hub(self.daemon)
        self.assertIsNotNone(hub)
        self.assertEqual(hub.http_port, self.fake.port)
        self.assertEqual(hub.version, "2.36.0")

    def test_empty_or_corrupt_directory(self):
        self.assertIsNone(antigravity.find_hub(self.daemon))
        os.makedirs(self.daemon)
        with open(os.path.join(self.daemon, "hub_1.json"), "w") as f:
            f.write("{broken")
        self.assertIsNone(antigravity.find_hub(self.daemon))


class ConversationClientTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAntigravity().start()
        self.client = antigravity.ConversationClient(antigravity.Hub(os.getpid(), self.fake.port, TOKEN, "2.36.0"))

    def tearDown(self):
        self.fake.stop()

    def test_create_sends_all_fields_and_headers(self):
        conversation = self.client.create("C4D 生图", "flash", ["c4d-imagegen"], "把灰模渲染成镀铬金属")
        self.assertEqual(conversation["id"], self.fake.conversation_id)
        request = self.fake.requests[-1]
        self.assertEqual(request["method"], "CreateConversation")
        self.assertEqual(request["body"], {"title": "C4D 生图", "model": "flash", "tags": ["c4d-imagegen"],
                                           "prompt": [{"text": "把灰模渲染成镀铬金属"}]})
        self.assertEqual(request["headers"]["x-antigravity-csrf-token"], TOKEN)
        self.assertEqual(request["headers"]["connect-protocol-version"], "1")

    def test_list_children_includes_archived(self):
        self.fake.child_states = lambda tick: ["RUN_STATE_RUNNING"]
        children = self.client.list_children("conv-0001")
        self.assertEqual(len(children), 1)
        self.assertEqual(self.fake.requests[-1]["body"],
                         {"parentConversationId": "conv-0001", "pageSize": 20, "includeArchived": True})

    def test_get_reads_run_state(self):
        self.fake.main_state = lambda tick: "RUN_STATE_IDLE"
        self.assertEqual(self.client.get("conv-0001")["state"]["runState"], "RUN_STATE_IDLE")

    def test_archive(self):
        self.client.archive("conv-0001")
        self.assertEqual(self.fake.requests[-1]["body"], {"conversationId": "conv-0001", "annotations": {"archived": True}})

    def test_force_stop_goes_to_the_language_server_service(self):
        self.assertEqual(self.client.force_stop("conv-0001"), ["conv-0001"])
        request = self.fake.requests[-1]
        self.assertEqual(request["path"], "/exa.language_server_pb.LanguageServerService/ForceStopCascadeTree")
        self.assertEqual(request["body"], {"conversationId": "conv-0001"})
        self.assertEqual(request["headers"]["x-antigravity-csrf-token"], TOKEN)

    def test_wrong_token_raises_403(self):
        client = antigravity.ConversationClient(antigravity.Hub(os.getpid(), self.fake.port, "wrong", ""))
        with self.assertRaises(antigravity.AntigravityError) as ctx:
            client.ping()
        self.assertEqual(ctx.exception.status, 403)
        self.assertTrue(ctx.exception.stale_service)

    def test_refused_connection_is_marked_stale(self):
        client = antigravity.ConversationClient(antigravity.Hub(os.getpid(), closed_port(), TOKEN, ""))
        with self.assertRaises(antigravity.AntigravityError) as ctx:
            client.ping()
        self.assertTrue(ctx.exception.refused)


if __name__ == "__main__":
    unittest.main()
