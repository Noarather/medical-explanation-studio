"""User-selected text generation providers; secrets stay in CredentialStore."""
from __future__ import annotations

import re
import json
from urllib.parse import urlsplit, urlunsplit

PROVIDERS = ("deepseek", "claude", "gemini", "custom")
PROTOCOLS = ("openai", "anthropic", "gemini")
MODEL_SETTINGS_DEFAULTS = {
    "llm_provider": "deepseek",
    "claude_base_url": "https://api.anthropic.com/v1", "claude_model": "", "claude_hard_model": "",
    "gemini_base_url": "https://generativelanguage.googleapis.com/v1beta", "gemini_model": "", "gemini_hard_model": "",
    "custom_base_url": "", "custom_model": "", "custom_hard_model": "", "custom_protocol": "openai",
    "llm_temperature": "0.3", "llm_output_limit": "0", "llm_timeout_seconds": "180",
    "llm_proxy_url": "", "llm_extra_body": "{}", "llm_thinking_mode": "auto",
    "llm_json_mode": "auto", "model_presets_json": "[]",
}


FLASH = "deepseek-flash"


def current_model(name: str) -> str:
    """Upgrade legacy DeepSeek IDs, retaining relay namespaces and unrelated models."""
    prefix, sep, model = str(name).strip().rpartition("/")
    if re.fullmatch(r"deepseek-(?:(?:v4(?:\.1)?-)?pro(?:-\d{4,8})?)", model, re.I):
        return prefix + sep + FLASH
    return str(name).strip()


def normalize_models(values: dict) -> dict:
    result = dict(values)
    for key in ("deepseek_model", "custom_model", "custom_hard_model", "gemini_model",
                "gemini_hard_model", "claude_model", "claude_hard_model"):
        if key in result:
            result[key] = current_model(result[key])
    if "generation_hard_model" in result:
        result["generation_hard_model"] = FLASH
    if "deepseek_model" in result and urlsplit(result.get("deepseek_base_url", "")).hostname == "api.deepseek.com":
        result["deepseek_model"] = FLASH
    if result.get("model_presets_json"):
        try:
            presets = json.loads(result["model_presets_json"])
            for preset in presets:
                fields = preset["settings"]
                if not isinstance(fields, dict) or "model_presets_json" in fields:
                    return result
                preset["settings"] = normalize_models(fields)
            result["model_presets_json"] = json.dumps(presets, ensure_ascii=False, separators=(",", ":"))
        except (KeyError, ValueError, TypeError):
            pass
    return result


def advanced_options(values):
    try:
        temperature=float(values.get('llm_temperature',.3))
        limit=int(values.get('llm_output_limit',0))
        timeout=float(values.get('llm_timeout_seconds',180))
        extra=json.loads(values.get('llm_extra_body') or '{}')
    except (ValueError,TypeError) as exc:
        raise ValueError('bad_settings: 温度、输出上限、超时或扩展 JSON 格式无效') from exc
    if not (0 <= temperature <= 2 and 0 <= limit <= 131072 and 5 <= timeout <= 1800):
        raise ValueError('bad_settings: 温度应为 0–2，输出上限 0–131072，超时 5–1800 秒')
    if not isinstance(extra,dict) or set(extra) & {'model','messages','stream','api_key','authorization','max_tokens','temperature'}:
        raise ValueError('bad_settings: 扩展参数必须为 JSON 对象，不能覆盖模型、消息、密钥或基础参数')
    proxy=str(values.get('llm_proxy_url') or '').strip()
    if proxy:
        parts=urlsplit(proxy)
        if parts.scheme not in {'http','https'} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError('bad_settings: HTTP 代理应为 http(s)://主机:端口，不包含账号或查询参数')
        try: parts.port
        except ValueError as exc: raise ValueError('bad_settings: HTTP 代理端口无效') from exc
    thinking=values.get('llm_thinking_mode','auto'); json_mode=values.get('llm_json_mode','auto')
    if thinking not in {'auto','enabled','disabled','omit'} or json_mode not in {'auto','on','off'}:
        raise ValueError('bad_settings: 思考模式或 JSON 模式无效')
    return dict(temperature=temperature,output_limit=limit,timeout_seconds=timeout,proxy_url=proxy,
                extra_body=extra,thinking_mode=thinking,json_mode=json_mode)


