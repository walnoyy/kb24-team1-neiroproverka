# -*- coding: utf-8 -*-
"""
anonymizer.py — замена ФИО студентов на анонимные идентификаторы (ФТ-03).

Перед отправкой текста в Ollama:
  1. Каждому студенту выдаётся ID вида student_001, student_002 ...
  2. Все упоминания ФИО (фамилия, фамилия+инициалы, имя-отчество) вырезаются
     из текста ответа, чтобы персональные данные не попадали в модель.
"""

import re

# Фамилия: кириллица, заглавная буква + строчные/дефис (Иванов, Петрова-Водкина)
_SURNAME_RE = r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)*"
# Инициалы: «И.» или «И. И.»
_INITIALS_RE = r"(?:[А-ЯЁ]\.\s?[А-ЯЁ]\.?|[А-ЯЁ]\.)"
# Имя и отчество целиком (для варианта «Иван Иванович»)
_FIRST_PATRONYMIC_RE = r"[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+"

# Паттерны ФИО в разных порядках и с инициалами/полными именами
_NAME_PATTERNS = [
    re.compile(_SURNAME_RE + r",\s*" + _FIRST_PATRONYMIC_RE),          # Иванов, Иван Иванович
    re.compile(_SURNAME_RE + r"\s+" + _FIRST_PATRONYMIC_RE),           # Иванов Иван Иванович
    re.compile(_SURNAME_RE + r"\s+" + _INITIALS_RE),                   # Иванов И. И. / Иванов И.
    re.compile(_FIRST_PATRONYMIC_RE + r"\s+" + _SURNAME_RE),           # Иван Иванович Иванов
]


def make_student_id(index: int) -> str:
    """Анонимный идентификатор по порядку: 0 -> student_001."""
    return f"student_{index + 1:03d}"


def anonymize_text(text: str, full_name: str, student_id: str) -> str:
    """
    Убрать из текста все варианты ФИО и подставить анонимный ID.

    :param text: исходный текст ответа студента
    :param full_name: известное ФИО (может быть пустым, если не указано отдельно)
    :param student_id: анонимный идентификатор (student_XXX)
    :return: текст без персональных данных
    """
    result = text

    if full_name.strip():
        # 1. Вырезаем точное ФИО во всех падежеподобных начертаниях
        escaped = re.escape(full_name.strip())
        result = re.sub(escaped, student_id, result, flags=re.IGNORECASE)

        # 2. Вырезаем варианты «фамилия + инициалы», «фамилия имя отчество» и т.п.
        for pattern in _NAME_PATTERNS:
            result = pattern.sub(student_id, result)

        # 3. Если в known ФИО есть явная фамилия — уберём её одиночные упоминания
        surname_match = re.match(_SURNAME_RE, full_name.strip())
        if surname_match:
            surname = surname_match.group(0)
            # Только как отдельное слово (чтобы не задеть обычные слова)
            result = re.sub(rf"\b{re.escape(surname)}\b", student_id, result, flags=re.IGNORECASE)

    # Лишние пробелы после замен
    result = re.sub(r"[ \t]{2,}", " ", result)
    return result.strip()


def build_anonymous_dataset(answers: list[tuple[str, str]]) -> list[dict]:
    """
    Превратить список (ФИО, текст) в анонимизированный набор для отправки в модель.

    :param answers: [(full_name, text), ...] в порядке следования в файле
    :return: [{"student_id": ..., "full_name": ..., "anonymized_text": ...}, ...]
    """
    dataset = []
    for i, (full_name, text) in enumerate(answers):
        sid = make_student_id(i)
        dataset.append(
            {
                "student_id": sid,                       # анонимный ID для отчёта
                "full_name": full_name,                  # хранится только в памяти запроса
                "anonymized_text": anonymize_text(text, full_name, sid),
            }
        )
    return dataset
