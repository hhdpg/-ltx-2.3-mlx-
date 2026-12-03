"""提示词优化接口测试：校验、配置探测、上游响应解析、错误映射。"""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr

from app.api import prompt as prompt_api
from app.core.config import settings
from app.services import prompt_service
from app.utils import validators
from app.utils.validators import ValidationError


# ---------- 参数校验 ----------


def test_validate_optimize_text_rejects_empty() -> None:
    with pytest.raises(ValidationError):
        validators.validate_optimize_text("   ")


def test_validate_optimize_text_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_max_input_length", 5)
    with pytest.raises(ValidationError):
        validators.validate_optimize_text("六六六六六六")
    assert validators.validate_optimize_text("  ok  ") == "ok"


@pytest.mark.parametrize("mode", ["t2v", "i2v", "extend", "retake"])
def test_validate_mode_ok(mode: str) -> None:
    assert validators.validate_optimize_mode(mode.upper()) == mode


def test_validate_mode_rejects_unknown() -> None:
    with pytest.raises(ValidationError):
        validators.validate_optimize_mode("video")


def test_validate_styles_dedup_and_lower() -> None:
    assert validators.validate_optimize_styles(["Cinematic", "", "cinematic"]) == [
        "cinematic"
    ]


def test_validate_styles_rejects_unknown() -> None:
    with pytest.raises(ValidationError):
        validators.validate_optimize_styles(["noir"])


def test_validate_language_defaults_to_zh() -> None:
    assert validators.validate_optimize_language(None) == "zh"
    assert validators.validate_optimize_language("EN") == "en"
    with pytest.raises(ValidationError):
        validators.validate_optimize_language("jp")


def test_system_prompt_zh_asks_for_chinese() -> None:
    zh_prompt = prompt_service._build_system_prompt("zh")
    assert "中文" in zh_prompt
    assert "英文" not in zh_prompt.split("示例形态")[0]
    en_prompt = prompt_service._build_system_prompt("en")
    assert "英文" in en_prompt


def test_validate_translate_text() -> None:
    assert validators.validate_translate_text("  一段中文  ") == "一段中文"
    with pytest.raises(ValidationError):
        validators.validate_translate_text("   ")


@pytest.mark.asyncio
async def test_translate_sends_text_verbatim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_api_key", SecretStr("k"))
    captured = _install_client(
        monkeypatch,
        _FakeResponse(
            200,
            {
                "model": "glm-4-flash-250414",
                "choices": [{"message": {"content": "A woman walks into a store."}}],
                "usage": {"total_tokens": 42},
            },
        ),
    )
    edited = "女人走进便利店，镜头跟随，浅景深"
    result = await prompt_service.translate(edited)
    assert result.optimized == "A woman walks into a store."
    assert result.notes == ""
    system_content = captured["json"]["messages"][0]["content"]
    assert "翻译" in system_content
    # 用户审核后的文本必须原样发给模型，不能被改写
    assert edited in captured["json"]["messages"][1]["content"]


# ---------- 响应解析 ----------


def test_extract_json_plain() -> None:
    assert prompt_service._extract_json('{"optimized":"a","notes":"b"}') == {
        "optimized": "a",
        "notes": "b",
    }


def test_extract_json_fenced() -> None:
    raw = '```json\n{"optimized": "x", "notes": "y"}\n```'
    assert prompt_service._extract_json(raw) == {"optimized": "x", "notes": "y"}


def test_extract_json_embedded() -> None:
    raw = '好的，结果如下： {"optimized": "x"} 以上。'
    assert prompt_service._extract_json(raw) == {"optimized": "x"}


def test_extract_json_invalid() -> None:
    assert prompt_service._extract_json("not json at all") is None


def test_normalize_response_prefers_structured() -> None:
    optimized, notes = prompt_service._normalize_response(
        '{"optimized": "A cat", "notes": "补充镜头"}'
    )
    assert optimized == "A cat"
    assert notes == "补充镜头"


def test_normalize_response_falls_back_to_text() -> None:
    optimized, notes = prompt_service._normalize_response("A plain english prompt")
    assert optimized == "A plain english prompt"
    assert notes == ""


def test_normalize_response_flattens_split_fields() -> None:
    raw = (
        '{"subject": "a woman", "action": "entering a store", '
        '"camera": "tracking behind her", "lighting": "neon glow"}'
    )
    optimized, _ = prompt_service._normalize_response(raw)
    assert optimized == (
        "a woman, entering a store, tracking behind her, neon glow"
    )
    assert "{" not in optimized


