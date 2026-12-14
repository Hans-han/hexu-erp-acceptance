"""广告 ERP 离线接入进度检查器。"""

from typing import Any, Dict, Optional, Tuple

_STEPS: Tuple[Tuple[str, str, str], ...] = (
    (
        "enterprise_verified",
        "企业认证未通过，请先完成企业主体认证。",
        "企业认证状态未知，请核实企业主体认证状态。",
    ),
    (
        "app_approved",
        "应用审批未通过，请等待或重新提交应用审核。",
        "应用审批状态未知，请确认应用审核结果。",
    ),
    (
        "read_scope",
        "未获得只读权限，请在应用权限中开启只读权限。",
        "只读权限状态未知，请核对应用权限配置。",
    ),
    (
        "account_authorized",
        "目标广告账户未授权，请完成广告账户授权绑定。",
        "目标广告账户授权状态未知，请确认账户授权情况。",
    ),
    (
        "token_valid",
        "访问凭证无效或已过期，请重新授权获取有效凭证。",
        "访问凭证状态未知，请检查凭证是否有效。",
    ),
    (
        "report_reconciled",
        "真实报表核对未通过，请核查接口返回与账目数据。",
        "真实报表核对状态未知，请先完成真实报表核对。",
    ),
)

_STEP_KEYS = frozenset(step for step, _, _ in _STEPS)
_ALLOWED_KEYS = _STEP_KEYS | frozenset({"business_code"})


def _validate_facts(facts: Any) -> None:
    if type(facts) is not dict:
        raise ValueError("输入参数必须为普通字典。")

    for key, value in facts.items():
        if type(key) is not str or key not in _ALLOWED_KEYS:
            raise ValueError("输入包含未知或非法字段。")

        if key == "business_code":
            if value is not None and (type(value) is bool or not isinstance(value, int)):
                raise ValueError("业务码字段类型无效。")
        else:
            if value is not None and type(value) is not bool:
                raise ValueError("状态字段值类型无效。")


def assess(facts: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """按固定顺序检查广告 ERP 接入前置条件并返回当前进度状态。"""
    _validate_facts(facts)

    states: Dict[str, Optional[bool]] = {
        step: facts.get(step, None) for step, _, _ in _STEPS
    }
    business_code: Optional[int] = facts.get("business_code", None)

    if business_code == 40104:
        states["token_valid"] = False
    elif business_code is not None and business_code != 0:
        states["report_reconciled"] = False

    for step, blocked_message, unknown_message in _STEPS:
        value = states[step]
        if value is False:
            message = blocked_message
            if step == "token_valid" and business_code == 40104:
                message = (
                    "返回业务码 40104，本次凭证检查异常："
                    "请先检查是否已传入访问凭证，再核对凭证有效性。"
                )
            return {
                "status": "blocked",
                "step": step,
                "message": message,
            }
        if value is None:
            return {
                "status": "unknown",
                "step": step,
                "message": unknown_message,
            }

    return {
        "status": "ready",
        "step": None,
        "message": "所填接入条件均已核对通过。",
    }
