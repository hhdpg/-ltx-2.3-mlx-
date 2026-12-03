"""提示词优化接口：独立的 GLM 优化入口，不参与本地推理队列。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services import prompt_service
from app.utils.validators import (
    PROMPT_OPTIMIZE_LANGUAGES,
    ValidationError,
    validate_optimize_language,
    validate_optimize_mode,
    validate_optimize_strength,
    validate_optimize_styles,
    validate_optimize_text,
    validate_translate_text,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/prompt", tags=["prompt"])


class OptimizeRequest(BaseModel):
    text: str = Field(min_length=1)
    mode: str = "t2v"
    styles: list[str] = Field(default_factory=list)
    strength: str = "standard"
    language: str = "zh"


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1)


class OptimizeResponse(BaseModel):
    optimized: str
    notes: str = ""
    tokens: int | None = None
    model: str


class PromptConfigResponse(BaseModel):
    configured: bool
    model: str
    max_input_length: int
    max_prompt_length: int
    modes: list[str]
    strengths: list[str]
    styles: list[str]
    languages: list[str]


@router.get("/config", response_model=PromptConfigResponse)
def read_config() -> PromptConfigResponse:
    return PromptConfigResponse(
        configured=settings.glm_configured,
        model=settings.glm_model,
        max_input_length=settings.glm_max_input_length,
        max_prompt_length=settings.max_prompt_length,
        modes=["t2v", "i2v", "extend", "retake"],
        strengths=["light", "standard", "rich"],
        styles=["cinematic", "documentary", "animation", "commercial", "anime", "realistic"],
        languages=list(PROMPT_OPTIMIZE_LANGUAGES),
    )


@router.post("/optimize", response_model=OptimizeResponse)
async def optimize_prompt(payload: OptimizeRequest) -> OptimizeResponse:
    try:
        text = validate_optimize_text(payload.text)
        mode = validate_optimize_mode(payload.mode)
        strength = validate_optimize_strength(payload.strength)
        styles = validate_optimize_styles(payload.styles)
        language = validate_optimize_language(payload.language)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    try:
        result = await prompt_service.optimize(text, mode, styles, strength, language)
    except prompt_service.PromptError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    logger.info(
        "提示词优化完成 mode=%s strength=%s lang=%s styles=%s tokens=%s",
        mode,
        strength,
        language,
        ",".join(styles) or "-",
        result.tokens,
    )
    return OptimizeResponse(
        optimized=result.optimized,
        notes=result.notes,
        tokens=result.tokens,
        model=result.model,
    )


@router.post("/translate", response_model=OptimizeResponse)
async def translate_prompt(payload: TranslateRequest) -> OptimizeResponse:
    """把用户审核后的中文提示词忠实翻译成英文。"""
    try:
        text = validate_translate_text(payload.text)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    try:
        result = await prompt_service.translate(text)
    except prompt_service.PromptError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    logger.info("提示词翻译完成 chars=%s tokens=%s", len(text), result.tokens)
    return OptimizeResponse(
        optimized=result.optimized,
        notes="",
        tokens=result.tokens,
        model=result.model,
    )
