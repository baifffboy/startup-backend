import os, sys
import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def make_handler(calls=None, **overrides):
    """Заглушка внешних сервисов. overrides: имя_сайта -> httpx.Response | callable."""
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if calls is not None:
            calls.append(url)
        for key, val in overrides.items():
            if key in url:
                return val(request) if callable(val) else val
        if "github.com/ivan" in url:
            return httpx.Response(200, text="profile")
        if "gitlab.com/api/v4/users" in url:
            return httpx.Response(200, json=[{"id": 1}])
        if "t.me/ivan" in url:
            return httpx.Response(200, text='<div class="tgme_page_title">Ivan</div>')
        if "gravatar.com" in url:
            return httpx.Response(200, content=b"img")
        return httpx.Response(404)
    return handler


@pytest.fixture
def mock_http(monkeypatch):
    """Подменяет httpx.AsyncClient: все запросы идут в заглушку. Возвращает список вызовов."""
    class Calls(list):
        overrides: dict

    calls = Calls()
    calls.overrides = {}
    real = httpx.AsyncClient

    class Client(real):
        def __init__(self, *a, **k):
            k["transport"] = httpx.MockTransport(make_handler(calls, **calls.overrides))
            super().__init__(*a, **k)

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    return calls


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("HIBP_API_KEY", "BRAVE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
