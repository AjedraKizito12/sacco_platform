import pytest
from fastapi import FastAPI, Query
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.security.headers import SecurityHeadersMiddleware


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/ok")
    def ok():
        return {"ok": True}

    @app.get("/validated")
    def validated(q: str = Query(...)):
        return {"q": q}

    return TestClient(app, raise_server_exceptions=False)


def test_sets_baseline_headers_on_2xx(client):
    r = client.get("/ok")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Permissions-Policy"] == "geolocation=(), camera=(), microphone=(), payment=()"
    assert r.headers["Content-Security-Policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    )

def test_sets_headers_on_404(client):
    r = client.get("/does-not-exist")
    assert r.status_code == 404
    assert "Content-Security-Policy" in r.headers

def test_sets_headers_on_422(client):
    r = client.get("/validated")  # omits required query param q
    assert r.status_code == 422
    assert "X-Frame-Options" in r.headers

def test_no_hsts_outside_production(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    r = client.get("/ok")
    assert "Strict-Transport-Security" not in r.headers

def test_hsts_in_production_regardless_of_scheme(monkeypatch, client):
    # Simulates Caddy terminating TLS and proxying plain HTTP to the app.
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    r = client.get("/ok")  # TestClient always uses http://testserver
    assert r.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"

def test_csp_skipped_only_on_exact_docs_paths_in_dev(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(path)
        assert "Content-Security-Policy" not in r.headers
    r = client.get("/docs-not-real")
    assert "Content-Security-Policy" in r.headers

def test_csp_present_on_docs_paths_in_production(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    r = client.get("/docs")
    assert "Content-Security-Policy" in r.headers
