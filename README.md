# Backend: сервис аудита цифрового следа

FastAPI-бэкенд MVP. Принимает идентификаторы (ФИО, город, email, телефон, никнеймы), проверяет ограниченный набор открытых источников, группирует результаты, оценивает риск (low/medium/high) и даёт рекомендации по самостоятельной очистке.

## Запуск
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # необязательно, подхватывается автоматически
uvicorn app.main:app --reload
```
Документация API: http://localhost:8000/docs

## API
- `GET /api/health`
- `POST /api/audit` — тело: `{"full_name","city","email","phone","nicknames":[],"consent":true}`

## CORS
Разрешённые источники задаются в `CORS_ORIGINS` (через запятую, без пути и завершающего `/`). Разрешены только методы GET, POST, OPTIONS и заголовок Content-Type, cookies не используются. Страница, открытая как `file://`, работать не будет — запускайте клиент через `python -m http.server 8080`. Для продакшена укажите точный адрес клиента, например `https://baifffboy.github.io`.

## Тесты
```bash
pip install -r requirements-dev.txt
pytest
```
Внешние сервисы заменены заглушками (`httpx.MockTransport`), интернет не нужен. `tests/test_http.py` проверяет CORS и валидацию через `TestClient`.

## Источники MVP
Никнеймы: GitHub, GitLab, Habr, DEV, Keybase, Telegram, Pinterest, Steam. Email: Gravatar, Have I Been Pwned (нужен `HIBP_API_KEY`). Упоминания по ФИО/телефону: Brave Search (нужен `BRAVE_API_KEY`); без ключей даются ссылки на ручной поиск.

## Приватность
Для проверки данные передаются внешним сервисам: email — в Gravatar (MD5-хеш) и Have I Been Pwned; ФИО, телефон и email — в Brave Search (если заданы ключи); никнеймы — на проверяемые площадки. Об этом нужно сообщать пользователю в согласии. Лимит: 5 запросов в минуту с одного IP (в памяти процесса).

Идентификаторы не пишутся в базу и логи, обрабатываются только в рамках запроса. Нужно явное согласие (`consent`). Удаление данных с внешних сайтов не выполняется.
