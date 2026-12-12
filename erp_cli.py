"""禾序 ERP 的 HTTP 客户端。运行 python3 erp_cli.py --help 查看示例。"""
import argparse
from contextlib import contextmanager
import getpass
from http.cookiejar import CookieJar
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, Request


MAX_IMPORT_BYTES = 8 * 1024 * 1024


class ClientError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def checked_url(value):
    url = urlsplit(value)
    if (not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or url.path not in ("", "/")
            or any(ord(c) < 33 or c == "\\" for c in value)):
        raise ClientError("ERP 地址须为站点根地址，例如 https://erp.example.com")
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in
                                      ("localhost", "127.0.0.1", "::1")):
        raise ClientError("远程 ERP 连接须使用 HTTPS")
    if url.port == 0:
        raise ClientError("ERP 端口无效")
    return value.rstrip("/")


class Client:
    def __init__(self, base):
        self.base = checked_url(base)
        self.http = build_opener(NoRedirect(), HTTPCookieProcessor(CookieJar()))

    def request(self, path, *, query=None, data=None, headers=None):
        url = self.base + path
        if query:
            url += "?" + urlencode({k: v for k, v in query.items() if v is not None})
        fields = {"Accept": "application/json", **(headers or {})}
        body = None
        if data is not None:
            fields["Content-Type"] = "application/json"
            body = json.dumps(data, ensure_ascii=False, allow_nan=False,
                              separators=(",", ":")).encode()
        request = Request(url, data=body, headers=fields)
        try:
            with self.http.open(request, timeout=30) as response:
                if response.headers.get_content_type() != "application/json":
                    raise ClientError("ERP 未返回 JSON，请检查站点地址")
                return json.load(response)
        except HTTPError as error:
            with error:
                message = error.reason
                if error.headers.get_content_type() == "application/json":
                    try:
                        detail = json.loads(error.read(8192))
                        if isinstance(detail, dict):
                            message = detail.get("error", message)
                    except (ValueError, UnicodeError):
                        pass
                raise ClientError(f"HTTP {error.code} · {message}") from None

    @contextmanager
    def session(self, username, demo=False, *, password=None):
        if demo:
            if urlsplit(self.base).hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ClientError("--demo 仅适用于本机演示库")
            credentials = {"demo": True}
        else:
            if not username:
                raise ClientError("请设置 --user 或 ERP_CLI_USER，本机演示可使用 --demo")
            if password is None:
                password = os.getenv("ERP_CLI_PASSWORD")
            if not password:
                if not sys.stdin.isatty():
                    raise ClientError("非交互查询需要设置 ERP_CLI_PASSWORD")
                password = getpass.getpass("ERP 密码：")
            credentials = {"username": username, "password": password}
        receipt = self.request("/api/login", data=credentials)
        if not isinstance(receipt, dict) or not receipt.get("authenticated") or not receipt.get("csrf"):
            raise ClientError("ERP 未返回有效会话")
        try:
            yield receipt
        finally:
            try:
                self.request("/api/logout", data={}, headers={"X-CSRF-Token": receipt["csrf"]})
            except (ClientError, OSError, ValueError):
                print("未能确认退出登录，会话将在服务端到期。", file=sys.stderr)


def import_payload(path):
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_IMPORT_BYTES + 1)
    else:
        with open(path, "rb") as source:
            raw = source.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise ClientError("导入文件超过 8 MiB，请按业务批次拆分")
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeError) as error:
        raise ClientError("文件须为 UTF-8 JSON") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("kind"), str) or not isinstance(payload.get("rows"), list):
        raise ClientError("导入 JSON 须含 kind 字符串和 rows 数组")
    return payload


def summary(client, command, offset=0):
    """Share the browser's report cutoffs and integer amounts with the DM bot."""
    if command == "pending":
        return client.request("/api/trade/claims", query={"offset": offset})
    if command == "overview":
        report = client.request("/api/trade/overview")
        return {k: report[k] for k in ("net_sales", "receivable", "payable", "missing_retail", "order_count")}
    if command == "alerts":
        report = client.request("/api/ads/report")
        fields = ("client", "balance", "average", "days_left", "balance_date", "status")
        rows = [{k: row[k] for k in fields} for row in report["clients"]
                if row["status"] not in ("正常", "暂无消耗", "消耗日未开户")]
        return {"date": report["date"], "balance_date": report["balance_date"], "rows": rows}
    raise ClientError("未知汇总指令")