def normalized_url(value: str, protocol: str = "openai") -> str:
    if protocol not in PROTOCOLS:
        raise ValueError("bad_protocol: 请选择支持的接口协议")
    try:
        parts = urlsplit(str(value).strip())
        port = parts.port
    except ValueError as exc:
        raise ValueError("bad_url: API URL 格式无效") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("bad_url: API URL 必须以 http:// 或 https:// 开头")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("bad_url: URL 只填写接口地址，密钥请填入 API Key")
    path = parts.path.rstrip("/")
    endings = {"openai": "/chat/completions", "anthropic": "/messages", "gemini": "/models"}
    if protocol == "gemini":
        path = re.sub(r"/models/[^/]+:generateContent$", "", path)
    if path.endswith(endings[protocol]):
        path = path[:-len(endings[protocol])]
    if not path:
        path = "/v1beta" if protocol == "gemini" else "/v1"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, "", ""))


def select_model(settings: dict, store, legacy: dict | None = None, *, provider: str | None = None, api_key: str | None = None, require_ready: bool = False) -> dict:
    values = {**MODEL_SETTINGS_DEFAULTS, **settings}
    provider = provider or str(values.get("llm_provider") or "deepseek")
    if provider not in PROVIDERS:
        raise ValueError("bad_provider: 不支持的模型服务")
    protocol = {"deepseek": "openai", "claude": "anthropic", "gemini": "gemini"}.get(provider, values["custom_protocol"])
    if protocol not in PROTOCOLS:
        raise ValueError("bad_protocol: 不支持的接口协议")
    legacy = legacy or {}
    url = str(values.get(f"{provider}_base_url", legacy.get("base_url", ""))).strip()
    model = str(values.get(f"{provider}_model", legacy.get("model", ""))).strip()
    key = api_key.strip() if api_key is not None else (store.get(provider) or (legacy.get("api_key", "") if provider == "deepseek" else ""))
    if url:
        url = normalized_url(url, protocol)
    if require_ready and (not url or not model or not key):
        raise ValueError("missing_config: 请填写 API URL、API Key 和模型名称")
    if any(c in model for c in "\r\n?#"):
        raise ValueError("bad_model: 模型名称格式无效")
    advanced=advanced_options(values)
    if protocol != 'openai' and advanced['extra_body'] and values.get('llm_provider')==provider:
        raise ValueError('bad_settings: 扩展请求 JSON 仅适用于 OpenAI 兼容协议')
    hard_model=str(values.get('generation_hard_model' if provider=='deepseek' else f'{provider}_hard_model','')).strip()
    model = current_model(model)
    if provider == "deepseek" and urlsplit(url).hostname == "api.deepseek.com":
        model = FLASH
    hard_model = model if provider == "deepseek" else current_model(hard_model)
    return {**legacy, "provider": provider, "protocol": protocol, "base_url": url, "model": model, "api_key": key,
            **advanced,"max_tokens": advanced['output_limit'] or legacy.get('max_tokens',2200),
            "hard_model":hard_model}


def safe_error(error: object, api_key: str = "") -> str:
    message = str(error)
    if api_key:
        message = message.replace(api_key, "[已隐藏密钥]")
    message = re.sub(r"(?i)(bearer\s+|[?&](?:key|api_key)=)[^\s\"&]+", r"\1[已隐藏密钥]", message)
    return message[:800]


def require_key_for_new_endpoint(before: dict, after: dict, provider: str, supplied_key: str) -> None:
    """A saved credential must not silently follow a URL draft to another endpoint."""
    key = f"{provider}_base_url"
    def canonical(values):
        protocol = {"claude": "anthropic", "gemini": "gemini", "custom": values.get("custom_protocol", "openai")}.get(provider, "openai")
        url = str(values.get(key, "")).strip()
        return normalized_url(url, protocol) if url else ""
    old, new = canonical(before), canonical(after)
    if old != new and not supplied_key.strip():
        raise ValueError("key_required: 更换 API 地址时，请重新填写该服务的 API Key")
