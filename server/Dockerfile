# Образ сервера Django для розробки (docker compose). Не для роботи в інтернеті.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Спершу лише список пакетів — так Docker не перевстановлює їх при кожній зміні коду.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 8000

# Міграції бази, потім сервер розробки, доступний з інших контейнерів (0.0.0.0).
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py runserver 0.0.0.0:8000"]
