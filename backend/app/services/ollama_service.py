# -*- coding: utf-8 -*-
"""
ollama_service.py — обращение к локальному Ollama API (модель Llama-3-8B-Instruct).

Требования, которые здесь закрыты:
  * ФТ-05: таймаут запроса — 30 секунд; при таймауте/ошибке бросается
    OllamaTimeoutError / OllamaError с понятным текстом для пользователя.
  * НФТ-01: промпт строго требует JSON вида {"score": ..., "comment": ...}
    со ссылками на цитаты; дополнительно используется format="json".
  * НФТ-03: асинхронные вызовы через httpx.AsyncClient + asyncio.gather,
    чтобы не блокировать интерфейс и обрабатывать работы параллельно.
"""

import asyncio
import json
import os
import re

import httpx

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3:8b-instruct-q4_0")

# Жёсткий лимит ожидания ответа модели — 30 секунд (ФТ-05)
OLLAMA_TIMEOUT_SECONDS = 180

# Ограничение длины текста в промпте (Llama-3 контекст 8k токенов, берём с запасом)
MAX_TEXT_CHARS = 6000


class OllamaTimeoutError(Exception):
    """Ollama не ответила за 30 секунд — просим пользователя повторить попытку."""


class OllamaError(Exception):
    """Любая другая ошибка взаимодействия с моделью (не запущена, битый JSON и т.п.)."""


def build_prompt(rubric_text: str, student_text: str) -> str:
    """
    Собрать промпт по НФТ-01: модель обязана ответить строго JSON
    с полями score и comment, где comment содержит цитаты из текста студента.
    """
    rubric = rubric_text[:MAX_TEXT_CHARS]
    answer = student_text[:MAX_TEXT_CHARS]
    return (
        "Ты — строгий эксперт-оценщик студенческих работ.\n\n"
        f"КРИТЕРИИ ОЦЕНКИ:\n{rubric}\n\n"
        f"ОТВЕТ СТУДЕНТА (обезличенный):\n{answer}\n\n"
        "Оцени ответ по критериям от 0 до 100 баллов.\n"
        "Ответь СТРОГО одним JSON-объектом без пояснений и markdown, формата:\n"
        '{"score": <число от 0 до 100>, "comment": "<краткий комментарий на русском языке '
        'с обязательными прямыми цитатами из текста студента в кавычках, обосновывающими балл>"}\n'
        "Пример правильного ответа:\n"
        '{"score": 72, "comment": "Студент верно раскрыл тему: \\"фотосинтез — это...\\". '
        'Однако отсутствует вывод, автор пишет лишь: \\"и так далее\\"."}\n'
        "Верни только JSON."
    )


def _extract_json(raw: str) -> dict:
    """
    Достать JSON из ответа модели. Модель может обернуть его в ```json ... ```
    или добавить текст вокруг — ищем первую сбалансированную {...} конструкцию.
    """
    raw = raw.strip()
    # 1. Прямой парсинг
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # 2. Извлекаем подстроку между первой { и последней }
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        candidate = raw[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass
    raise OllamaError(
        "Модель вернула ответ не в формате JSON. Попробуйте повторить проверку."
    )


def _normalize_verdict(data: dict) -> tuple[float, str]:
    """Проверить и привести JSON-ответ к виду (score, comment)."""
    if "score" not in data or "comment" not in data:
        raise OllamaError("В ответе модели нет полей 'score' и 'comment'. Повторите попытку.")
    try:
        # Допускаем строковые числа вида "72" или "72 балла"
        score_raw = re.search(r"\d+(?:[.,]\d+)?", str(data["score"]))
        score = float(score_raw.group(0).replace(",", ".")) if score_raw else 0.0
    except (TypeError, ValueError):
        raise OllamaError("Не удалось прочитать балл из ответа модели. Повторите попытку.")
    score = max(0.0, min(100.0, score))  # клампим в диапазон 0..100
    comment = str(data["comment"]).strip() or "Комментарий не получен."
    return score, comment


async def grade_answer(client: httpx.AsyncClient, rubric_text: str, student_text: str) -> tuple[float, str]:
    """
    Оценить один ответ. Возвращает (score, comment).
    Бросает OllamaTimeoutError при превышении 30 секунд (ФТ-05).
    """
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": build_prompt(rubric_text, student_text),
        "stream": False,
        "format": "json",               # просим Ollama вернуть именно JSON
        "options": {"temperature": 0.1},  # минимальная фантазия — нужна стабильная оценка
    }
    try:
        resp = await client.post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json=payload,
            timeout=httpx.Timeout(OLLAMA_TIMEOUT_SECONDS, connect=10.0),
        )
        resp.raise_for_status()
    except httpx.TimeoutException as exc:
        raise OllamaTimeoutError(
            "Локальная модель Ollama не ответила в течение 30 секунд. "
            "Возможно, она загружается или перегружена — попробуйте повторить проверку ещё раз."
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise OllamaError(
            f"Ollama вернула ошибку HTTP {exc.response.status_code}. "
            "Проверьте, что контейнер ollama запущен и модель загружена."
        ) from exc
    except httpx.HTTPError as exc:
        raise OllamaError(
            "Не удалось связаться с Ollama по адресу {url}. "
            "Убедитесь, что сервис запущен (docker-compose up -d ollama).".format(url=OLLAMA_BASE_URL)
        ) from exc

    body = resp.json()
    raw_answer = body.get("response", "")
    data = _extract_json(raw_answer)
    return _normalize_verdict(data)


async def grade_many(rubric_text: str, texts: list[str], concurrency: int = 4) -> list[tuple[float | None, str | None, str | None]]:
    """
    НФТ-03: параллельная оценка списка ответов.

    :return: для каждого текста кортеж (score, comment, error_message).
             Если работа не оценена — score/comment = None, error_message заполнена.
    """
    semaphore = asyncio.Semaphore(concurrency)  # не заваливаем локальную модель

    async def one(client: httpx.AsyncClient, text: str):
        async with semaphore:
            try:
                score, comment = await grade_answer(client, rubric_text, text)
                return score, comment, None
            except (OllamaTimeoutError, OllamaError) as exc:
                return None, None, str(exc)

    async with httpx.AsyncClient() as client:
        return await asyncio.gather(*(one(client, t) for t in texts))
