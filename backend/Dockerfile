# Образ серверной части «НейроПроверка»
FROM python:3.12-slim

# Не буферизировать вывод логов, не создавать .pyc файлы
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Устанавливаем зависимости сначала — этот слой кэшируется Docker
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копируем код приложения и шаблоны фронтенда
# (контекст сборки в docker-compose.yml задан как "":, поэтому пути относительные)
COPY backend/app ./app
COPY frontend/templates ./templates

# Запускаем FastAPI через uvicorn на порту 8000
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
