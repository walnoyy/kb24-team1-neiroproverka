# -*- coding: utf-8 -*-
"""
main.py — точка входа FastAPI приложения «НейроПроверка».

Здесь:
  * подключение шаблонов Jinja2 и статика HTMX;
  * POST /upload-rubric   — загрузка критериев оценки (ФТ-01);
  * POST /check           — загрузка ответов студентов + асинхронная оценка
    через Ollama с анонимизацией (ФТ-02, ФТ-03, НФТ-01, НФТ-03), обработка
    таймаута 30 секунд (ФТ-05);
  * GET /download/{batch} — выдача CSV-отчёта: ID студента, Балл, Комментарий (ФТ-04);
  * фоновая очистка текстов через 24 часа при старте/остановке (НФТ-02).

Все роуты возвращают HTML-фрагменты, поэтому фронтенд работает через HTMX
без перезагрузки страницы.
"""

import io
import logging
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pandas as pd
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db, init_db
from app.models import Rubric, Submission
from app.services import file_parser, ollama_service
from app.services.anonymizer import build_anonymous_dataset
from app.tasks import start_scheduler, stop_scheduler

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("neuroproverka")

# Папка шаблонов: в Docker это /app/templates, локально — ../frontend/templates
TEMPLATES_DIR = Path(os.getenv("TEMPLATES_DIR", Path(__file__).resolve().parents[2] / "frontend" / "templates"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    """При старте — создать таблицы и запустить планировщик очистки (НФТ-02)."""
    init_db()
    start_scheduler()
    logger.info("База данных инициализирована, фоновые задачи запущены")
    yield
    stop_scheduler()


app = FastAPI(title="НейроПроверка", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Хранилище последнего отчёта в памяти процесса: batch_id -> DataFrame (для скачивания CSV)
# В MVP этого достаточно; при рестарте сервиса отчёт можно пересобрать из БД.
_report_cache: dict[str, pd.DataFrame] = {}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db)):
    """Главная страница: формы загрузки критериев и ответов (HTMX)."""
    # Покажем последние загруженные рубрики, чтобы преподаватель мог выбрать
    rubrics = db.scalars(select(Rubric).order_by(Rubric.created_at.desc()).limit(10)).all()
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "rubrics": rubrics, "result": None, "error": None},
    )


