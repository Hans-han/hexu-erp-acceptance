"""Qianchuan daily scheduler: run yesterday first, then bounded backfill."""
import argparse
import datetime as dt
import json
import os
import re
import stat
import sys
from pathlib import Path

import marketing_oauth as mo
import qc_collect as qc

DEFAULT_START_DAY_PATH = Path("/etc/hexu-qianchuan/start-day")
BACKFILL_WINDOW_DAYS = 7
MAX_BACKFILL_PER_RUN = 2
_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class ScheduleError(ValueError):
    """Safe error without credentials, IDs, or raw payloads."""


def _load_optional_start_day(start_day_path):
    path = Path(start_day_path)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise ScheduleError("无法读取启用起日配置") from None
    if not stat.S_ISREG(st.st_mode):
        raise ScheduleError("启用起日配置必须为常规文件")
    if st.st_mode & 0o037:
        raise ScheduleError("启用起日配置文件权限过宽")
    if st.st_uid not in (0, os.geteuid()):
        raise ScheduleError("启用起日配置文件属主无效")
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        raise ScheduleError("启用起日配置读取失败") from None
    if not _DAY_RE.fullmatch(raw):
        raise ScheduleError("启用起日格式无效，应为 YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        raise ScheduleError("启用起日日期无效") from None


def run_schedule(
    config_path=None,
    state_dir=None,
    agent_config_path=qc.DEFAULT_AGENT_CONFIG,
    start_day_path=DEFAULT_START_DAY_PATH,
    min_request_interval=qc.MIN_REQUEST_INTERVAL_SECONDS,
):
    profile = mo._PROFILE
    if profile.name != "qianchuan":
        raise ScheduleError("仅允许在千川模式下运行日调度")
    st_dir = Path(state_dir) if state_dir is not None else profile.state_dir
    yesterday = qc._beijing_today() - dt.timedelta(days=1)
    yesterday_str = yesterday.isoformat()

    y_res = qc.run_collect(
        day=yesterday_str,
        config_path=config_path,
        state_dir=st_dir,
        agent_config_path=agent_config_path,
        min_request_interval=min_request_interval,
    )

    start_day = _load_optional_start_day(start_day_path)
    backfilled = []
    if start_day is not None:
        days_dir = st_dir / "days"
        # Recent 7 completed natural days (yesterday is offset 0 and never repeated)
        for offset in range(1, BACKFILL_WINDOW_DAYS):
            if len(backfilled) >= MAX_BACKFILL_PER_RUN:
                break
            cand = yesterday - dt.timedelta(days=offset)
            if cand < start_day:
                break
            cand_str = cand.isoformat()
            if (days_dir / f"{cand_str}.json").exists():
                continue
            b_res = qc.run_collect(
                day=cand_str,
                config_path=config_path,
                state_dir=st_dir,
                agent_config_path=agent_config_path,
                min_request_interval=min_request_interval,
            )
            backfilled.append({"day": cand_str, "status": b_res["status"]})

    return {
        "yesterday": yesterday_str,
        "yesterday_status": y_res["status"],
        "backfilled": backfilled,
    }


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="千川日采集与自动补漏调度器")
    parser.parse_args(argv)
    try:
        res = run_schedule()
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except (ScheduleError, qc.CollectError, mo.OAuthError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("日调度执行失败", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
