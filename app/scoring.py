"""Классификация, оценка риска и рекомендации по очистке."""

RECOMMENDATIONS = {
    "profile": ("Если аккаунт ваш и не нужен — удалите его в настройках; если нужен — ограничьте видимость профиля.", None),
    "email_exposure": ("Смените пароль, включите 2FA и удалите аккаунты на скомпрометированных сервисах.", "https://haveibeenpwned.com/"),
    "photo": ("Замените или удалите публичное фото; проверьте настройки приватности аватара.", "https://gravatar.com/profile"),
    "contact": ("Уберите контакт с публичной страницы или запросите удаление у владельца сайта.", "https://myactivity.google.com/results-about-you"),
    "mention": ("Свяжитесь с владельцем сайта или запросите удаление из поиска Google.", "https://myactivity.google.com/results-about-you"),
    "publication": ("Просмотрите публикацию; если она не нужна — удалите её или ограничьте доступ в настройках площадки.", None),
    "manual": ("Откройте ссылку и проверьте результаты вручную.", None),
}

CATEGORY_TITLES = {
    "profile": "Аккаунты и профили",
    "photo": "Фотографии",
    "contact": "Контактные данные",
    "mention": "Упоминания",
    "email_exposure": "Утечки данных",
    "publication": "Публикации",
    "manual": "Ручная проверка",
}


def risk_level(kind: str, confidence: float) -> str:
    base = {"email_exposure": 3, "contact": 3, "photo": 2, "profile": 2, "publication": 2, "mention": 1, "manual": 1}.get(kind, 1)
    if confidence < 0.5:
        base -= 1
    return {1: "low", 2: "medium"}.get(base, "high") if base > 0 else "low"


def enrich(item: dict) -> dict:
    kind = item["kind"]
    text, url = RECOMMENDATIONS.get(kind, RECOMMENDATIONS["manual"])
    item["category"] = CATEGORY_TITLES.get(kind, "Другое")
    item["risk"] = risk_level(kind, item["confidence"])
    item["recommendation"] = {"text": text, "url": url}
    return item
