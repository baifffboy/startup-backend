"""HTTP-уровень: CORS, валидация, health. Нужен установленный fastapi + email-validator."""
import pytest

pytest.importorskip("fastapi")
testclient = pytest.importorskip("fastapi.testclient")
from app import main  # noqa: E402

client = testclient.TestClient(main.app)
ORIGIN = "http://localhost:8080"


@pytest.fixture(autouse=True)
def reset():
    main._hits.clear()


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_cors_preflight_allows_client_origin():
    r = client.options("/api/audit", headers={
        "Origin": ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == ORIGIN
    assert "POST" in r.headers["access-control-allow-methods"]


def test_cors_preflight_rejects_foreign_origin():
    r = client.options("/api/audit", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_headers_on_error_response():
    r = client.post("/api/audit", json={"consent": False, "nicknames": ["x"]}, headers={"Origin": ORIGIN})
    assert r.status_code == 400 and r.headers["access-control-allow-origin"] == ORIGIN
    assert "согласие" in r.json()["detail"]


def test_invalid_email_is_422():
    r = client.post("/api/audit", json={"email": "not-an-email", "consent": True})
    assert r.status_code == 422


def test_too_many_nicknames_is_422():
    r = client.post("/api/audit", json={"nicknames": list("abcdef"), "consent": True})
    assert r.status_code == 422


def test_rate_limit_returns_429():
    codes = [client.post("/api/audit", json={"consent": False, "nicknames": ["x"]}).status_code for _ in range(7)]
    assert codes[:5] == [400] * 5 and 429 in codes[5:]
