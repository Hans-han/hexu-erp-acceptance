"""One request per systemd-accepted UNIX stream. No ERP imports or persistence."""
import json
import os
import resource
import sys

import llm_provider as llm


def _dispatch(raw):
    if len(raw) > llm._RELAY_BYTES or 'ERP_LLM_SOCKET' in os.environ:
        return {'error': 'invalid'}
    try:
        data = json.loads(raw.decode())
        if (not isinstance(data, dict) or set(data) != {'provider', 'model_id', 'api_key', 'messages'}
                or data['provider'] not in llm._RELAY_PROVIDERS
                or not isinstance(data['model_id'], str) or '://' in data['model_id']):
            return {'error': 'invalid'}
    except (ValueError, TypeError, RecursionError):
        return {'error': 'invalid'}
    try:
        # Revalidate credentials, messages and size. The existing HTTPS client
        # owns all hosts and paths and does not follow redirects or retry.
        return {'answer': llm.complete(**data)}
    except llm.ProviderError as exc:
        # Never put provider text, request values or exception details on the wire.
        code = next((k for k, text in llm._RELAY_ERRORS.items() if text == str(exc)), 'provider')
        return {'error': code}


def main():
    # A piped kernel core handler can ignore RLIMIT_CORE. Disable dumpability
    # before receiving any BYOK material and fail closed on Linux if this fails.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform == 'linux':
        import ctypes
        if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
            return 1
    try:
        result = _dispatch(sys.stdin.buffer.read(llm._RELAY_BYTES + 1))
        raw = json.dumps(result, ensure_ascii=False).encode()
        if len(raw) > llm._RELAY_BYTES:
            raw = b'{"error":"provider"}'
    except Exception:
        raw = b'{"error":"unavailable"}'
    try:
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()
    except OSError:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
