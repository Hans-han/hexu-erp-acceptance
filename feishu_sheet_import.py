"""Read an explicit Feishu spreadsheet range and submit it to the ERP import API."""
import csv
import hashlib
import io
import json
import os
import re
import subprocess

import jobs
from feishu_bot import lark_env


def column_index(letters):
    value = 0
    for letter in letters:
        value = value * 26 + ord(letter) - 64
    return value


def coordinates(a1):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6}):([A-Z]{1,3})([1-9][0-9]{0,6})", a1)
    if not match:
        raise ValueError("请指定含表头和数据的矩形范围，例如 A1:E2")

    left, top, right, bottom = match.groups()
    return int(top), column_index(left), int(bottom), column_index(right)


def encode_records(kind, grid, first_row):
    """Use the same CSV field and integer checks as the server; preserve identifiers as text."""
    columns = grid[0]
    if not all(isinstance(key, str) and key in jobs.FIELDS[kind] for key in columns):
        raise ValueError("表头与该类型的 ERP 模板不符")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(columns)
    for number, cells in enumerate(grid[1:], first_row + 1):
        values = []
        for key, value in zip(columns, cells):
            if value is None or isinstance(value, str):
                values.append(value)
            elif key in jobs.INTEGER and type(value) is int:
                values.append(value)
            else:
                raise ValueError(f"第 {number} 行 {key} 的类型不符：编号与 ISO 日期列须使用文本，金额为整数分")
        writer.writerow(values)
    records = []
    for number, data in jobs.normalized_rows(kind, buf.getvalue()):
        for key in ("date", "start_date", "ordered_on", "status_on", "occurred_on", "paid_on"):
            if key in data:
                jobs.parse_day(data[key])
        primary = jobs.FIELDS[kind][0]
        if data[primary].casefold() in {"合计","总计","小计","total","subtotal","grand total"}:
            raise ValueError(f"第 {first_row+number-1} 行是合计行，请仅选择业务明细")
        if "refund_amounts" in data:
            try:
                amounts = json.loads(data["refund_amounts"])
            except ValueError:
                amounts = None
            if not isinstance(amounts, dict) or not all(type(x) is int and x >= 0 for x in amounts.values()):
                raise ValueError(f"第 {first_row+number-1} 行的 refund_amounts 须为按售后来源号填写的整数分 JSON 对象")
            data["refund_amounts"] = amounts
        records.append(data)
    if not records:
        raise ValueError("指定范围没有有效业务行")
    return {"kind":kind, "rows":records}


def add_arguments(sub):
    parser = sub.add_parser("sheet-import", help="读取指定飞书电子表格区域，默认仅预览")
    parser.add_argument("--spreadsheet-token", required=True, help="指定电子表格的标识")
    parser.add_argument("--sheet-id", required=True, help="指定工作表标识")
    parser.add_argument("--range", required=True, help="包含一行 ERP 模板表头的矩形范围，例如 A1:E2")
    parser.add_argument("--kind", required=True, choices=tuple(jobs.FIELDS))
    parser.add_argument("--apply", action="store_true", help="将校验通过的业务行发送至 ERP")
    parser.add_argument("--expect-digest", help="提交时提供先前预览的批次摘要")
    parser.add_argument("--preview-token", help="提交时使用 ERP 返回的预览凭证")
    parser.add_argument("--revision-id", help="消耗纠正批次号，8–100 位英文字母、数字、短横线或下划线")
    parser.add_argument("--revision-reason", help="消耗纠正原因，须与修订批次号同时提供")


