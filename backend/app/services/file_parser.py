# -*- coding: utf-8 -*-
"""
file_parser.py — чтение загруженных файлов.

Поддерживаемые форматы:
    TXT  — простой текст (критерии или ответы);
    DOCX — документ Word (каждый непустой абзац = отдельная запись);
    CSV  — таблица, где каждая строка содержит ФИО и текст ответа (ФТ-02).

Все функции принимают bytes (содержимое файла) и возвращают структурированные
данные; исключения превращаются в понятные пользователю сообщения ValueError.
"""

import csv
import io
import re
from dataclasses import dataclass

from docx import Document


@dataclass
class StudentAnswer:
    """Один ответ студента: ФИО + текст."""

    full_name: str
    text: str


# Регулярка «похоже на ФИО»: фамилия + (инициалы | имя [отчество])
_NAME_RE = re.compile(
    r"^[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)*"
    r"(?:[,\s]+(?:[А-ЯЁ]\.\s*){1,2}|[,\s]+[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+)?)$"
)


def _looks_like_name(line: str) -> bool:
    """Проверка, что строка выглядит как ФИО (Иванов И. И. / Иванов Иван Иванович)."""
    line = line.strip()
    return 0 < len(line) <= 70 and bool(_NAME_RE.match(line))


def _decode_text(data: bytes) -> str:
    """Декодируем txt/csv: пробуем UTF-8 (в т.ч. с BOM), затем Windows-1251."""
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    # Если оба варианта не подошли — декодируем «как получится», чтобы не падать
    return data.decode("utf-8", errors="replace")


def parse_rubric(filename: str, data: bytes) -> str:
    """
    ФТ-01: прочитать файл с критериями оценки (TXT или DOCX) и вернуть единый текст.
    """
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if ext == "txt":
        text = _decode_text(data).strip()
    elif ext == "docx":
        doc = Document(io.BytesIO(data))
        # Склеиваем непустые абзацы в один текст рубрики
        text = "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
        # Таблицы рубрикатора тоже важны — добавляем их содержимое
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    text += "\n" + " | ".join(cells)
        text = text.strip()
    else:
        raise ValueError(f"Файл критериев должен быть в формате TXT или DOCX, получен: .{ext}")

    if not text:
        raise ValueError("Файл с критериями пуст — проверьте, что в нём есть текст.")
    return text


def parse_answers(filename: str, data: bytes) -> list[StudentAnswer]:
    """
    ФТ-02: прочитать файл с ответами студентов (CSV, DOCX или TXT).

    CSV  — каждая строка: ФИО и текст ответа. Ищем колонки по названиям
           («фио/студент/name» и «ответ/текст/text»), иначе берём первые две колонки.
    DOCX — каждый непустой абзац = одна работа; если абзац начинается с ФИО
           («Иванов И. И.» и далее текст), ФИО отделяется от ответа.
    TXT  — работы разделяются пустой строкой или маркером "---"; первая строка
           блока считается ФИО, остальное — текстом ответа.
    """
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if ext == "csv":
        answers = _parse_csv(_decode_text(data))
    elif ext == "docx":
        doc = Document(io.BytesIO(data))
        blocks = _group_docx_paragraphs([p.text.strip() for p in doc.paragraphs if p.text.strip()])
        answers = _split_blocks(blocks)
    elif ext == "txt":
        raw = _decode_text(data)
        # Разделители блоков: пустая строка либо строка из минусов
        blocks, current = [], []
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped or set(stripped) == {"-"}:
                if current:
                    blocks.append("\n".join(current).strip())
                    current = []
            else:
                current.append(stripped)
        if current:
            blocks.append("\n".join(current).strip())
        answers = _split_blocks(blocks)
    else:
        raise ValueError(
            f"Файл с ответами должен быть в формате CSV, DOCX или TXT, получен: .{ext}"
        )

    answers = [a for a in answers if a.text.strip()]
    if not answers:
        raise ValueError("В файле не найдено ни одного текста ответа — проверьте формат файла.")
    return answers


def _parse_csv(text: str) -> list[StudentAnswer]:
    """Разбор CSV: ФИО + текст ответа в каждой строке."""
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return []

    name_idx, text_idx = 0, 1  # значения по умолчанию — первые две колонки

    # Пытаемся распознать заголовок и найти нужные колонки по названиям
    header = [c.strip().lower() for c in rows[0]]
    name_keys = ("фио", "фамилия", "студент", "name", "student")
    text_keys = ("ответ", "текст", "response", "text", "answer")
    has_header = any(any(k in h for k in name_keys + text_keys) for h in header)
    if has_header:
        for i, h in enumerate(header):
            if name_idx is not None and any(k in h for k in name_keys):
                name_idx = i
            elif text_idx is not None and any(k in h for k in text_keys):
                text_idx = i
        rows = rows[1:]  # убираем строку заголовка

    answers: list[StudentAnswer] = []
    for row in rows:
        if len(row) <= max(name_idx, text_idx):
            continue  # строка короче ожидаемого — пропускаем
        full_name = row[name_idx].strip()
        answer_text = row[text_idx].strip()
        if answer_text:
            answers.append(StudentAnswer(full_name=full_name, text=answer_text))
    return answers


def _group_docx_paragraphs(paragraphs: list[str]) -> list[str]:
    """
    В DOCX каждая работа обычно оформлена как «абзац с ФИО» + следующие абзацы
    с текстом ответа. Группируем абзацы в блоки: новый блок начинается там,
    где абзац похож на ФИО (или это первый абзац).
    """
    blocks: list[list[str]] = []
    for p in paragraphs:
        if not blocks or _looks_like_name(p):
            blocks.append([p])
        else:
            blocks[-1].append(p)
    return ["\n".join(b) for b in blocks]


def _split_blocks(blocks: list[str]) -> list[StudentAnswer]:
    """
    Из списка текстовых блоков выделить ФИО и ответ.
    Если первая строка блока похожа на ФИО (фамилия + инициалы) — отделяем её.
    """
    answers: list[StudentAnswer] = []
    for block in blocks:
        lines = block.splitlines()
        first = lines[0].strip() if lines else ""
        # Строгая проверка: первая строка блока выглядит именно как ФИО
        if len(lines) > 1 and _looks_like_name(first):
            answers.append(StudentAnswer(full_name=first, text="\n".join(lines[1:]).strip()))
        else:
            # Отдельного ФИО нет — student_id всё равно будет выдан анонимизатором
            answers.append(StudentAnswer(full_name="", text=block))
    return answers
