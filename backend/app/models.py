# -*- coding: utf-8 -*-
"""
models.py — модели таблиц базы данных PostgreSQL (SQLAlchemy ORM).

Таблицы:
    rubrics     — загруженные критерии оценки (текст рубрикатора);
    submissions — проверки студенческих работ: анонимный ID, балл, комментарий.

НФТ-02 (защита данных): у каждой записи submissions есть поле expires_at.
Через 24 часа после проверки фоновая задача (tasks.py) стирает original_text,
в БД остаются только баллы и комментарии.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

# Срок хранения исходных текстов ответов (НФТ-02): 24 часа
TEXT_RETENTION_HOURS = 24

# BigInteger автоинкремент работает в PostgreSQL; для SQLite (тесты) — Integer
BigIntId = BigInteger().with_variant(Integer, "sqlite")


def utcnow() -> datetime:
    """Текущее время в UTC (timezone-aware)."""
    return datetime.now(timezone.utc)


class Rubric(Base):
    """Критерии оценки, загруженные преподавателем (TXT или DOCX)."""

    __tablename__ = "rubrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, comment="Текст критериев оценки")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    # Одна рубрика -> много проверок
    submissions: Mapped[list["Submission"]] = relationship(back_populates="rubric")


class Submission(Base):
    """Результат проверки одного ответа студента."""

    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True, autoincrement=True)

    rubric_id: Mapped[int] = mapped_column(
        ForeignKey("rubrics.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Анонимный идентификатор вида student_001 (ФИО в БД не хранится — ФТ-03)
    student_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="Анонимный ID студента")

    # Исходный текст ответа. Удаляется/обнуляется фоновой задачей через 24 часа (НФТ-02)
    original_text: Mapped[str | None] = mapped_column(Text, nullable=True, comment="Текст ответа (хранится 24 часа)")

    score: Mapped[float | None] = mapped_column(Float, nullable=True, comment="Балл, выставленный моделью")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True, comment="Комментарий с цитатами из текста")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    # Момент, после которого original_text должен быть удалён
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: utcnow() + timedelta(hours=TEXT_RETENTION_HOURS),
        nullable=False,
        index=True,
        comment="Через 24 часа исходный текст удаляется",
    )

    rubric: Mapped[Rubric] = relationship(back_populates="submissions")
