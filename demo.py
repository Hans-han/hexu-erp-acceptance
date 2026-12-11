"""Start an isolated, writable demo and its internal scheduler on one machine."""
import fcntl
import os
import sys
import threading
import webbrowser
from wsgiref.simple_server import make_server

import server
import worker


def main():
    for name in ("ERP_ADMIN_PASSWORD", "ERP_FEED_DIR", "ERP_FEISHU_WEBHOOK", "ERP_FEISHU_SECRET"):
        os.environ.pop(name, None)
    os.environ.update(ERP_DEMO="1", ERP_SECURE_COOKIE="0",
                      ERP_DB=str(server.BASE / "data" / "demo.sqlite3"))
    server.initialize()
    with open(str(server.dbpath()) + ".demo.lock", "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            port = lock.read().strip()
            if port.isdigit():
                webbrowser.open("http://127.0.0.1:" + port)
            print("本机演示已经打开。")
            return
        with make_server("127.0.0.1", 0, server.application) as httpd:
            port = httpd.server_port
            lock.seek(0)
            lock.truncate()
            lock.write(str(port))
            lock.flush()
            url = f"http://127.0.0.1:{port}"
            stop = threading.Event()
            def scheduled():
                while not stop.is_set():
                    try:
                        worker.tick()
                    except Exception as exc:
                        print("定时任务未完成：", exc, file=sys.stderr)
                    stop.wait(60)
            threading.Thread(target=scheduled, daemon=True).start()
            print(f"禾序 ERP 演示已启动  {url}\n关闭本窗口，或按 Ctrl+C 停止。", flush=True)
            threading.Timer(0.25, lambda: webbrowser.open(url)).start()
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()


if __name__ == "__main__":
    main()
