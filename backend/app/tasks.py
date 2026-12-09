# -*- coding: utf-8 -*-
"""
tasks.py — фоновые задачи приложения.

НФТ-02 (защита данных): каждые 30 минут планировчик APScheduler обходит
записи submissions, у которых наступил expires_at (создание + 24 часа), и стирает
поле original_text. В базе остаются только анонимный ID, балл и комментарий.
"""

import logging
from datetime import timezone

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Submission

logger = logging.getLogger("neuroproverka.tasks")

# Как часто запускать очистку (минут). TTL в 24 часа задаётся полем expires_at.
CLEANUP_INTERVAL_MINUTES = 30


def purge_expired_texts() -> int:
    """
    Удалить исходные тексты ответов, у которых истёк срок хранения (expires_at).
    Возвращает количество очищенных записей.
    """
    from datetime import datetime

    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        stmt = select(Submission).where(
            Submission.expires_at < now,
            Submission.original_text.is_not(None),
        )
        expired = db.scalars(stmt).all()
        for sub in expired:
            sub.original_text = None  # стираем персональные данные, баллы остаются
        db.commit()
        if expired:
            logger.info("Очистка НФТ-02: удалены тексты %d работ(ы) старше 24 часов", len(expired))
        return len(expired)
    except Exception:  # noqa: BLE001 — фоновая задача не должна ронять приложение
        db.rollback()
        logger.exception("Ошибка при очистке устаревших текстов")
        return 0
    finally:
        db.close()


# Один планировщик на процесс приложения
_scheduler = BackgroundScheduler(timezone="UTC")


def start_scheduler() -> None:
    """Запустить фоновую очистку при старте FastAPI (см. lifespan в main.py)."""
    if not _scheduler.running:
        _scheduler.add_job(
            purge_expired_texts,
            trigger="interval",
            minutes=CLEANUP_INTERVAL_MINUTES,
            id="purge_expired_texts",
            replace_existing=True,
        )
        _scheduler.start()
        # Дополнительно прогоняем очистку сразу при старте сервиса
        purge_expired_texts()
        logger.info("Планировчик фоновых задач запущен (интервал %d мин)", CLEANUP_INTERVAL_MINUTES)


def stop_scheduler() -> None:
    """Остановить планировщик при завершении приложения."""
    if _scheduler.running:
        _scheduler.shutdown(wait=False)
