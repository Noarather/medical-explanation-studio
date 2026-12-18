import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from model_config import advanced_options,select_model
from llm_client import LLMClient
from ui_bridge.settings import SettingsBridge


@pytest.mark.parametrize('values',[
    {'llm_temperature':'nan'}, {'llm_timeout_seconds':'2'}, {'llm_output_limit':'-1'},
    {'llm_extra_body':'[]'}, {'llm_extra_body':'{"model":"override"}'},
    {'llm_proxy_url':'http://key:secret@example.test'}, {'llm_json_mode':'oops'},
])
def test_advanced_settings_reject_invalid_or_unsafe_values(values):
    with pytest.raises(ValueError):advanced_options(values)


def test_custom_wire_overrides_are_forwarded_and_output_cap_applies():
    client=LLMClient('secret','https://relay.test/v1','My-Case-Sensitive-Model',provider='custom',
        extra_body={'enable_thinking':False,'top_p':.8},thinking_mode='omit',json_mode='off',output_limit=256)
    fake=Mock()
    fake.chat.completions.create.return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='OK'),finish_reason='stop')],usage=None,id='request',model='My-Case-Sensitive-Model')
    client.client=fake
    assert client._complete('只输出 JSON',thinking=True,max_tokens=6000)=='OK'
    request=fake.chat.completions.create.call_args.kwargs
    assert request['max_tokens']==256 and request['model']=='My-Case-Sensitive-Model'
    assert request['extra_body']=={'enable_thinking':False,'top_p':.8}
    assert 'response_format' not in request


def test_official_alias_normalization_does_not_change_custom_models():
    keys=SimpleNamespace(get=lambda provider:'secret')
    result=select_model({'llm_provider':'deepseek','deepseek_base_url':'https://api.deepseek.com/v1','deepseek_model':'DeepSeek-V4.1-Flash'},keys)
    assert result['model']=='deepseek-flash'
    result=select_model({'llm_provider':'custom','custom_base_url':'https://relay.test','custom_model':'DeepSeek-V4.1-Flash'},keys)
    assert result['model']=='DeepSeek-V4.1-Flash'


def test_http_proxy_is_used_for_openai_compatible_connections(monkeypatch):
    transport=Mock(); sdk=Mock()
    http=Mock(return_value=transport); factory=Mock(return_value=sdk)
    monkeypatch.setattr('httpx.Client',http)
    monkeypatch.setattr('llm_client.OpenAI',factory)
    client=LLMClient('secret','https://relay.test/v1','model',provider='custom',proxy_url='http://127.0.0.1:7890')
    assert client._thread_client() is sdk
    assert http.call_args.kwargs['proxy']=='http://127.0.0.1:7890'
    assert factory.call_args.kwargs['http_client'] is transport


def test_presets_cannot_persist_credentials_in_settings():
    SettingsBridge._validate_keys({'model_presets_json':json.dumps([{'name':'relay','settings':{'custom_model':'model'}}])})
    with pytest.raises(ValueError):
        SettingsBridge._validate_keys({'model_presets_json':json.dumps([{'name':'relay','settings':{'api_key':'secret'}}])})


def test_model_list_uses_draft_endpoint_key_and_does_not_save(tmp_path,monkeypatch):
    import httpx
    from ui_bridge.settings import SETTINGS_DEFAULTS
    from db_manager import DatabaseManager
    path=tmp_path/'app.db'
    with DatabaseManager(path):pass
    bridge=SettingsBridge(str(path)); results=[]
    bridge.api_test_result.connect(results.append)
    keys=SimpleNamespace(get=lambda provider:'',configured=lambda provider:False)
    monkeypatch.setattr('ui_bridge.settings.CredentialStore',lambda:keys)
    monkeypatch.setattr('ui_bridge.settings.threading.Thread',lambda target,daemon:SimpleNamespace(start=target))
    def handle(request):
        assert request.url.path=='/relay/v1/models'
        assert request.headers['authorization']=='Bearer draft-secret'
        return httpx.Response(200,json={'data':[{'id':'My-Model'},{'id':'My-Model'},{'id':'Second'}]})
    client=httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr('httpx.Client',lambda **kwargs:client)
    bridge.api_models('custom',{'llm_provider':'custom','custom_base_url':'https://mock.test/relay/v1','custom_model':''},'draft-secret','models1')
    result=json.loads(results[0])
    assert result['ok'] and result['models']==['My-Model','Second']
    with DatabaseManager(path) as db:assert db.get_setting('custom_base_url','')==''


def test_stale_route_cannot_send_pro():
    llm = LLMClient("fake", "https://api.deepseek.com/v1", "deepseek-v4-pro")
    llm.client = Mock()
    create = llm.client.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content="OK"), finish_reason="stop")])
    for old, expected in [("DeepSeek-V4-Pro-0813", "deepseek-flash"),
                          ("deepseek/deepseek-v4-pro", "deepseek/deepseek-flash"),
                          ("gemini-2.5-pro", "gemini-2.5-pro")]:
        llm._complete("test", model=old)
        assert create.call_args.kwargs["model"] == expected

