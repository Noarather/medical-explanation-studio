"""Settings domain: app_settings table plus Windows credential store."""
from __future__ import annotations

import json
import threading
import time
import uuid

from PySide6.QtCore import Signal

from credentials import CredentialStore
from model_config import current_model, normalize_models, MODEL_SETTINGS_DEFAULTS, PROVIDERS, normalized_url, select_model, safe_error, require_key_for_new_endpoint
from db_manager import DatabaseManager
from ui_bridge.protocol import BridgeBase

# Keys mirror main.py resolved_config exactly; defaults mirror config.yaml.
SETTINGS_DEFAULTS: dict[str, str] = {
    **MODEL_SETTINGS_DEFAULTS,
    "deepseek_model": "deepseek-flash",
    "deepseek_base_url": "https://api.deepseek.com/v1",
    "embedding_model": "text-embedding-v4",
    "ocr_model": "qwen3.5-ocr",
    "dashscope_base_url": "https://dashscope.aliyuncs.com/api/v1",
    "similarity_threshold": "0.5",
    "rerank_enabled": "true",
    "rerank_model": "qwen3-rerank",
    "rerank_candidate_count": "20",
    "rerank_timeout_seconds": "30",
    "batch_process_size": "50",
    "generation_concurrency": "8",
    "generation_lean_prompt": "false",
    "generation_token_budget": "0",
    "generation_cost_budget": "0",
    "generation_input_price": "0",
    "generation_output_price": "0",
    "generation_rank_price": "0",
    "generation_adaptive_concurrency": "true",
    "generation_smart_routing": "true",
    "generation_compact_output": "true",
    "generation_verify_conflicts": "true",
    "generation_economy_routing": "false",
    "rerank_dynamic": "false",
    "request_cache": "true",
    "dense_books": "false",
    "second_search": "true",
    "rewrite_first": "false",
    "generation_economy_prompt": "false",
    "generation_shared_prefix": "false",
    "generation_unique_evidence": "false",
    "resolve_conflicts": "false",
    "parent_child": "false",
    "generation_hard_use_pro": "true",
    "generation_force_flash": "false",
    "generation_hard_model": "deepseek-flash",
    "generation_pro_concurrency": "2",
    "automatic_general_fallback": "false",
}


