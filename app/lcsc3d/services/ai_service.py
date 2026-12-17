"""User-configured AI service: OpenAI-compatible and Anthropic-compatible APIs.

The API key is only placed in request headers. It is never logged, included in
error messages or written to diagnostic bundles.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import time
from urllib.parse import urlsplit, urlunsplit
import urllib.request

import urllib3

from lcsc3d.core.app_settings import get_preferences
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.services.http import connection_pool

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
REQUEST_TIMEOUT = 30
ANTHROPIC_VERSION = '2023-06-01'
THINKING_BUDGETS = {'low': 1024, 'medium': 2048, 'high': 4096}


class AIServiceError(Exception):
    def __init__(self, message, code='ai_error'):
        super().__init__(str(message))
        self.ai_code = code


@dataclass(frozen=True)
class AIService:
    kind: str  # 'openai' or 'anthropic'
    base_url: str
    endpoint: str
    model: str
    api_key: str
    thinking: str = 'off'
    auto_detected: bool = False


def normalize_base_url(value):
    url = value.strip() if isinstance(value, str) else ''
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise AIServiceError(ui_text('接口地址无效'), 'invalid_config') from exc
    if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username
            or parsed.password or any(ord(c) <= 32 for c in url)):
        raise AIServiceError(ui_text('接口地址需为 http(s) 地址，且不能包含账号或空格'), 'invalid_config')
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip('/'), parsed.query, ''))


def detect_kind(service_type, base_url):
    if service_type in ('openai', 'anthropic'):
        return service_type
    parsed = urlsplit(base_url)
    host = (parsed.hostname or '').lower()
    path = parsed.path.lower().rstrip('/')
    if 'anthropic' in host or path.endswith('/messages'):
        return 'anthropic'
    return 'openai'


def build_endpoint(kind, base_url):
    parsed = urlsplit(base_url)
    path = parsed.path.rstrip('/')
    if kind == 'anthropic':
        if path.endswith('/messages'):
            target = path
        elif path.endswith('/v1'):
            target = path + '/messages'
        else:
            target = path + '/v1/messages'
    else:
        if path.endswith('/chat/completions'):
            target = path
        elif path:
            target = path + '/chat/completions'
        else:
            target = '/v1/chat/completions'
    return urlunsplit((parsed.scheme, parsed.netloc, target, parsed.query, ''))


def resolve(preferences=None):
    preferences = preferences or get_preferences()
    if not preferences.ai_base_url or not preferences.ai_model or not preferences.ai_api_key:
        raise AIServiceError(ui_text('请先配置 AI 服务的接口地址、模型名称和 API Key'), 'invalid_config')
    base_url = normalize_base_url(preferences.ai_base_url)
    kind = detect_kind(preferences.ai_service_type, base_url)
    return AIService(kind, base_url, build_endpoint(kind, base_url), preferences.ai_model,
                     preferences.ai_api_key, preferences.ai_thinking_level,
                     preferences.ai_service_type == 'auto')


def configuration_state(preferences=None):
    """Return (configured, kind, auto_detected); incomplete input never raises."""
    preferences = preferences or get_preferences()
    kind = None
    if preferences.ai_base_url:
        try:
            kind = detect_kind(preferences.ai_service_type, normalize_base_url(preferences.ai_base_url))
        except AIServiceError:
            kind = None
    configured = bool(kind and preferences.ai_model and preferences.ai_api_key)
    return configured, kind, preferences.ai_service_type == 'auto'


def service_label(kind):
    return ui_text('Anthropic 兼容') if kind == 'anthropic' else ui_text('OpenAI 兼容')


def _system_proxy(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    if host in ('localhost', '127.0.0.1', '::1') or urllib.request.proxy_bypass(host):
        return None
    return urllib.request.getproxies().get(parsed.scheme)


def _payload(service, messages, max_tokens):
    if service.kind == 'anthropic':
        system = '\n'.join(item['content'] for item in messages if item['role'] == 'system')
        payload = {'model': service.model, 'max_tokens': max_tokens,
                   'messages': [item for item in messages if item['role'] != 'system']}
        if system:
            payload['system'] = system
        if service.thinking != 'off':
            budget = THINKING_BUDGETS.get(service.thinking, 1024)
            payload['thinking'] = {'type': 'enabled', 'budget_tokens': budget}
            payload['max_tokens'] = max(max_tokens, budget + 1024)
        headers = {'x-api-key': service.api_key, 'anthropic-version': ANTHROPIC_VERSION,
                   'content-type': 'application/json'}
    else:
        payload = {'model': service.model, 'messages': messages}
        if service.thinking != 'off':
            payload['reasoning_effort'] = service.thinking
        headers = {'Authorization': 'Bearer ' + service.api_key, 'Content-Type': 'application/json'}
    headers.update({'Accept': 'application/json', 'Accept-Encoding': 'identity',
                    'User-Agent': 'LCSC3D-ai/1.0'})
    return payload, headers


def _error_detail(raw):
    try:
        data = json.loads(raw[:65536].decode('utf-8', errors='replace'))
    except ValueError:
        return ''
    if not isinstance(data, dict):
        return ''
    error = data.get('error')
    for candidate in ((error.get('message') if isinstance(error, dict) else error),
                      data.get('message'), data.get('detail')):
        if isinstance(candidate, str) and candidate.strip():
            return ' '.join(candidate.split())[:160]
    return ''


def _http_error(status, detail):
    if status == 401:
        base = ui_text('API Key 无效或已过期（HTTP 401）')
    elif status == 403:
        base = ui_text('API Key 无访问权限（HTTP 403）')
    elif status == 404:
        base = ui_text('接口地址或模型不存在（HTTP 404）')
    elif status == 429:
        base = ui_text('请求过于频繁或额度不足（HTTP 429）')
    else:
        base = ui_message('AI 服务返回错误 HTTP {0}', status)
    if detail:
        return ui_message('{0}：{1}', base, detail)
    return base


def _post(service, messages, max_tokens, timeout):
    payload, headers = _payload(service, messages, max_tokens)
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    try:
        response = connection_pool(_system_proxy(service.endpoint)).request(
            'POST', service.endpoint, body=body, headers=headers, preload_content=False, redirect=False,
            timeout=urllib3.Timeout(connect=min(8, timeout), read=timeout), retries=False)
    except urllib3.exceptions.TimeoutError as exc:
        raise AIServiceError(ui_text('无法连接 AI 服务：请求超时'), 'timeout') from exc
    except urllib3.exceptions.HTTPError as exc:
        raise AIServiceError(ui_text('无法连接 AI 服务：网络错误'), 'network') from exc
    try:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib3.exceptions.HTTPError as exc:
        raise AIServiceError(ui_text('无法连接 AI 服务：读取响应失败'), 'network') from exc
    finally:
        response.release_conn()
    if len(raw) > MAX_RESPONSE_BYTES:
        raise AIServiceError(ui_text('AI 服务响应过大'), 'parse')
    if not 200 <= response.status < 300:
        raise AIServiceError(_http_error(response.status, _error_detail(raw)), 'http')
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as exc:
        raise AIServiceError(ui_text('AI 服务返回了无法解析的数据'), 'parse') from exc
    if not isinstance(data, dict):
        raise AIServiceError(ui_text('AI 服务返回了无法解析的数据'), 'parse')
    return data


def _extract_text(kind, data):
    if kind == 'anthropic':
        blocks = data.get('content')
        if isinstance(blocks, list):
            texts = [block.get('text') for block in blocks
                     if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str)]
            return '\n'.join(text.strip() for text in texts if text.strip()).strip()
        return ''
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ''
    message = choices[0].get('message')
    if isinstance(message, dict):
        content = message.get('content')
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            texts = [part.get('text') for part in content
                     if isinstance(part, dict) and isinstance(part.get('text'), str)]
            return '\n'.join(text.strip() for text in texts if text.strip()).strip()
    text = choices[0].get('text')
    return text.strip() if isinstance(text, str) else ''


def chat(preferences, messages, *, max_tokens=1024, timeout=60):
    service = resolve(preferences)
    try:
        data = _post(service, messages, max_tokens, timeout)
    except AIServiceError as exc:
        exc.service_kind = service.kind
        raise
    text = _extract_text(service.kind, data)
    if not text:
        raise AIServiceError(ui_text('AI 服务返回了空响应'), 'empty')
    return text


def test_connection(preferences=None, timeout=REQUEST_TIMEOUT):
    service = resolve(preferences)
    started = time.monotonic()
    try:
        data = _post(service, [{'role': 'user', 'content': 'Reply with OK.'}], 64, timeout)
    except AIServiceError as exc:
        exc.service_kind = service.kind
        raise
    text = _extract_text(service.kind, data)
    if not text:
        raise AIServiceError(ui_text('连接成功，但模型未返回文本内容'), 'empty')
    parsed = urlsplit(service.endpoint)
    return {'kind': service.kind, 'endpoint_host': parsed.hostname or '', 'endpoint_path': parsed.path,
            'model': service.model, 'latency_ms': int((time.monotonic() - started) * 1000),
            'reply_chars': len(text)}


def review_messages(part, context):
    """Build messages asking the model to interpret deterministic check findings."""
    system = ui_text(
        '你是资深 PCB 封装审核工程师。软件已给出确定性的封装几何检查与 IPC-7351 标称比对结果。'
        '请用简体中文简洁说明：每项提醒可能导致的焊接或装配风险，以及应按原厂数据手册核对的尺寸或引脚项。'
        '不要编造数据手册中未提供的内容，不要重复罗列原始检查数据，不要输出与封装核对无关的内容。')
    summary = json.dumps(context, ensure_ascii=False, separators=(',', ':'))
    user = ui_message('器件编号：{0}\n检查数据（JSON）：\n{1}', part, summary)
    return [{'role': 'system', 'content': str(system)}, {'role': 'user', 'content': str(user)}]