def test_normalize_response_unwraps_nested_optimized() -> None:
    inner = (
        '{\\"subject\\":\\"A woman\\",\\"action\\":\\"walks into a store\\",'
        '\\"camera\\":\\"follows her\\"}'
    )
    raw = '{"optimized": "' + inner + '", "notes": "补充镜头"}'
    optimized, notes = prompt_service._normalize_response(raw)
    assert optimized == "A woman, walks into a store, follows her"
    assert notes == "补充镜头"
    assert "{" not in optimized and "\\" not in optimized


def test_normalize_response_tagged_format() -> None:
    raw = "<PROMPT>\nA woman in a store, camera follows her.\n</PROMPT>\n<NOTES>补充镜头</NOTES>"
    optimized, notes = prompt_service._normalize_response(raw)
    assert optimized == "A woman in a store, camera follows her."
    assert notes == "补充镜头"


def test_normalize_response_truncated_json_uses_regex() -> None:
    # 免费模型偶发转义不完整，JSON 解析失败时按字段兜底
    raw = (
        '```json\n{"optimized": "{\\"subject\\":\\"a woman\\",'
        '\\"camera\\":\\"follows her\\"}", "notes\\":\\"补充镜头\\"}\n```'
    )
    optimized, _ = prompt_service._normalize_response(raw)
    assert "{".join(optimized) == optimized or "{" not in optimized
    assert "a woman" in optimized


def test_normalize_response_truncates_to_prompt_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "max_prompt_length", 10)
    optimized, _ = prompt_service._normalize_response('{"optimized": "' + "a" * 50 + '"}')
    assert len(optimized) == 10


# ---------- 上游调用 ----------


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text or json.dumps(payload or {})

    def json(self) -> dict:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeClient:
    def __init__(self, response: _FakeResponse, captured: dict) -> None:
        self._response = response
        self._captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        self._captured["url"] = url
        self._captured["json"] = json
        self._captured["headers"] = headers
        return self._response


def _install_client(monkeypatch: pytest.MonkeyPatch, response: _FakeResponse) -> dict:
    captured: dict = {}
    monkeypatch.setattr(
        prompt_service.httpx,
        "AsyncClient",
        lambda **kwargs: _FakeClient(response, captured),
    )
    return captured


@pytest.mark.asyncio
async def test_optimize_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_api_key", None)
    with pytest.raises(prompt_service.PromptError) as exc:
        await prompt_service.optimize("hi", "t2v", [], "standard")
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_optimize_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_api_key", SecretStr("test-key"))
    captured = _install_client(
        monkeypatch,
        _FakeResponse(
            200,
            {
                "model": "glm-4.7-flash",
                "choices": [
                    {
                        "message": {
                            "content": '{"optimized": "A cinematic cat", "notes": "补充光线"}'
                        }
                    }
                ],
                "usage": {"total_tokens": 88},
            },
        ),
    )
    result = await prompt_service.optimize("一只猫", "t2v", ["cinematic"], "standard")
    assert result.optimized == "A cinematic cat"
    assert result.notes == "补充光线"
    assert result.tokens == 88
    assert captured["url"].endswith("/chat/completions")
    assert captured["headers"]["Authorization"] == "Bearer test-key"
    # 只发送提示词文本，不外发其他内容
    user_content = captured["json"]["messages"][1]["content"]
    assert "一只猫" in user_content


@pytest.mark.asyncio
async def test_optimize_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_api_key", SecretStr("k"))
    _install_client(monkeypatch, _FakeResponse(429, {"error": "limit"}))
    with pytest.raises(prompt_service.PromptError) as exc:
        await prompt_service.optimize("hi", "t2v", [], "standard")
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_optimize_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_api_key", SecretStr("k"))
    monkeypatch.setattr(settings, "glm_max_retries", 0)

    class _TimeoutClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.TimeoutException("boom")

    monkeypatch.setattr(
        prompt_service.httpx, "AsyncClient", lambda **kwargs: _TimeoutClient()
    )
    with pytest.raises(prompt_service.PromptError) as exc:
        await prompt_service.optimize("hi", "t2v", [], "standard")
    assert exc.value.status_code == 504


# ---------- API 层 ----------


def test_config_endpoint_reports_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "glm_api_key", None)
    response = prompt_api.read_config()
    assert response.configured is False
    assert response.model == settings.glm_model
    assert "t2v" in response.modes
