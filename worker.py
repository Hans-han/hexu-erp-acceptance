"""Generate scheduled reports and import configured feed files."""
import argparse
import logging
import os
import report_wakeup
import threading
import time
import contextlib
import center
import jobs
import notifications
import server


def tick():
    db = server.connect()
    try:
        feed = os.environ.get("ERP_FEED_DIR")
        if feed:
            try:
                with db:
                    jobs.scan_feed(db, feed, split=True)
            except (ValueError, OSError) as err:
                logging.warning("数据接入目录未处理：%s", err)
        with db:
            db.execute("BEGIN IMMEDIATE")
            # Set the activation watermark before creating any reports due in this tick.
            notifications.register_activation(db,notifications.config(db)[0])
        with db:
            completed = jobs.execute_due(db, split=True)
        notifications.dispatch(db)
        return completed
    finally:
        db.close()


def collect_loop(once=False):
    while True:
        try:
            import rebate_source
            rebate_source.run_once()
            with contextlib.closing(server.connect()) as db:
                while center.process_one(db):
                    pass
        except Exception:
            if once:
                raise
            logging.error("平台采集任务异常，等待下轮检查")
        if once:
            return
        time.sleep(4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="处理一次到期任务并退出")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    server.initialize()
    if not server.demo_mode():
        if options.once:
            collect_loop(once=True)
        else:
            threading.Thread(target=collect_loop,daemon=True,name="platform-collector").start()
    while True:
        try:
            ids = tick()
            if ids:
                logging.info("已生成报表 %s", ids)
        except Exception:
            if options.once:
                raise
            logging.exception("定时任务出错，等待重试")
        if options.once:
            break
        report_wakeup.wait_for_work(60)


if __name__ == "__main__":
    main()