def read_range(token, sheet_id, a1, bounds):
    if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value) for value in (token, sheet_id)):
        raise ValueError("请提供工作簿和工作表的标识")
    # cells-get returns display strings for numeric cells. This endpoint retains native
    # numbers and strings; Formula mode also lets us reject formulas before posting.
    selected = sheet_id + "!" + a1
    path = "/open-apis/sheets/v2/spreadsheets/" + token + "/values/" + selected
    cmd = ["lark-cli", "api", "GET", path, "--as", "user", "--json",
           "--params", json.dumps({"valueRenderOption":"Formula"})]
    try:
        res = subprocess.run(cmd, env=lark_env(), capture_output=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError("飞书读取超时，可以重试或缩小范围") from None
    if res.returncode:
        raise ValueError("飞书读取失败，请核对工作簿、工作表、电子表格读取权限和本机 CLI 登录状态")
    result = json.loads(res.stdout)
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ValueError("飞书未确认读取成功")
    data = result.get("data")
    if not isinstance(data, dict) or data.get("spreadsheetToken") != token:
        raise ValueError("飞书返回工作簿不符")
    area = data.get("valueRange")
    if not isinstance(area, dict) or area.get("majorDimension") != "ROWS" or area.get("range") != selected:
        raise ValueError("飞书实际返回范围与选择不符，请指定精确范围")
    if any(section.get("has_more") or section.get("truncated") or section.get("complete") is False
           for section in (result, data, area)):
        raise ValueError("飞书数据已截断，请缩小范围")
    top, left, bottom, right = bounds
    grid = area.get("values")
    if not isinstance(grid, list) or len(grid) != bottom-top+1:
        raise ValueError("飞书返回数据缺行")
    for row in grid:
        if not isinstance(row, list) or len(row) != right-left+1:
            raise ValueError("飞书返回数据缺列")
        if any(isinstance(v, (dict, list)) or (isinstance(v, str) and v.lstrip().startswith("=")) for v in row):
            raise ValueError("导入单元格应为固定值，请将公式或复合字段转为值")
    return grid, area.get("revision")


def import_range(args, client):
    a1 = args.range.upper()
    bounds = coordinates(a1)
    top, left, bottom, right = bounds
    if not 1 <= bottom-top <= jobs.ROW_LIMIT or not 1 <= right-left+1 <= len(jobs.FIELDS[args.kind]):
        raise ValueError("范围须覆盖模板列、一行表头和 1 至 10000 行数据")
    token = os.getenv("ERP_IMPORT_TOKEN")
    preview_token = getattr(args, "preview_token", None)
    revision_id = getattr(args, "revision_id", None)
    reason = getattr(args, "revision_reason", None)
    if args.apply and not token:
        raise ValueError("入库需要 ERP_IMPORT_TOKEN")
    if args.apply and (not preview_token or not args.expect_digest):
        raise ValueError("请先在已配置 ERP_IMPORT_TOKEN 的环境预览，再提供 --expect-digest 和 --preview-token")
    if not args.apply and preview_token is not None:
        raise ValueError("--preview-token 仅用于 --apply")
    if revision_id is not None or reason is not None:
        if (args.kind != "spend" or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", revision_id or "")
                or not reason or not 1 <= len(reason.strip()) <= 200):
            raise ValueError("仅消耗可纠正，须填写 8–100 位修订编号和 1–200 字原因")
    grid, revision = read_range(args.spreadsheet_token, args.sheet_id, a1, bounds)
    payload = encode_records(args.kind, grid, top)
    if revision_id:
        payload.update(revision_id=revision_id, revision_reason=reason.strip())
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()
    digest = hashlib.sha256(canonical).hexdigest()
    if args.expect_digest is not None and args.expect_digest != digest:
        raise ValueError("业务数据与预览摘要不同，请重新核对")
    report = {"mode":"apply" if args.apply else "preview", "range":a1, "kind":args.kind,
              "row_count":len(payload["rows"]), "digest":digest, "spreadsheet_revision":revision}
    if revision_id:
        report.update(revision_id=revision_id, revision_reason=reason.strip())
    if token and client is not None:
        # A legacy server would ignore preview=True and import the rows immediately.
        capabilities = client.request("/api/openapi.json")
        if not isinstance(capabilities, dict) or capabilities.get("x-import-preview") is not True:
            raise ValueError("ERP 服务不支持安全预览，未发送本批数据，请先升级")
        headers = {"Authorization":"Bearer "+token}
        if args.apply:
            # The user must preview again on conflict. Never refresh the server token here.
            report["receipt"] = client.request("/api/v1/import", data=dict(payload, preview_token=preview_token),
                                               headers=headers)
        else:
            result = client.request("/api/v1/import", data=dict(payload, preview=True), headers=headers)
            if not isinstance(result, dict) or not result.get("preview_token"):
                raise ValueError("ERP 未返回预览凭证，请核对服务版本")
            report["preview_token"] = result["preview_token"]
            for key in ("duplicate", "conflicts", "examples"):
                if key in result:
                    report[key] = result[key]
    elif args.apply:
        raise ValueError("提交需要连接 ERP")
    else:
        report["local_only"] = True
    return report