class SettingsBridge(BridgeBase):
    api_test_result = Signal(str)

    def __init__(self, database_path: str, parent=None) -> None:
        super().__init__(parent)
        self._database_path = database_path

    def api_cache_stats(self) -> dict:
        from rag_runtime import cache_info
        return cache_info(self._database_path)

    def api_cache_clear(self) -> dict:
        from rag_runtime import cache_info
        return cache_info(self._database_path, clear=True)

    def api_build_info(self) -> dict:
        from build_metadata import build_info
        return build_info()

    def api_mnemonic_status(self) -> dict:
        from mnemonic_library import catalog_info
        with DatabaseManager(self._database_path) as database:
            return catalog_info(database.conn)

    def api_import_mnemonics(self, replace_active: bool = False) -> dict:
        from PySide6.QtWidgets import QFileDialog
        from mnemonic_library import import_catalog
        if type(replace_active) is not bool:
            raise ValueError('替换状态必须为布尔值')
        path, _filter = QFileDialog.getOpenFileName(None, '替换当前口诀库' if replace_active else '导入私人口诀库', '', '口诀文件 (*.md *.docx)')
        if not path:
            return {'cancelled': True}
        with DatabaseManager(self._database_path) as database:
            return import_catalog(database.conn, path, replace_active=replace_active)

    def api_mnemonic_enabled(self, enabled: bool) -> dict:
        if type(enabled) is not bool:
            raise ValueError('启用状态必须为布尔值')
        with DatabaseManager(self._database_path) as database:
            database.set_setting('mnemonic_library_enabled', 'true' if enabled else 'false')
        return self.api_mnemonic_status()

    def api_get(self) -> dict:
        with DatabaseManager(self._database_path) as database:
            settings = {
                key: database.get_setting(key, default)
                for key, default in SETTINGS_DEFAULTS.items()
            }
        from ocr_client import effective_ocr_model
        settings["ocr_model"] = effective_ocr_model(settings["ocr_model"])
        store = CredentialStore()
        return {
            "settings": normalize_models(settings),
            "credentials": {provider: store.configured(provider) for provider in (*PROVIDERS, "dashscope")},
        }

    def api_save(self, settings: dict, credentials: dict) -> dict:
        self._validate_keys(settings)
        unknown = set(credentials or {}) - set((*PROVIDERS, "dashscope"))
        if unknown:
            raise ValueError("bad_provider: 不支持的密钥服务")
        store = CredentialStore()
        before = self.api_get()["settings"]
        merged = normalize_models({**before, **(settings or {})})
        if float(merged.get("generation_cost_budget") or 0) and any(
                not float(merged.get("generation_"+k+"_price") or 0) for k in ("input","output","rank")):
            raise ValueError("设置费用预算需先填写输入、输出和重排参考单价")
        for provider in (*PROVIDERS, "dashscope"):
            supplied = str((credentials or {}).get(provider, "")).strip()
            if store.configured(provider):
                require_key_for_new_endpoint(before, merged, provider, supplied)
            if provider in PROVIDERS:
                select_model(merged, store, provider=provider)
            elif merged.get("dashscope_base_url"):
                normalized_url(merged["dashscope_base_url"])
        select_model(merged, store)  # Validate active provider as well.
        # Persist secrets first: a failed credential write must not activate new settings.
        for provider in (*PROVIDERS, "dashscope"):
            value = str((credentials or {}).get(provider, "")).strip()
            if value:
                store.set(provider, value)
        with DatabaseManager(self._database_path) as database:
            for key in settings or {}:
                database.set_setting(key, str(merged[key]))
        return {"saved": True}

    @staticmethod
    def _validate_keys(settings: dict | None) -> None:
        import math
        for key in ("generation_token_budget","generation_cost_budget","generation_input_price","generation_output_price","generation_rank_price"):
            if key in (settings or {}):
                value = float(settings[key] or 0)
                if not math.isfinite(value) or not 0 <= value <= 1e12:
                    raise ValueError("预算和单价须为非负有限数")
        unknown = sorted(set(settings or {}) - set(SETTINGS_DEFAULTS))
        if unknown:
            raise ValueError(f"bad_settings: 未知设置键 {', '.join(unknown)}")
        if 'model_presets_json' in (settings or {}):
            try:
                presets=json.loads(settings['model_presets_json'])
                if not isinstance(presets,list) or len(presets)>30:raise ValueError()
                for preset in presets:
                    if not isinstance(preset,dict) or set(preset)!={'name','settings'} or not isinstance(preset['name'],str) or not preset['name'].strip() or len(preset['name'])>80:raise ValueError()
                    if not isinstance(preset['settings'],dict) or set(preset['settings'])-set(SETTINGS_DEFAULTS) or 'model_presets_json' in preset['settings']:raise ValueError()
                    if any(not isinstance(v,str) for v in preset['settings'].values()):raise ValueError()
            except (ValueError,TypeError) as exc:
                raise ValueError('bad_settings: 配置方案格式无效，最多保存 30 个方案且不包含密钥') from exc

    def api_test(self, provider: str, settings: dict | None = None, api_key: str = "", request_id: str = "") -> dict:
        provider = str(provider)
        if provider not in {*PROVIDERS, "dashscope"}:
            raise ValueError(f"bad_provider: 不支持的服务 {provider}")
        self._validate_keys(settings)
        before = self.api_get()["settings"]
        draft = {**before, **(settings or {})}
        store = CredentialStore()
        if store.configured(provider):
            require_key_for_new_endpoint(before, draft, provider, api_key)
        key = api_key.strip() or store.get(provider)
        token = str(request_id or uuid.uuid4())
        # Capture the draft now; the worker never reads or saves changed settings.
        threading.Thread(target=self._run_test, args=(provider, draft, key, token), daemon=True).start()
        return {"started": True, "request_id": token}

    def _run_test(self, provider: str, settings: dict, api_key: str, request_id: str) -> None:
        started = time.monotonic()
        result = {"provider": provider, "request_id": request_id, "ok": False}
        try:
            if provider in PROVIDERS:
                from llm_client import LLMClient
                section = select_model(settings, CredentialStore(), provider=provider, api_key=api_key, require_ready=True)
                client = LLMClient(api_key, section["base_url"], section["model"], max_tokens=1024,
                                   timeout_seconds=min(20,section['timeout_seconds']), provider=provider, protocol=section["protocol"],
                                   **{k:section[k] for k in ('proxy_url','extra_body','thinking_mode','json_mode','output_limit')})
                try:
                    content = client._complete("Reply with exactly OK.", thinking=False)
                finally:
                    http_client = getattr(client._local, "client", None)
                    if http_client is not None:
                        http_client.close()
                result["model"] = section["model"]
                message = f"模型 {section['model']} 调用成功：{safe_error(content[:100], api_key)}"
            else:
                import httpx
                if not api_key or not settings.get("embedding_model", "").strip():
                    raise ValueError("请填写 DashScope API Key 和 Embedding 模型")
                base = normalized_url(settings["dashscope_base_url"])
                with httpx.Client(timeout=20, follow_redirects=False) as client:
                    response = client.post(base + "/services/embeddings/text-embedding/text-embedding",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json={"model": settings["embedding_model"], "input": {"texts": ["ping"]}})
                if not response.is_success:
                    raise RuntimeError(f"HTTP {response.status_code}: {safe_error(response.text, api_key)}")
                if not (response.json().get("output") or {}).get("embeddings"):
                    raise ValueError("接口未返回向量，请检查 DashScope 地址和模型")
                message = "DashScope 向量模型调用成功"
            result.update(ok=True, message=message)
        except Exception as exc:  # noqa: BLE001 - report to UI, never crash the thread
            message = safe_error(exc, api_key)
            status = getattr(exc, "status_code", 0)
            hint = {401: "请检查 API Key", 402: "请检查账户余额", 403: "请检查服务权限或地区限制",
                    404: "请检查 URL 和模型名称", 429: "请求过多或额度不足，稍后重试"}.get(status, "")
            result["message"] = f"{hint}；{message}" if hint else message
        result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        self.api_test_result.emit(json.dumps(result, ensure_ascii=False))

    def api_models(self, provider: str, settings: dict, api_key: str = '', request_id: str = '') -> dict:
        if provider not in PROVIDERS:raise ValueError('bad_provider: 不支持的服务')
        self._validate_keys(settings)
        before=self.api_get()['settings']; draft={**before,**settings}; store=CredentialStore()
        if store.configured(provider):require_key_for_new_endpoint(before,draft,provider,api_key)
        key=api_key.strip() or store.get(provider)
        section=select_model(draft,store,provider=provider,api_key=key)
        if section['protocol']!='openai':raise ValueError('bad_protocol: 当前协议请手工填写模型 ID')
        if not section['base_url'] or not key:raise ValueError('missing_config: 请填写地址和 API Key')
        token=str(request_id or uuid.uuid4())
        def fetch():
            import httpx
            result=dict(provider=provider,request_id=token,kind='models',ok=False)
            try:
                options={'proxy':section['proxy_url']} if section['proxy_url'] else {}
                with httpx.Client(timeout=20,follow_redirects=False,**options) as client:
                    response=client.get(section['base_url']+'/models',headers={'Authorization':'Bearer '+key})
                    response.raise_for_status()
                data=response.json().get('data',[])
                models=sorted({r['id'] for r in data[:1000] if isinstance(r,dict) and isinstance(r.get('id'),str) and 0<len(r['id'])<=200 and not any(c in r['id'] for c in '\r\n')})
                models = sorted({current_model(name) for name in models})
                if not models:raise ValueError('服务未提供模型列表，可继续手工填写模型 ID')
                result.update(ok=True,models=models,message=f'已读取 {len(models)} 个模型，可选择或手工输入')
            except Exception as exc:
                result['message']='读取模型列表失败，可继续手工输入：'+safe_error(exc,key)
            self.api_test_result.emit(json.dumps(result,ensure_ascii=False))
        threading.Thread(target=fetch,daemon=True).start()
        return {'started':True,'request_id':token}

    def api_parser_health(self) -> dict:
        from parser_health import parser_health
        return parser_health()
