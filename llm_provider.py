"""Single-shot text completions with request-scoped BYOK credentials."""
import http.client
import json
import os
import re
import socket
from contextlib import closing

_PROVIDERS = {
    'deepseek': ('DeepSeek', 'api.deepseek.com', '/chat/completions', 'deepseek-flash'),
    'openai': ('OpenAI', 'api.openai.com', '/v1/chat/completions', 'gpt-5-mini'),
    'gemini': ('Gemini', 'generativelanguage.googleapis.com', '/v1beta/openai/chat/completions', 'gemini-4-hydrogen'),
    'qwen': ('通义千问', 'dashscope.aliyuncs.com', '/compatible-mode/v1/chat/completions', 'qwen-plus'),
}
_MAX_BYTES = 512 * 1024
_RELAY_BYTES = _MAX_BYTES + 16 * 1024  # JSON envelope and escaped API key
_RELAY_PROVIDERS = frozenset(('deepseek', 'openai'))
_RELAY_ERRORS = {
    'invalid': '模型请求参数无效，请核对模型和消息',
    'auth': '模型授权失败，请检查输入的 API Key 与模型权限',
    'quota': '模型请求受限，请稍后再试或检查账户额度',
    'timeout': '模型请求超时，请稍后再试',
    'provider': '模型请求失败，请检查所选模型 ID 及服务商状态',
    'unavailable': '模型转发服务暂不可用，请稍后再试',
}
_CTRL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


class ProviderError(ValueError):
    """Only messages safe to show to ERP users."""


def providers():
    if 'ERP_LLM_SOCKET' in os.environ:
        return {k: v for k, v in _PROVIDERS.items() if k in _RELAY_PROVIDERS}
    return dict(_PROVIDERS)


def models():
    return [
        dict(id=provider, label=label, default_model=default_model, configured=False)
        for provider, (label, _, _, default_model) in providers().items()
    ]


def validate_credentials(provider, model_id, api_key):
    if not isinstance(provider, str) or provider not in providers():
        raise ProviderError('请选择已支持的模型服务商')
    if not isinstance(api_key, str) or not re.fullmatch(r'[!-~]{1,4096}', api_key):
        raise ProviderError('请输入有效的 API Key（不含空白或控制字符）')
    if (not isinstance(model_id, str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}', model_id)
            or '://' in model_id
            or api_key in model_id or model_id == api_key
            or model_id.startswith(('sk-', 'AIza'))):
        raise ProviderError('请输入有效的模型 ID')


def _via_relay(path, provider, model_id, api_key, messages):
    # A single half-closed stream carries one request. Never retry or fall back
    # to direct HTTPS, even when the relay disconnects before sending an answer.
    if not os.path.isabs(path):
        raise ProviderError(_RELAY_ERRORS['unavailable'])
    try:
        request = dict(provider=provider, model_id=model_id, api_key=api_key, messages=messages)
        raw = json.dumps(request, ensure_ascii=False).encode()
        if len(raw) > _RELAY_BYTES:
            raise ProviderError('对话过长，请缩小查询范围')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(30)
            sock.connect(path)
            sock.sendall(raw)
            sock.shutdown(socket.SHUT_WR)
            with sock.makefile('rb') as stream:
                raw = stream.read(_RELAY_BYTES + 1)
        if len(raw) > _RELAY_BYTES:
            raise ProviderError('模型响应过大，请缩小查询范围')
        result = json.loads(raw.decode())
        if isinstance(result, dict) and set(result) == {'error'}:
            raise ProviderError(_RELAY_ERRORS[result['error']])
        if isinstance(result, dict) and set(result) == {'answer'}:
            answer = result['answer']
            if isinstance(answer, str) and answer.strip() and api_key not in answer:
                answer.encode()
                return answer.strip()
        raise ProviderError(_RELAY_ERRORS['unavailable'])
    except ProviderError:
        raise
    except TimeoutError:
        raise ProviderError(_RELAY_ERRORS['timeout']) from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise ProviderError(_RELAY_ERRORS['unavailable']) from None


def complete(provider, model_id, api_key, messages):
    validate_credentials(provider, model_id, api_key)
    if not isinstance(messages, list) or not messages or any(
        not isinstance(m, dict) or set(m) != {'role', 'content'}
        or m['role'] not in ('system', 'user', 'assistant')
        or not isinstance(m['content'], str) or not m['content'].strip()
        or _CTRL_RE.search(m['content']) or api_key in m['content']
        for m in messages
    ):
        raise ProviderError('对话仅支持非空文本消息，且不可包含密钥或控制字符')
    relay = os.environ.get('ERP_LLM_SOCKET')
    if relay is not None:
        return _via_relay(relay, provider, model_id, api_key, messages)
    _, host, path, _ = _PROVIDERS[provider]
    payload = dict(model=model_id, messages=messages, stream=False)
    payload['max_completion_tokens' if provider == 'openai' else 'max_tokens'] = 2048
    # Keep room for visible output within the relay's existing request budget.
    if provider == 'deepseek' and model_id == 'deepseek-flash':
        payload['thinking'] = {'type': 'disabled'}
    if provider == 'openai':
        payload['store'] = False
        if model_id == 'gpt-5-mini':
            payload['reasoning_effort'] = 'low'
    headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + api_key}
    try:
        body = json.dumps(payload, ensure_ascii=False).encode()
        if len(body) > _MAX_BYTES:
            raise ProviderError('对话过长，请缩小查询范围')
        # HTTPSConnection never follows redirects. Do not retry a potentially billed request.
        with closing(http.client.HTTPSConnection(host, timeout=25)) as conn:
            conn.request('POST', path, body=body, headers=headers)
            with conn.getresponse() as response:
                if response.status in (401, 403):
                    raise ProviderError(_RELAY_ERRORS['auth'])
                if response.status == 429:
                    raise ProviderError(_RELAY_ERRORS['quota'])
                if response.status != 200:
                    raise ProviderError(_RELAY_ERRORS['provider'])
                raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ProviderError('模型响应过大，请缩小查询范围')
        choice = json.loads(raw)['choices'][0]
        if choice.get('finish_reason') not in (None, 'stop'):
            raise ProviderError('模型未返回完整回答，请缩小查询范围')
        answer = choice['message']['content']
        if not isinstance(answer, str) or not answer.strip() or api_key in answer:
            raise ProviderError('未收到有效的模型文本回答')
        answer.encode('utf-8')
        return answer.strip()
    except ProviderError:
        raise
    except TimeoutError:
        raise ProviderError(_RELAY_ERRORS['timeout']) from None
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError,
            KeyError, IndexError, RecursionError):
        raise ProviderError('模型连接或响应异常，请稍后再试') from None
