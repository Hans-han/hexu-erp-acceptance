"""Single-shot text completions. Providers and endpoints are server-controlled."""
import http.client
import json
import os
import re
from contextlib import closing

_PROVIDERS = {
    'openai': ('OpenAI', 'api.openai.com', '/v1/chat/completions'),
    'gemini': ('Gemini', 'generativelanguage.googleapis.com', '/v1beta/openai/chat/completions'),
    'deepseek': ('DeepSeek', 'api.deepseek.com', '/chat/completions'),
    'qwen': ('通义千问', 'dashscope.aliyuncs.com', '/compatible-mode/v1/chat/completions'),
}
_MAX_BYTES = 512 * 1024


class ProviderError(ValueError):
    """Only messages safe to show to ERP users."""


def _settings(provider):
    prefix = 'ERP_' + provider.upper()
    key = os.getenv(prefix + '_API_KEY', '')
    name = os.getenv(prefix + '_MODEL', '')
    if (re.fullmatch(r'[!-~]{1,4096}', key) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}', name)
            and key not in name and not name.startswith(('sk-', 'AIza'))):
        return key, name
    return '', ''


def models():
    choices = []
    for provider, (label, _, _) in _PROVIDERS.items():
        key, name = _settings(provider)
        choices.append(dict(id=provider, label=f'{label} · {name}' if name else label, configured=bool(key)))
    return choices


def complete(model, messages):
    if not isinstance(model, str) or model not in _PROVIDERS:
        raise ProviderError('请选择已支持的模型')
    key, name = _settings(model)
    if not key:
        raise ProviderError('所选模型未配置，请联系管理员')
    if not isinstance(messages, list) or not messages or any(
        not isinstance(m, dict) or set(m) != {'role', 'content'}
        or m['role'] not in ('system', 'user', 'assistant')
        or not isinstance(m['content'], str) or not m['content'].strip()
        for m in messages
    ):
        raise ProviderError('对话仅支持非空文本消息')
    _, host, path = _PROVIDERS[model]
    payload = dict(model=name, messages=messages, stream=False)
    payload['max_completion_tokens' if model == 'openai' else 'max_tokens'] = 2048
    headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key}
    try:
        body = json.dumps(payload, ensure_ascii=False).encode()
        if len(body) > _MAX_BYTES:
            raise ProviderError('对话过长，请缩小查询范围')
        # HTTPSConnection never follows redirects. Do not retry a potentially billed request.
        with closing(http.client.HTTPSConnection(host, timeout=25)) as conn:
            conn.request('POST', path, body=body, headers=headers)
            with conn.getresponse() as response:
                if response.status in (401, 403):
                    raise ProviderError('模型授权失败，请联系管理员检查密钥和模型权限')
                if response.status == 429:
                    raise ProviderError('模型请求受限，请稍后再试或检查额度')
                if response.status != 200:
                    raise ProviderError('模型请求失败，请检查所选模型及服务状态')
                raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ProviderError('模型响应过大，请缩小查询范围')
        choice = json.loads(raw)['choices'][0]
        if choice.get('finish_reason') not in (None, 'stop'):
            raise ProviderError('模型未返回完整回答，请缩小查询范围')
        answer = choice['message']['content']
        if not isinstance(answer, str) or not answer.strip() or key in answer:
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
