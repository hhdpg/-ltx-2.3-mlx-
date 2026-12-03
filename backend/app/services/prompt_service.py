"""提示词优化：调用智谱 GLM（OpenAI 兼容）优化描述并翻译为 LTX 英文提示词。

两步流程：
  * optimize(..., language)   —— 把用户口语描述改写成电影感提示词（默认中文，供审核）
  * translate(text)           —— 把用户审核/修改后的中文忠实译成英文，给 LTX 使用

边界：
  * 只发送提示词文本，不发送图片、视频、路径或任何本地信息；
  * API Key 仅从配置读取，不写日志、不进入响应体；
  * 上游异常统一映射为 PromptError，由 API 层转换为 HTTP 状态码。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class PromptError(Exception):
    """提示词优化失败，携带建议的 HTTP 状态码。"""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(slots=True)
class OptimizeResult:
    optimized: str
    notes: str
    tokens: int | None
    model: str


MODE_DESCRIPTIONS = {
    "t2v": "文生视频（纯文字描述生成画面）",
    "i2v": "图生视频（以参考图为首帧，描述画面里的动作与变化）",
    "extend": "视频续写（承接上一段画面，只描述接下来发生什么）",
    "retake": "局部重拍（只改写指定区间，其余画面保持不变）",
}

STRENGTH_DESCRIPTIONS = {
    "light": "轻改：保留原意与措辞，只补充必要的镜头与光线细节",
    "standard": "标准：在保留核心内容的前提下，补全镜头运动、光线、质感与构图",
    "rich": "增强：大胆重写为电影级描述，允许增加氛围与画质细节",
}

STYLE_DESCRIPTIONS = {
    "cinematic": "电影感：胶片质感、景深、影调",
    "documentary": "纪实：自然光、手持感、真实颗粒",
    "animation": "动画：插画或 3D 动画质感",
    "commercial": "产品广告：干净布光、精致构图",
    "anime": "日式动画：赛璐璐上色、线条清晰",
    "realistic": "写实：真实物理、自然色彩",
}

MODE_CONSTRAINTS = {
    "t2v": "",
    "i2v": "参考图决定了主体与构图，只描述动作、表情、镜头运动与环境变化，不要重新设定主体外观。",
    "extend": "上一段画面已经确立主体、场景与风格，只描述接下来的动作、镜头与光线变化，保持主体一致。",
    "retake": "只描述被重拍区间内应当发生的变化，其余画面保持原样，不要改动背景与主体身份。",
}

SYSTEM_PROMPT = """你是 LTX 视频生成模型的提示词工程师。把用户的口语描述改写成一条电影感的{language_name}提示词。