def run(args):
    client = Client(args.url or os.getenv("ERP_URL", "http://127.0.0.1:8765"))
    if args.command == "sheet-import":
        from feishu_sheet_import import import_range
        return import_range(args, client)
    if args.command == "health":
        return client.request("/healthz")
    if args.command == "import":
        token = os.getenv("ERP_IMPORT_TOKEN")
        if not token:
            raise ClientError("请设置 ERP_IMPORT_TOKEN")
        return client.request("/api/v1/import", data=import_payload(args.file),
                              headers={"Authorization": "Bearer " + token})
    with client.session(args.user or os.getenv("ERP_CLI_USER"), args.demo) as identity:
        if args.command in ("pending", "alerts", "overview"):
            return summary(client, args.command, getattr(args, "offset", 0))
        if args.command == "product-add":
            return client.request("/api/products/list",
                                  data={"sku": args.sku, "name": args.name, "brand": args.brand},
                                  headers={"X-CSRF-Token": identity["csrf"]})
        if args.command == "product-get":
            return client.request("/api/products/detail", query={"sku": args.sku})
        if args.command == "orders":
            return client.request("/api/trade/orders", query={
                "q": args.query, "group_code": args.group, "order_no": args.order_no,
                "sku": args.sku, "limit": args.limit, "offset": args.offset})
        stock = client.request("/api/trade/stock", query={"sku": args.sku})
        if args.sku:
            stock["rows"] = [r for r in stock["rows"] if r["sku"] == args.sku]
        return stock


def main(argv=None):
    parser = argparse.ArgumentParser(description="禾序 ERP 命令行，结果以 JSON 输出，错误写入 stderr。",
        epilog="示例：python3 erp_cli.py --demo orders --query GR-001；"
               "python3 erp_cli.py import batch.json。金额单位为整数分。")
    parser.add_argument("--url",
                        help="ERP 根地址，默认读取 ERP_URL")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument("--user", help="ERP 岗位账号，默认读取 ERP_CLI_USER")
    auth.add_argument("--demo", action="store_true", help="使用本机演示账号")
    sub = parser.add_subparsers(dest="command", required=True)
    from feishu_sheet_import import add_arguments
    add_arguments(sub)
    sub.add_parser("bot", help="启动飞书机器人，使用独立只读账号和飞书授权")
    sub.add_parser("bot-check", help="检查只读账号及飞书机器人配置，输出分项 JSON 结果")
    sub.add_parser("health", help="检查 ERP 健康状态")
    sub.add_parser("overview", help="累计订单与往来余额")
    sub.add_parser("alerts", help="广告余额、共享钱包与数据缺失提醒")
    sub.add_parser("pending", help="待认领订单行").add_argument("--offset", type=int, default=0)
    orders = sub.add_parser("orders", help="按条件分页查询订单")
    for key, text in (("query", "关键词"), ("group", "团号"), ("order-no", "订单号"), ("sku", "商品编码")):
        orders.add_argument("--" + key, help=text)
    orders.add_argument("--offset", type=int, default=0, help="起始位置，传上次返回的 next_offset")
    orders.add_argument("--limit", type=int, default=50, help="每页 1 至 200 行")
    sub.add_parser("stock", help="查询库存").add_argument("--sku", help="按 SKU 精确筛选")
    create = sub.add_parser("product-add", help="新建 SKU 商品档案")
    create.add_argument("--sku", required=True, help="唯一商品编码")
    create.add_argument("--name", required=True, help="商品名称")
    create.add_argument("--brand", default="", help="品牌")
    sub.add_parser("product-get", help="按 SKU 查询商品档案、修订与资料").add_argument("--sku", required=True)
    sub.add_parser("import", help="以机器接口令牌导入一个业务批次").add_argument("file", help="含 kind、rows 的 JSON 文件，- 表示标准输入")
    try:
        args = parser.parse_args(argv)
        if args.command in ("bot", "bot-check"):
            if args.url is not None or args.user is not None or args.demo:
                parser.error("bot 使用 ERP_URL 和 ERP_FEISHU_ERP_USER、ERP_FEISHU_ERP_PASSWORD 独立授权")
            if args.command == "bot-check":
                from lark_preflight import main as check_main
                return check_main()
            from feishu_bot import main as bot_main
            return bot_main([])
        if args.command in ("import","sheet-import") and (args.user is not None or args.demo):
            parser.error("机器导入使用 ERP_IMPORT_TOKEN 认证")
        result = run(args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ClientError, URLError, OSError, ValueError) as error:
        print(f"ERP CLI · {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
