# -*- coding: utf-8 -*-
"""
schemas.py — Pydantic-схемы для валидации входных/выходных данных API.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RubricOut(BaseModel):
    """Ответ API: загруженная рубрика (без полного текста, только превью)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    preview: str = Field(description="Первые 120 символов текста критериев")
    created_at: datetime


class SubmissionOut(BaseModel):
    """Ответ API: результат проверки одной работы."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    student_id: str = Field(description="Анонимный идентификатор, напр. student_001")
    score: float | None = Field(default=None, description="Балл по рубрике")
    comment: str | None = Field(default=None, description="Комментарий модели с цитатами")
    created_at: datetime
    expires_at: datetime = Field(description="Когда будет удалён исходный текст (через 24 ч)")


class CheckBatchOut(BaseModel):
    """Итог пакетной проверки: привязка к рубрике и списку результатов."""

    rubric_id: int
    results: list[SubmissionOut]


class OllamaVerdict(BaseModel):
    """
    Строгая схема ответа языковой модели (НФТ-01):
    JSON с полями score и comment.
    """

    score: float = Field(ge=0, le=100, description="Балл от 0 до 100")
    comment: str = Field(min_length=1, description="Комментарий с обязательными цитатами из текста")
