"""Optional read-only Feishu cards. Links always start a separate web login."""
from datetime import date
import os
from urllib.parse import urlencode

from erp_cli import checked_url, ClientError

VIEWS = {
    "ads": "广告消耗", "rebates": "返点", "advances": "垫款",
    "inventory": "库存", "orders": "订单", "dashboard": "经营总览",
    "settlements": "应收应付", "supplier": "品牌原单", "fulfillment": "认领与配额",
    "products": "商品资料", "mobile": "工作台",
}


def link(origin, view, detail=None):
    params = {"view": view}
    for field in ("date", "balance_date"):
        value = detail.get(field) if isinstance(detail, dict) else None
        if isinstance(value, str):
            try:
                if date.fromisoformat(value).isoformat() == value:
                    params[field] = value
            except ValueError:
                pass
    return origin + "/auth/feishu/start?" + urlencode(params)


def button(label, url, primary):
    return {"tag": "column", "width": "weighted", "weight": 1, "elements": [{
        "tag": "button", "width": "fill", "type": "primary_filled" if primary else "default",
        "text": {"tag": "plain_text", "content": label},
        "behaviors": [{"type": "open_url", "default_url": url}],
    }]}


def render(text, view=None, detail=None):
    """Fail closed to text when the operator has not configured a secure site."""
    if os.getenv("ERP_FEISHU_CARDS") != "1":
        return text
    try:
        origin = checked_url(os.getenv("ERP_FEISHU_WEB_URL", ""))
    except (ValueError, ClientError):
        return text
    if not origin.startswith("https://") or any(c in origin for c in "?#%"):
        return text
    title = "禾序 ERP · " + VIEWS.get(view, "业务助手")
    buttons = [button("打开工作台", link(origin, "mobile"), view not in VIEWS)]
    if view in VIEWS:
        buttons.insert(0, button("查看" + VIEWS[view], link(origin, view, detail), True))
    # Never interpolate ERP data into Markdown, card actions or notification previews.
    return {
        "schema": "2.0",
        "config": {"width_mode": "default", "enable_forward": False,
                   "summary": {"content": "禾序 ERP · 只读查询"}},
        "header": {"template": "blue", "title": {"tag": "plain_text", "content": title}},
        "body": {"elements": [
            {"tag": "div", "text": {"tag": "plain_text", "content": text}},
            {"tag": "column_set", "flex_mode": "none", "columns": buttons},
        ]},
    }