硬性要求：
1. 只输出【一条连续完整的{language_name}句子】（可用逗号串联多个分句），{length_rule}。
2. 必须包含：主体、动作、镜头运动（tracking/dolly/close-up 等）、光线、环境、风格质感。
3. 绝对不要输出关键词堆砌（例如 "woman, store, night"），也不要输出 JSON、markdown、解释或标签。
4. 最终句子不超过 {max_length} 个字符。
5. 禁止字幕、水印、logo、屏幕 UI、导演名、影片名、品牌名。
6. 示例形态：{example}
7. 只返回这句提示词本身，不要任何多余内容。"""

LANGUAGE_PROFILES = {
    "en": {
        "language_name": "英文",
        "length_rule": "25~60 个单词",
        "example": (
            "A woman steps into a convenience store on a rainy night, the camera "
            "tracks behind her, neon light reflects on the wet floor, she pauses "
            "and glances at the shelves, shallow depth of field, film grain, "
            "cinematic grade."
        ),
    },
    "zh": {
        "language_name": "中文",
        "length_rule": "60~120 字",
        "example": (
            "一个女人在雨夜走进便利店，镜头从她身后跟随，霓虹灯在潮湿的地面上映出倒影，"
            "她停下脚步打量着货架，浅景深，胶片颗粒感，电影感色调。"
        ),
        "extra_rule": (
            "全文只能是中文：镜头、光线等术语也必须用中文表述"
            "（如\"镜头跟随\"而不是\"tracking shot\"），不得夹杂英文单词。"
        ),
    },
}


def _language_profile(language: str) -> dict[str, str]:
    return LANGUAGE_PROFILES.get(language, LANGUAGE_PROFILES["en"])


def _build_system_prompt(language: str) -> str:
    profile = _language_profile(language)
    prompt = SYSTEM_PROMPT.format(
        max_length=settings.max_prompt_length,
        **profile,
    )
    extra = profile.get("extra_rule")
    if extra:
        prompt = prompt.replace(
            "7. 只返回这句提示词本身，不要任何多余内容。",
            f"7. {extra}\n8. 只返回这句提示词本身，不要任何多余内容。",
        )
    return prompt


def _build_user_prompt(
    text: str,
    mode: str,
    styles: list[str],
    strength: str,
) -> str:
    lines = [
        f"用途：{MODE_DESCRIPTIONS.get(mode, mode)}",
        f"改写强度：{STRENGTH_DESCRIPTIONS.get(strength, strength)}",
    ]
    if styles:
        style_text = "、".join(
            STYLE_DESCRIPTIONS.get(style, style) for style in styles
        )
        lines.append(f"画面风格：{style_text}")
    constraint = MODE_CONSTRAINTS.get(mode)
    if constraint:
        lines.append(f"额外约束：{constraint}")
    lines.append("原始描述：")
    lines.append(text)
    return "\n".join(lines)


def _strip_fence(raw: str) -> str:
    candidate = raw.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```[a-zA-Z]*\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate).strip()
    return candidate


def _extract_json(raw: str) -> dict | None:
    """从模型回复里提取 JSON；容忍 ```json 围栏与前后多余文本。"""
    candidate = _strip_fence(raw)
    try:
        data = json.loads(candidate)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    # 退化：抓最外层 {...} 再试；免费模型偶发转义不完整
    match = re.search(r"\{.*\}", candidate, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _extract_pair(raw: str, key: str) -> str:
    """正则兜底：从残缺 JSON 中取出 "key": "..." 的字符串值（处理转义）。"""
    pattern = rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"'
    match = re.search(pattern, raw, re.DOTALL)
    if not match:
        return ""
    value = match.group(1)
    try:
        return json.loads(f'"{value}"')
    except json.JSONDecodeError:
        return value.replace('\\"', '"').replace("\\\\", "\\").strip()


def _clean_optimized(text: str) -> str:
    value = (text or "").strip()
    if len(value) > settings.max_prompt_length:
        value = value[: settings.max_prompt_length].rstrip()
    return value


FIELD_ORDER = (
    "subject",
    "action",
    "camera",
    "shot",
    "lighting",
    "environment",
    "style",
    "quality",
    "mood",
    "details",
)


def _flatten_fields(data: dict) -> str:
    """把模型按字段拆开的 JSON 拼回逗号分隔的英文提示词。"""
    parts: list[str] = []
    for key in FIELD_ORDER:
        value = data.get(key)
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value if item)
        if value and isinstance(value, str):
            parts.append(value.strip())
    if not parts:
        # 未知字段名时保序拼接所有非空字符串值
        for value in data.values():
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
    return ", ".join(parts)


def _resolve_optimized(value: str) -> str:
    """optimized 可能被模型套成 JSON 字符串（如 "{\\"subject\\":...}"），逐层拆开。"""
    text = (value or "").strip()
    for _ in range(3):
        if not (text.startswith("{") or text.startswith("```")):
            break
        nested = _extract_json(text)
        if nested:
            inner = str(nested.get("optimized") or "").strip()
            if inner:
                text = inner
                continue
            flattened = _flatten_fields(nested)
            if flattened:
                text = flattened
                continue
        # JSON 残缺：直接用正则抽字段值拼接
        flattened = _flatten_from_text(text)
        if flattened:
            text = flattened
        break
    return text


def _flatten_from_text(raw: str) -> str:
    """残缺 JSON 兜底：按 FIELD_ORDER 抽取字符串字段并拼接。"""
    parts: list[str] = []
    for key in FIELD_ORDER:
        value = _extract_pair(raw, key)
        if value:
            parts.append(value.strip())
    return ", ".join(parts)


def _parse_tagged(raw: str) -> tuple[str, str] | None:
    """优先解析 <PROMPT>...</PROMPT> / <NOTES>...</NOTES> 标签格式。"""
    prompt_match = re.search(
        r"<PROMPT>(.*?)(?:</PROMPT>|$)", raw, re.DOTALL | re.IGNORECASE
    )
    if not prompt_match:
        return None
    optimized = prompt_match.group(1).strip()
    if not optimized:
        return None
    notes_match = re.search(
        r"<NOTES>(.*?)(?:</NOTES>|$)", raw, re.DOTALL | re.IGNORECASE
    )
    notes = notes_match.group(1).strip() if notes_match else ""
    optimized = re.sub(r"\s*\n\s*", " ", optimized).strip()
    return optimized, notes


