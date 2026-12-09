# -*- coding: utf-8 -*-
"""
database.py — настройка подключения к PostgreSQL через SQLAlchemy.

Строка подключения берётся из переменной окружения DATABASE_URL
(задаётся в docker-compose.yml). Если переменная не задана — используется
локальный Postgres по умолчанию (удобно при запуске без Docker).
"""

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# URL вида postgresql+psycopg2://user:password@host:port/dbname
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg2://neuro:neuro_password@localhost:5432/neuroproverka",
)

# pool_pre_ping — автоматически переподключаться, если PostgreSQL закрыла соединение
engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)

# Фабрика сессий: SessionLocal() даёт объект сессии для работы с БД
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

# Базовый класс для всех моделей таблиц
Base = declarative_base()


def init_db() -> None:
    """Создать таблицы в БД, если их ещё нет (вызывается при старте приложения)."""
    # Импорт models здесь, чтобы Base знал обо всех таблицах к моменту create_all
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)


def get_db():
    """
    Зависимость FastAPI: выдаёт сессию БД на время запроса и гарантированно
    закрывает её после завершения.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