@app.post("/upload-rubric", response_class=HTMLResponse)
async def upload_rubric(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """ФТ-01: принять TXT/DOCX с критериями, сохранить текст в таблицу rubrics."""
    error = None
    try:
        data = await file.read()
        rubric_text = file_parser.parse_rubric(file.filename or "", data)
        rubric = Rubric(text=rubric_text)
        db.add(rubric)
        db.commit()
        db.refresh(rubric)
        logger.info("Загружена рубрика id=%d из файла %s", rubric.id, file.filename)
    except ValueError as exc:
        db.rollback()
        error = str(exc)
        rubric = None

    rubrics = db.scalars(select(Rubric).order_by(Rubric.created_at.desc()).limit(10)).all()
    return templates.TemplateResponse(
        "partials/rubric_list.html",
        {"request": request, "rubrics": rubrics, "error": error},
    )


@app.post("/check", response_class=HTMLResponse)
async def check_answers(
    request: Request,
    answers_file: UploadFile = File(...),
    rubric_id: int = Form(...),
    db: Session = Depends(get_db),
):
    """
    ФТ-02/03/04, НФТ-01/03/05: основной сценарий проверки.

    1. Читаем файл с ответами (CSV/DOCX/TXT).
    2. Анонимизируем ФИО -> student_XXX (ФТ-03).
    3. Асинхронно и параллельно отправляем тексты в Ollama (НФТ-03).
       При таймауте 30 секунд показываем понятное сообщение (ФТ-05).
    4. Сохраняем результаты в submissions; исходные тексты помечены expires_at (+24 ч).
    5. Возвращаем HTML-таблицу результатов + ссылку на скачивание CSV (ФТ-04).
    """
    error = None
    results_rows: list[dict] = []

    rubric = db.get(Rubric, rubric_id)
    if rubric is None:
        return templates.TemplateResponse(
            "partials/results.html",
            {"request": request, "rows": [], "csv_url": None,
             "error": "Сначала загрузите файл с критериями оценки и выберите его."},
        )

    try:
        # --- Шаг 1. Разбор файла с ответами ---
        data = await answers_file.read()
        answers = file_parser.parse_answers(answers_file.filename or "", data)

        # --- Шаг 2. Анонимизация ФИО перед отправкой в модель (ФТ-03) ---
        dataset = build_anonymous_dataset([(a.full_name, a.text) for a in answers])
        texts_for_model = [item["anonymized_text"] for item in dataset]

        # --- Шаг 3. Параллельная оценка через Ollama (НФТ-03, промпт по НФТ-01) ---
        verdicts = await ollama_service.grade_many(rubric.text, texts_for_model)

        # --- Шаг 4. Сохранение в БД (тексты живут 24 часа — НФТ-02) ---
        timeout_count = 0
        for item, (score, comment, err) in zip(dataset, verdicts):
            if err:
                if "30 секунд" in err:
                    timeout_count += 1
                logger.warning("Работа %s не оценена: %s", item["student_id"], err)
            sub = Submission(
                rubric_id=rubric.id,
                student_id=item["student_id"],
                original_text=item["anonymized_text"],  # уже без ФИО
                score=score,
                comment=comment if comment else err,
            )
            db.add(sub)
            results_rows.append(
                {
                    "student_id": item["student_id"],
                    "full_name": item["full_name"] or "—",
                    "score": score,
                    "comment": comment,
                    "error": err,
                }
            )
        db.commit()

        # Если вообще ни одна работа не оценена и причина — таймаут (ФТ-05)
        if all(r["error"] for r in results_rows):
            if timeout_count == len(results_rows):
                error = (
                    "⏱ Локальная модель Ollama не ответила в течение 30 секунд. "
                    "Возможно, модель ещё загружается в память — попробуйте повторить проверку."
                )
            else:
                error = results_rows[0]["error"] or "Не удалось получить оценку модели. Повторите попытку."
            results_rows = []

        # --- Шаг 5. Формируем CSV-отчёт (ФТ-04) ---
        csv_url = None
        if results_rows and not error:
            df = pd.DataFrame(
                results_rows, columns=["student_id", "score", "comment"]
            )[["student_id", "score", "comment"]]
            df.columns = ["ID студента", "Балл", "Комментарий с цитатами"]
            batch_id = uuid.uuid4().hex
            _report_cache[batch_id] = df
            csv_url = f"/download/{batch_id}"

    except ValueError as exc:
        # Ошибки разбора файлов — понятным текстом пользователю
        db.rollback()
        error = str(exc)
        results_rows = []
        csv_url = None
    except Exception as exc:  # noqa: BLE001 — network/OS errors
        db.rollback()
        logger.exception("Ошибка при проверке работ")
        error = f"Внутренняя ошибка сервиса: {exc}. Попробуйте повторить попытку."
        results_rows = []
        csv_url = None

    return templates.TemplateResponse(
        "partials/results.html",
        {"request": request, "rows": results_rows, "csv_url": csv_url, "error": error},
    )


@app.get("/download/{batch_id}")
def download_csv(batch_id: str):
    """
    ФТ-04: отдать готовый CSV-файл с колонками: ID студента, Балл, Комментарий.
    Кодировка utf-8-sig — чтобы Excel корректно открыл кириллицу.
    """
    df = _report_cache.get(batch_id)
    if df is None:
        # Отчёт мог потеряться после рестарта — собираем заново из последней пачки БД
        return HTMLResponse(
            "<p class='error'>Отчёт не найден (возможно, сервис был перезапущен). "
            "Повторите проверку.</p>",
            status_code=404,
        )
    buffer = io.StringIO()
    df.to_csv(buffer, index=False, sep=";", encoding="utf-8")
    content = buffer.getvalue().encode("utf-8-sig")
    return StreamingResponse(
        io.BytesIO(content),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="results.csv"'},
    )


@app.get("/health")
def health():
    """Простая проверка живости сервиса."""
    return {"status": "ok"}
