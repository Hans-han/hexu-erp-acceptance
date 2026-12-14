from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, Mapping

ACCESS_TOKEN_PATH = "/open_api/oauth2/access_token/"
REFRESH_TOKEN_PATH = "/open_api/oauth2/refresh_token/"

_PATH_KEYS: Dict[str, FrozenSet[str]] = {
    ACCESS_TOKEN_PATH: frozenset({"app_id", "secret", "auth_code"}),
    REFRESH_TOKEN_PATH: frozenset({"app_id", "secret", "refresh_token"}),
}
_GRANT_TYPES: Dict[str, str] = {
    ACCESS_TOKEN_PATH: "auth_code",
    REFRESH_TOKEN_PATH: "refresh_token",
}


def _valid_field(key: str, value: Any) -> bool:
    if key == "app_id":
        return type(value) is int and value > 0
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class OAuthProfile:
    name: str
    host: str
    callback_path: str
    port: int
    config_path: Path
    state_dir: Path
    label: str

    def token_payload(self, api_path: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
        if not isinstance(api_path, str) or api_path not in _PATH_KEYS or not isinstance(payload, Mapping):
            raise ValueError("invalid oauth request")
        expected = _PATH_KEYS[api_path]
        if frozenset(payload.keys()) != expected:
            raise ValueError("invalid payload keys")
        if not all(_valid_field(k, payload[k]) for k in expected):
            raise ValueError("invalid payload values")
        out: Dict[str, Any] = dict(payload)
        if self.name == "qianchuan":
            out["grant_type"] = _GRANT_TYPES[api_path]
        return out


_PROFILES: Dict[str, OAuthProfile] = {
    "marketing": OAuthProfile(
        name="marketing",
        host="api.oceanengine.com",
        callback_path="/auth/oceanengine/callback",
        port=18767,
        config_path=Path("/etc/hexu-marketing/app.json"),
        state_dir=Path("/var/lib/hexu-marketing"),
        label="巨量 Marketing API",
    ),
    "qianchuan": OAuthProfile(
        name="qianchuan",
        host="ad.oceanengine.com",
        callback_path="/auth/qianchuan/callback",
        port=18768,
        config_path=Path("/etc/hexu-qianchuan/app.json"),
        state_dir=Path("/var/lib/hexu-qianchuan"),
        label="巨量千川 Marketing API",
    ),
}


def get_profile(name: str = "marketing") -> OAuthProfile:
    if not isinstance(name, str) or name not in _PROFILES:
        raise ValueError("unknown oauth profile")
    return _PROFILES[name]
