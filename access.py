"""Write capabilities for operational and finance job assignments."""
OPERATIONS = {
    "trade": {"claims","quotas","rules","window","gifts","order-time","groups","items","orders","stock","status"},
    "ads": {"accounts","spend","wallets","limits"},
    "jobs": {"group-schedules","schedule"},
}
FINANCE = {
    "trade": {"refunds","payments","retail-price","dispatch-reversals"},
    "ads": {"profits","allocations","policies","confirmations","advances","repayments","deposits","deposit-applications","deposit-adjustments"},
    "supplier": {"import","link"},
}


def permits(role, path, data):
    if path in ("/api/assistant","/api/ads/profit-preview","/api/employee/feishu","/api/employee/feishu/send"):
        return role in ("admin","editor","viewer","operations","finance")
    if path=="/api/reconcile":
        return role in ("admin","finance","operations","editor")
    if path=="/api/rebate-source":
        return role=="admin"
    if path in ("/api/credit","/api/agency-statements","/api/rebate-contracts"):
        return role in ("admin","finance")
    if path=="/api/center":
        return role=="admin"
    if path in ("/api/finance-control","/api/reconcile/post-review","/api/ad-check","/api/ad-readiness"):
        return role in ("admin","finance")
    if path.startswith("/api/staff") or path=="/api/notifications/resolve":
        return role=="admin"
    if path=="/api/logout" or role in ("admin","editor"):
        return True
    if role not in ("operations","finance"):
        return False
    if path=="/api/jobs/import":
        allowed=("orders","stock","accounts","wallets","spend") if role=="operations" else ("payments","refunds","retail")
        return data.get("kind") in allowed
    if path=="/api/jobs/generate":
        return data.get("kind") in (("orders","ads") if role=="operations" else ("orders","ads","brand","customer"))
    parts=path.strip("/").split("/")
    if len(parts)>=2 and parts[1]=="products":
        return role=="operations"
    if len(parts)!=3:
        return False
    matrix=OPERATIONS if role=="operations" else FINANCE
    return parts[2] in matrix.get(parts[1],set())