def _normalize_response(raw_content: str) -> tuple[str, str]:
    """返回 (optimized, notes)。

    新版提示词要求模型只输出一句英文，因此优先走纯文本；
    为兼容旧格式与模型偶发 JSON/标签，依次尝试 JSON、标签、字段兜底。
    """
    cleaned = _strip_fence(raw_content).strip()

    # 1) 纯文本（期望路径）：不含 JSON/标签结构的直接返回
    if cleaned and not cleaned.startswith(("{", "<", "[")):
        single_line = re.sub(r"\s*\n\s*", " ", cleaned).strip()
        return _clean_optimized(single_line), ""

    # 2) 标签格式 <PROMPT>/<NOTES>
    tagged = _parse_tagged(cleaned)
    if tagged:
        return _clean_optimized(tagged[0]), tagged[1]

    # 3) JSON（含字段拆分与嵌套）
    data = _extract_json(cleaned)
    if data:
        optimized = _clean_optimized(
            _resolve_optimized(str(data.get("optimized") or ""))
        )
        notes = str(data.get("notes") or "").strip()
        if not optimized:
            optimized = _clean_optimized(_flatten_fields(data))
        if optimized:
            return optimized, notes

    # 4) 残缺 JSON：正则抽字段
    optimized = _clean_optimized(_resolve_optimized(_extract_pair(cleaned, "optimized")))
    if not optimized:
        optimized = _clean_optimized(_flatten_from_text(cleaned))
    if not optimized:
        raise PromptError("模型返回内容为空", 502)
    return optimized, ""


def _raise_for_status(status_code: int, body: str) -> None:
    if status_code == 429:
        # 免费模型常见 1302（频率）与 1305（访问量过大），都按限流处理
        raise PromptError("GLM 免费模型繁忙或触发限流，请稍后重试", 429)
    if status_code in (401, 403):
        # 不回显上游 body，避免泄露 Key 相关信息
        logger.warning("GLM 鉴权失败，状态码 %s", status_code)
        raise PromptError("GLM API Key 无效或权限不足", 502)
    snippet = (body or "").strip()[:200]
    logger.warning("GLM 上游错误 %s：%s", status_code, snippet)
    raise PromptError(f"GLM 上游返回错误（{status_code}）", 502)


TRANSLATE_SYSTEM_PROMPT = """你是影视提示词译者。把用户给出的中文视频提示词忠实翻译成英文。

硬性要求：
1. 只做翻译，不得增删、重写或「优化」内容；信息与顺序保持一一对应。
2. 输出一条连贯完整的英文句子（可用逗号串联分句），保留原有的镜头运动、光线、环境、风格等所有要素。
3. 术语准确：镜头运动用 tracking shot / dolly in / close-up 等标准说法；浅景深 = shallow depth of field；胶片颗粒 = film grain；电影感 = cinematic。
4. 最终英文不超过 {max_length} 个字符。
5. 不要输出 JSON、markdown、引号包裹、解释或任何多余内容，只返回英文本身。"""


def _build_translate_prompt(text: str) -> str:
    return f"中文提示词：\n{text}"


async def _chat(system_prompt: str, user_prompt: str) -> OptimizeResult:
    """调用 GLM 并归一化返回；optimize / translate 共用。"""
    if not settings.glm_configured:
        raise PromptError("未配置 GLM_API_KEY", 409)

    api_key = settings.glm_api_key.get_secret_value().strip()
    url = f"{settings.glm_api_base.rstrip('/')}/chat/completions"
    body = {
        "model": settings.glm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.8,
        "max_tokens": 400,
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    attempts = max(0, settings.glm_max_retries) + 1
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=settings.glm_timeout_seconds) as client:
                response = await client.post(url, json=body, headers=headers)
            if response.status_code >= 400:
                _raise_for_status(response.status_code, response.text)
            data = response.json()
            choices = data.get("choices") or []
            if not choices:
                raise PromptError("GLM 返回结构异常：缺少 choices", 502)
            content = (choices[0].get("message") or {}).get("content") or ""
            optimized, notes = _normalize_response(content)
            usage = data.get("usage") or {}
            return OptimizeResult(
                optimized=optimized,
                notes=notes,
                tokens=usage.get("total_tokens"),
                model=str(data.get("model") or settings.glm_model),
            )
        except PromptError:
            raise
        except httpx.TimeoutException as exc:
            last_error = exc
            logger.warning("GLM 请求超时（第 %s 次）", attempt + 1)
        except httpx.HTTPError as exc:
            last_error = exc
            logger.warning("GLM 请求失败（第 %s 次）：%s", attempt + 1, exc)
        except ValueError as exc:
            # response.json() 解析失败
            raise PromptError("GLM 返回内容不是合法 JSON", 502) from exc

    if isinstance(last_error, httpx.TimeoutException):
        raise PromptError("GLM 请求超时，请稍后重试", 504)
    raise PromptError("无法连接 GLM 服务，请检查网络", 502)


async def optimize(
    text: str,
    mode: str,
    styles: list[str],
    strength: str,
    language: str = "zh",
) -> OptimizeResult:
    return await _chat(
        _build_system_prompt(language),
        _build_user_prompt(text, mode, styles, strength),
    )


async def translate(text: str) -> OptimizeResult:
    """把用户审核后的中文提示词忠实翻译为英文。"""
    return await _chat(
        TRANSLATE_SYSTEM_PROMPT.format(max_length=settings.max_prompt_length),
        _build_translate_prompt(text),
    )
