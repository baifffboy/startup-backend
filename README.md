# Backend: сервис аудита цифрового следа

FastAPI-бэкенд MVP. Принимает идентификаторы (ФИО, город, email, телефон, никнеймы), проверяет ограниченный набор открытых источников, группирует результаты, оценивает риск (low/medium/high) и даёт рекомендации по самостоятельной очистке.

## Запуск
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # необязательно
uvicorn app.main:app --reload
```
Документация API: http://localhost:8000/docs

## API
- `GET /api/health`
- `POST /api/audit` — тело: `{"full_name","city","email","phone","nicknames":[],"consent":true}`

## Источники MVP
Никнеймы: GitHub, GitLab, Habr, DEV, Keybase, Telegram, Pinterest, Steam. Email: Gravatar, Have I Been Pwned (нужен `HIBP_API_KEY`). Упоминания по ФИО/телефону: Brave Search (нужен `BRAVE_API_KEY`); без ключей даются ссылки на ручной поиск.

## Приватность
Идентификаторы не пишутся в базу и логи, обрабатываются только в рамках запроса. Нужно явное согласие (`consent`). Удаление данных с внешних сайтов не выполняется.
