from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dataopt.core.testing import build_pdf
from dataopt.server.api import API_PREFIX, DEFAULT_ALLOWED_HOSTS, ServerConfig, create_app

TOKEN = "t" * 43
TEXT = ["Some lecture text that is long enough to count as a text layer."]


@pytest.fixture
def settings_path(tmp_path: Path) -> Path:
    return tmp_path / "config" / "settings.json"


@pytest.fixture
def client(settings_path: Path) -> TestClient:
    config = ServerConfig(
        token=TOKEN,
        settings_path=settings_path,
        allowed_hosts=(*DEFAULT_ALLOWED_HOSTS, "testserver"),
    )
    return TestClient(create_app(config), headers={"Authorization": f"Bearer {TOKEN}"})


@pytest.fixture
def pdf_tree(tmp_path: Path) -> Path:
    root = tmp_path / "in"
    (root / "Math").mkdir(parents=True)
    (root / "Lecture1.pdf").write_bytes(build_pdf([TEXT]))
    (root / "Math" / "Calculus.pdf").write_bytes(build_pdf([TEXT, None]))
    return root


def test_health_is_public(client: TestClient) -> None:
    response = client.get(f"{API_PREFIX}/health", headers={"Authorization": ""})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["api_version"] == "v1"


@pytest.mark.parametrize("header", [None, "Bearer wrong", f"Basic {TOKEN}", "Bearer "])
def test_private_routes_require_token(client: TestClient, header: str | None) -> None:
    headers = {"Authorization": header} if header is not None else {}
    client.headers.pop("Authorization")
    response = client.get(f"{API_PREFIX}/settings", headers=headers)
    assert response.status_code == 401
    assert response.json() == {
        "error": {"code": "unauthorized", "message": "Missing or invalid API token."}
    }


def test_foreign_host_header_is_rejected(client: TestClient) -> None:
    response = client.get(f"{API_PREFIX}/health", headers={"Host": "evil.example.com"})
    assert response.status_code == 400


def test_cors_allows_only_app_origins(client: TestClient) -> None:
    def preflight(origin: str) -> str | None:
        response = client.options(
            f"{API_PREFIX}/scan",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        allowed = response.headers.get("access-control-allow-origin")
        return None if allowed is None else str(allowed)

    assert preflight("tauri://localhost") == "tauri://localhost"
    assert preflight("https://evil.example.com") is None


def test_short_token_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 32"):
        ServerConfig(token="short")


def test_settings_round_trip(client: TestClient, settings_path: Path) -> None:
    defaults = client.get(f"{API_PREFIX}/settings").json()
    assert defaults["schema_version"] == 1

    defaults["inspection"]["min_chars_per_page"] = 5
    response = client.put(f"{API_PREFIX}/settings", json=defaults)
    assert response.status_code == 200
    assert settings_path.exists()
    assert client.get(f"{API_PREFIX}/settings").json()["inspection"]["min_chars_per_page"] == 5


def test_invalid_settings_are_rejected(client: TestClient, settings_path: Path) -> None:
    response = client.put(f"{API_PREFIX}/settings", json={"schema_version": 1, "typo": True})
    assert response.status_code == 422
    assert not settings_path.exists()


def test_broken_settings_file_is_reported(client: TestClient, settings_path: Path) -> None:
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{oops")
    response = client.get(f"{API_PREFIX}/settings")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "settings_invalid"


def test_scan(client: TestClient, pdf_tree: Path, tmp_path: Path) -> None:
    response = client.post(
        f"{API_PREFIX}/scan", json={"input": str(pdf_tree), "output": str(tmp_path / "out")}
    )
    assert response.status_code == 200
    entries = response.json()["entries"]
    assert [e["output_relative_path"] for e in entries] == ["Lecture1.md", "Math/Calculus.md"]
    assert not (tmp_path / "out").exists()


def test_scan_rejects_unsafe_directories(client: TestClient, pdf_tree: Path) -> None:
    response = client.post(
        f"{API_PREFIX}/scan", json={"input": str(pdf_tree), "output": str(pdf_tree)}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_directories"


def test_inspect(client: TestClient, pdf_tree: Path) -> None:
    response = client.post(
        f"{API_PREFIX}/inspect",
        json={"path": str(pdf_tree / "Math" / "Calculus.pdf"), "extract_text": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["properties"]["text_layer"] == "partial"
    assert "lecture text" in body["baseline_text"][0]["text"]


def test_inspect_rejects_non_files(client: TestClient, pdf_tree: Path) -> None:
    response = client.post(f"{API_PREFIX}/inspect", json={"path": str(pdf_tree)})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "not_a_file"
