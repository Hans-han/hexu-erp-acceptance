"""Exercise the RESP2 client against a loopback test peer, no deployed Redis required."""
import os
import socketserver
import threading
import unittest
from unittest.mock import patch
import jobs
import report_wakeup as queue


class Peer(socketserver.StreamRequestHandler):
    def handle(self):
        def read():
            parts = []
            for _ in range(int(self.rfile.readline()[1:])):
                size = int(self.rfile.readline()[1:])
                parts.append(self.rfile.read(size))
                self.rfile.read(2)
            return parts

        if read() != [b"AUTH",b"erp",b"p@ss"]:
            self.wfile.write(b"-ERR auth\r\n")
            return
        self.wfile.write(b"+OK\r\n")
        args = read()
        self.server.commands.append(args)
        if args == [b"EVAL",queue.ENQUEUE.encode(),b"1",b"test"]:
            result = b":0\r\n" if self.server.pending else b":1\r\n"
            self.server.pending = True
        elif args == [b"BLPOP",b"test",b"1"]:
            result = b"*2\r\n$4\r\ntest\r\n$4\r\nscan\r\n" if self.server.pending else b"*-1\r\n"
            self.server.pending = False
        else:
            result = b"-ERR unsupported\r\n"
        self.wfile.write(result)


class WakeupTests(unittest.TestCase):
    def setUp(self):
        self.request = dict(PATH_INFO="/api/v1/import",REQUEST_METHOD="POST")
        self.patch = patch.object(queue,"_RETRY_AT",0.0)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        env = patch.dict(os.environ,ERP_REDIS_URL="",ERP_REDIS_QUEUE="test")
        env.start()
        self.addCleanup(env.stop)

    def test_wire_protocol_dedup_and_reuse(self):
        try:
            server = socketserver.TCPServer(("127.0.0.1",0),Peer)
        except PermissionError:
            self.skipTest("loopback server unavailable")
        with server:
            server.pending = False
            server.commands = []
            t = threading.Thread(target=server.serve_forever,args=(0.02,),daemon=True)
            t.start()
            try:
                os.environ["ERP_REDIS_URL"]=f"redis://erp:p%40ss@127.0.0.1:{server.server_address[1]}/0"
                self.assertFalse(jobs.wake_after_commit(self.request,400))
                self.assertFalse(jobs.wake_after_commit(dict(self.request,REQUEST_METHOD="GET"),200))
                self.assertTrue(jobs.wake_after_commit(self.request,200))
                self.assertFalse(jobs.wake_after_commit(self.request,200))
                self.assertTrue(queue.wait_for_work(1))
                self.assertFalse(queue.wait_for_work(1))
                self.assertTrue(jobs.wake_after_commit(self.request,200))
                self.assertEqual(len(server.commands),5)
            finally:
                server.shutdown()
                t.join()

    def test_disabled_fallback_and_reconnect(self):
        with patch.object(queue.time,"sleep") as sleep,patch.object(queue,"_exchange",side_effect=[OSError("secret"),True]) as exchange:
            self.assertFalse(jobs.wake_after_commit(self.request,200))
            self.assertFalse(queue.wait_for_work())
            exchange.assert_not_called()
            os.environ["ERP_REDIS_URL"]="redis://example"
            with self.assertLogs(level="WARNING") as logs:
                self.assertFalse(jobs.wake_after_commit(self.request,200))
            self.assertNotIn("secret",str(logs.output))
            self.assertFalse(queue.wait_for_work())
            self.assertEqual(exchange.call_count,1)
            self.assertEqual(sleep.call_count,2)
            with patch.object(queue.time,"monotonic",return_value=queue._RETRY_AT+1):
                self.assertTrue(jobs.wake_after_commit(self.request,200))
