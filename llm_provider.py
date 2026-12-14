"""Single-shot text completions with request-scoped BYOK credentials."""
import http.client
import json
import re
from contextlib import closing

_PROVIDERS = {
    'deepseek': ('DeepSeek', 'api.deepseek.com', '/chat/completions', 'deepseek-flash'),
    'openai': ('OpenAI', 'api.openai.com', '/v1/chat/completions', 'gpt-5-mini'),
    'gemini': ('Gemini', 'generativelanguage.googleapis.com', '/v1beta/openai/chat/completions', 'gemini-4-hydrogen'),
    'qwen': ('通义千问', 'dashscope.aliyuncs.com', '/compatible-mode/v1/chat/completions', 'qwen-plus'),
}
_MAX_BYTES = 512 * 1024
_CTRL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


class ProviderError(ValueError):
    """Only messages safe to show to ERP users."""


def providers():
    return dict(_PROVIDERS)


def models():
    return [
        dict(id=provider, label=label, default_model=default_model, configured=False)
        for provider, (label, _, _, default_model) in _PROVIDERS.items()
    ]


def validate_credentials(provider, model_id, api_key):
    if not isinstance(provider, str) or provider not in _PROVIDERS:
        raise ProviderError('请选择已支持的模型服务商')
    if not isinstance(api_key, str) or not re.fullmatch(r'[!-~]{1,4096}', api_key):
        raise ProviderError('请输入有效的 API Key（不含空白或控制字符）')
    if (not isinstance(model_id, str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}', model_id)
            or api_key in model_id or model_id == api_key
            or model_id.startswith(('sk-', 'AIza'))):
        raise ProviderError('请输入有效的模型 ID')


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
    _, host, path, _ = _PROVIDERS[provider]
    payload = dict(model=model_id, messages=messages, stream=False)
    payload['max_completion_tokens' if provider == 'openai' else 'max_tokens'] = 2048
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
                    raise ProviderError('模型授权失败，请检查输入的 API Key 与模型权限')
                if response.status == 429:
                    raise ProviderError('模型请求受限，请稍后再试或检查账户额度')
                if response.status != 200:
                    raise ProviderError('模型请求失败，请检查所选模型 ID 及服务商状态')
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
        raise ProviderError('模型请求超时，请稍后再试') from None
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError,
            KeyError, IndexError, RecursionError):
        raise ProviderError('模型连接或响应异常，请稍后再试') from None
