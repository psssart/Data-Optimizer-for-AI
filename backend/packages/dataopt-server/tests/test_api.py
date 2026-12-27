from __future__ import annotations

import base64
import hashlib
import json
import shutil
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dataopt.core.ai import CompressTask, ScriptedProvider, run_ai_task
from dataopt.core.results import result_dir
from dataopt.core.testing import (
    Sheet,
    Slide,
    build_epub,
    build_pdf,
    build_pptx,
    build_xlsx,
    openai_stub,
)
from dataopt.core.tokens import TOKENIZERS, TokenizerManager
from dataopt.server.api import (
    API_PREFIX,
    DEFAULT_ALLOWED_HOSTS,
    ServerConfig,
    close_app,
    create_app,
)

TOKEN = "t" * 43
TEXT = ["Some lecture text that is long enough to count as a text layer."]


@pytest.fixture
def settings_path(tmp_path: Path) -> Path:
    return tmp_path / "config" / "settings.json"


@pytest.fixture
def client(settings_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    config = ServerConfig(
        token=TOKEN,
        settings_path=settings_path,
        allowed_hosts=(*DEFAULT_ALLOWED_HOSTS, "testserver"),
        data_dir=tmp_path / "data",
        heartbeat_seconds=0.5,
    )
    app = create_app(config)
    yield TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    close_app(app, timeout=10)


@pytest.fixture
def pdf_tree(tmp_path: Path) -> Path:
    root = tmp_path / "in"
    (root / "Math").mkdir(parents=True)
    (root / "Lecture1.pdf").write_bytes(build_pdf([TEXT]))
    (root / "Math" / "Calculus.pdf").write_bytes(build_pdf([TEXT, None]))
    return root


@pytest.fixture
def llm() -> Iterator[str]:
    """A local OpenAI-compatible server that drops a few words."""
    with openai_stub(lambda text: text.replace("long enough to ", "")) as url:
        yield url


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
    assert defaults["schema_version"] == 3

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


PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_formats(client: TestClient) -> None:
    response = client.get(f"{API_PREFIX}/formats")
    assert response.status_code == 200
    by_id = {f["id"]: f for f in response.json()}
    assert by_id["pdf"] == {
        "id": "pdf",
        "name": "PDF",
        "extensions": [".pdf"],
        "media_type": "application/pdf",
        "unit": "page",
        "previewable": True,
    }
    assert by_id["pptx"]["extensions"] == [".pptx"]
    assert by_id["pptx"]["media_type"] == PPTX_TYPE
    assert (by_id["pptx"]["unit"], by_id["pptx"]["previewable"]) == ("slide", False)
    assert by_id["docx"]["extensions"] == [".docx"]
    assert by_id["docx"]["media_type"] == DOCX_TYPE
    assert (by_id["docx"]["unit"], by_id["docx"]["previewable"]) == ("document", True)
    assert by_id["html"]["extensions"] == [".html", ".htm", ".xhtml"]
    assert (by_id["html"]["unit"], by_id["html"]["previewable"]) == ("document", True)
    assert by_id["epub"]["extensions"] == [".epub"]
    assert (by_id["epub"]["unit"], by_id["epub"]["previewable"]) == ("section", True)
    assert by_id["xlsx"]["extensions"] == [".xlsx", ".xlsm"]
    assert by_id["xlsx"]["media_type"] == XLSX_TYPE
    assert (by_id["xlsx"]["unit"], by_id["xlsx"]["previewable"]) == ("sheet", True)


def test_inspect_a_presentation(client: TestClient, tmp_path: Path) -> None:
    deck = tmp_path / "Talk.pptx"
    deck.write_bytes(build_pptx([Slide(title="Overview", body=["First point"], notes="Hi")]))
    response = client.post(f"{API_PREFIX}/inspect", json={"path": str(deck), "extract_text": True})
    assert response.status_code == 200
    body = response.json()
    assert body["properties"]["format"] == "pptx"
    assert body["baseline_source"] == "pptx_text"
    assert "First point" in body["baseline_text"][0]["text"]


def test_inspect_rejects_non_files(client: TestClient, pdf_tree: Path) -> None:
    response = client.post(f"{API_PREFIX}/inspect", json={"path": str(pdf_tree)})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "not_a_file"


# --- engines and jobs ------------------------------------------------------------------


def test_engines(client: TestClient) -> None:
    listed = client.get(f"{API_PREFIX}/engines").json()
    assert "fake" not in {e["id"] for e in listed}
    with_testing = client.get(f"{API_PREFIX}/engines", params={"include_testing": True}).json()
    fake = next(e for e in with_testing if e["id"] == "fake")
    assert fake["state"] == "available" and fake["testing"]


def test_engines_quick_list_then_one_engine(client: TestClient) -> None:
    quick = client.get(f"{API_PREFIX}/engines", params={"include_testing": True, "probe": False})
    fake = next(e for e in quick.json() if e["id"] == "fake")
    assert fake["state"] == "unchecked" and fake["info"] is None
    one = client.get(f"{API_PREFIX}/engines/fake").json()
    assert one["state"] == "available" and one["info"]["id"] == "fake"
    assert client.get(f"{API_PREFIX}/engines/nope").status_code == 404


def test_engines_declare_capabilities(client: TestClient) -> None:
    listed = {e["id"]: e for e in client.get(f"{API_PREFIX}/engines").json()}
    assert {"docling", "mineru", "marker"} <= set(listed)
    assert all(listed[i]["capabilities"]["formulas"] for i in ("docling", "mineru", "marker"))


def test_engine_install_runs_in_background(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataopt.core.engines import installer as installer_module

    release = threading.Event()

    def install(self: Any, engine_id: str, **kwargs: Any) -> Any:
        self.on_line("Creating the environment")
        if not release.wait(10) or self.cancel.is_set():
            raise installer_module.InstallCancelled()
        raise installer_module.InstallError("uv failed", details="the log")

    monkeypatch.setattr(installer_module.EngineInstaller, "install", install)
    assert client.post(f"{API_PREFIX}/engines/nope/install").status_code == 404
    assert client.post(f"{API_PREFIX}/engines/nope/install/cancel").status_code == 404

    started = client.post(f"{API_PREFIX}/engines/fake/install")
    assert started.status_code == 202 and started.json()["state"] == "running"
    assert client.post(f"{API_PREFIX}/engines/fake/install").status_code == 409
    release.set()
    deadline = time.monotonic() + 10
    while (run := client.get(f"{API_PREFIX}/engines/installs").json()[0])["state"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert (run["engine_id"], run["state"], run["error"], run["details"]) == (
        "fake", "failed", "uv failed", "the log",
    )  # fmt: skip

    release.clear()
    client.post(f"{API_PREFIX}/engines/fake/install")
    cancelled = client.post(f"{API_PREFIX}/engines/fake/install/cancel")
    assert cancelled.status_code == 200
    release.set()
    while (run := client.get(f"{API_PREFIX}/engines/installs").json()[0])["state"] == "running":
        time.sleep(0.02)
    assert run["state"] == "cancelled"


def test_delete_engine(client: TestClient, settings_path: Path, tmp_path: Path) -> None:
    models = tmp_path / "data" / "engines" / "fake" / "models"
    models.mkdir(parents=True)
    (models / "weights.bin").write_bytes(b"x" * 1000)
    client.put(f"{API_PREFIX}/settings", json={"conversion": {"engine": "fake"}})

    assert client.get(f"{API_PREFIX}/engines/nope/removal").status_code == 404
    removal = client.get(f"{API_PREFIX}/engines/fake/removal").json()
    assert removal == {"engine_id": "fake", "space_freed": 1000, "blocked": None}

    removed = client.delete(f"{API_PREFIX}/engines/fake")
    assert removed.status_code == 200
    body = removed.json()
    assert body["engine_id"] == "fake" and "space_freed" not in body
    assert body["default_changed"] and body["default_engine"] != "fake"
    assert not models.parent.exists()
    assert client.get(f"{API_PREFIX}/settings").json()["conversion"]["engine"] != "fake"

    again = client.delete(f"{API_PREFIX}/engines/fake")
    assert again.status_code == 409 and again.json()["error"]["code"] == "not_installed"
    assert client.delete(f"{API_PREFIX}/engines/nope").status_code == 404


def test_delete_is_refused_while_installing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dataopt.core.engines import installer as installer_module

    release = threading.Event()

    def install(self: Any, engine_id: str, **kwargs: Any) -> Any:
        release.wait(10)
        raise installer_module.InstallCancelled()

    monkeypatch.setattr(installer_module.EngineInstaller, "install", install)
    (tmp_path / "data" / "engines" / "fake").mkdir(parents=True)
    client.post(f"{API_PREFIX}/engines/fake/install")
    try:
        assert client.get(f"{API_PREFIX}/engines/fake/removal").json()["blocked"]
        refused = client.delete(f"{API_PREFIX}/engines/fake")
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "engine_busy"
        assert (tmp_path / "data" / "engines" / "fake").is_dir()
    finally:
        release.set()


def test_engine_prepare_runs_in_background(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataopt.core.engines import installer as installer_module

    release = threading.Event()
    calls: list[str] = []

    def prepare(self: Any, engine_id: str, **kwargs: Any) -> Any:
        calls.append(engine_id)
        kwargs["on_progress"](1, 4, "downloading layout model")
        if not release.wait(10):
            raise installer_module.InstallError("timed out")
        return None

    monkeypatch.setattr(installer_module.EngineInstaller, "prepare", prepare)
    assert client.post(f"{API_PREFIX}/engines/nope/prepare").status_code == 404

    started = client.post(f"{API_PREFIX}/engines/fake/prepare")
    assert started.status_code == 202
    assert (started.json()["action"], started.json()["state"]) == ("prepare", "running")
    conflict = client.post(f"{API_PREFIX}/engines/fake/install")
    assert conflict.status_code == 409 and "being prepared" in conflict.text
    release.set()
    deadline = time.monotonic() + 10
    while (run := client.get(f"{API_PREFIX}/engines/installs").json()[0])["state"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert (run["action"], run["state"], run["models_error"]) == ("prepare", "succeeded", None)
    # No engine was chosen yet: the first usable one becomes the default.
    assert run["selected_as_default"] is True
    assert client.get(f"{API_PREFIX}/settings").json()["conversion"]["engine"] == "fake"
    assert calls == ["fake"]


def test_engine_update_runs_in_background(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataopt.core.engines import installer as installer_module

    release = threading.Event()
    calls: list[str] = []

    def update(self: Any, engine_id: str, **kwargs: Any) -> Any:
        calls.append(engine_id)
        if not release.wait(10):
            raise installer_module.InstallError("timed out")
        raise installer_module.InstallError("no wheels for this engine")

    monkeypatch.setattr(installer_module.EngineInstaller, "update", update)
    assert client.post(f"{API_PREFIX}/engines/nope/update").status_code == 404

    started = client.post(f"{API_PREFIX}/engines/fake/update")
    assert started.status_code == 202
    assert (started.json()["action"], started.json()["state"]) == ("update", "running")
    conflict = client.post(f"{API_PREFIX}/engines/fake/install")
    assert conflict.status_code == 409 and "being updated" in conflict.text
    release.set()
    deadline = time.monotonic() + 10
    while (run := client.get(f"{API_PREFIX}/engines/installs").json()[0])["state"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert (run["action"], run["state"]) == ("update", "failed")
    assert run["error"] == "no wheels for this engine"
    assert calls == ["fake"]


def _submit(client: TestClient, pdf_tree: Path, **extra: Any) -> Any:
    body: dict[str, Any] = {
        "input": str(pdf_tree),
        "output": str(pdf_tree.parent / "out"),
        "options": {"engine": "fake"},
        **extra,
    }
    return client.post(f"{API_PREFIX}/jobs", json=body)


def _wait(client: TestClient, job_id: str, timeout: float = 30) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job: dict[str, Any] = client.get(f"{API_PREFIX}/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_job_lifecycle(client: TestClient, pdf_tree: Path, settings_path: Path) -> None:
    settings = client.get(f"{API_PREFIX}/settings").json()
    settings["inspection"]["min_chars_per_page"] = 7
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 200

    response = _submit(client, pdf_tree, files=["Math/Calculus.pdf"])
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["status"] == "queued" and job["summary"]["total"] == 1
    assert job["options"]["min_chars_per_page"] == 7

    done = _wait(client, job["id"])
    assert done["status"] == "completed" and done["summary"]["converted"] == 1
    assert [f["status"] for f in done["files"]] == ["converted"]
    assert (pdf_tree.parent / "out" / "Math" / "Calculus.md").is_file()
    assert not (pdf_tree.parent / "out" / "Lecture1.md").exists()

    assert [j["id"] for j in client.get(f"{API_PREFIX}/jobs").json()] == [job["id"]]
    stats = client.get(f"{API_PREFIX}/jobs/stats").json()
    assert stats["jobs"] == 1 and stats["converted"] == 1 and stats["pages_converted"] == 2

    assert client.post(f"{API_PREFIX}/jobs/{job['id']}/cancel").json()["status"] == "completed"
    assert client.delete(f"{API_PREFIX}/jobs/{job['id']}").status_code == 204
    for response in (
        client.get(f"{API_PREFIX}/jobs/{job['id']}"),
        client.delete(f"{API_PREFIX}/jobs/{job['id']}"),
        client.post(f"{API_PREFIX}/jobs/{job['id']}/cancel"),
    ):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "job_not_found"


def test_cancel_and_delete_running_job(client: TestClient, pdf_tree: Path) -> None:
    options = {"engine": "fake", "convert": {"engine_options": {"delay_per_page": 0.5}}}
    job = _submit(client, pdf_tree, options=options).json()
    response = client.delete(f"{API_PREFIX}/jobs/{job['id']}")
    assert response.status_code == 409 and response.json()["error"]["code"] == "job_active"
    assert client.post(f"{API_PREFIX}/jobs/{job['id']}/cancel").json()["cancel_requested"]
    done = _wait(client, job["id"])
    assert done["status"] == "cancelled"
    assert done["summary"]["converted"] + done["summary"]["cancelled"] == 2


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ({"files": ["nope.pdf"]}, "unknown_files"),
        ({"files": []}, "no_files"),
        ({"options": {"engine": "nope"}}, "unknown_engine"),
        ({"options": {"engine": "fake", "fallback_engines": ["nope"]}}, "unknown_engine"),
        ({"output": "/"}, "invalid_directories"),
        ({"output": "out"}, "invalid_directories"),
        ({"input": "in"}, "invalid_directories"),
    ],
)
def test_job_request_errors(
    client: TestClient, pdf_tree: Path, extra: dict[str, Any], code: str
) -> None:
    response = _submit(client, pdf_tree, **extra)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == code
    assert client.get(f"{API_PREFIX}/jobs").json() == []


def _read_events(lines: Iterator[str], until: Any) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    fields: dict[str, str] = {}
    for line in lines:
        if line == "":
            if "data" in fields:
                event = json.loads(fields["data"])
                assert fields["event"] == event["type"] and fields["id"] == str(event["seq"])
                events.append(event)
                if until(event):
                    return events
            fields = {}
        elif not line.startswith(":"):
            name, _, value = line.partition(": ")
            fields[name] = value
    raise AssertionError("stream ended")


def test_event_stream(client: TestClient, pdf_tree: Path) -> None:
    with client.stream("GET", f"{API_PREFIX}/jobs/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = response.iter_lines()
        first = _read_events(lines, lambda _e: True)
        assert first == [{"type": "snapshot", "seq": 0, "jobs": []}]

        job = _submit(client, pdf_tree).json()
        events = _read_events(
            lines,
            lambda e: e["type"] == "job_updated" and e["job"]["status"] == "completed",
        )
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    files = [e["file"] for e in events if e["type"] == "file_updated"]
    assert {f["relative_path"] for f in files if f["status"] == "converted"} == {
        "Lecture1.pdf",
        "Math/Calculus.pdf",
    }
    assert events[-1]["job"]["id"] == job["id"]


def test_event_stream_ends_on_close(settings_path: Path, tmp_path: Path) -> None:
    config = ServerConfig(
        token=TOKEN,
        settings_path=settings_path,
        allowed_hosts=(*DEFAULT_ALLOWED_HOSTS, "testserver"),
        data_dir=tmp_path / "data",
    )
    app = create_app(config)
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    with client.stream("GET", f"{API_PREFIX}/jobs/events") as response:
        lines = response.iter_lines()
        _read_events(lines, lambda _e: True)
        close_app(app)
        assert list(lines) == []
    response = client.get(f"{API_PREFIX}/jobs")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "shutting_down"


def test_openapi_lists_stream_events(client: TestClient) -> None:
    schema = client.get(f"{API_PREFIX}/openapi.json").json()
    components = schema["components"]["schemas"]
    assert {"SnapshotEvent", "JobUpdatedEvent", "FileUpdatedEvent", "JobRemovedEvent"} <= set(
        components
    )
    assert components["JobStreamEvent"]["discriminator"]["propertyName"] == "type"


def test_optimized_result(client: TestClient, pdf_tree: Path) -> None:
    output = pdf_tree.parent / "out"
    options = {
        "engine": "fake",
        "optimization": "lossless",
        "convert": {"engine_options": {"untidy": True}},
    }
    submitted = _submit(client, pdf_tree, options=options, files=["Lecture1.pdf"]).json()
    job = _wait(client, submitted["id"])
    assert job["status"] == "completed" and job["options"]["optimization"] == "lossless"
    assert job["files"][0]["result"]["optimization"]["status"] == "verified"

    query = {"output": str(output), "file": "Lecture1.pdf"}
    detail = client.get(f"{API_PREFIX}/results/file", params=query).json()
    assert detail["optimization"]["changes"] > 0 and detail["export_state"] == "same"
    record = detail["optimization_record"]
    assert record["verification"]["status"] == "verified"
    assert record["changes"][0]["rule"] == "trailing_whitespace"
    optimized = "".join(s["markdown"] for s in detail["optimized_segments"])
    assert optimized == (output / "Lecture1.md").read_text(encoding="utf-8")
    assert "".join(s["markdown"] for s in detail["segments"]) != optimized


def test_rule_based_result(client: TestClient, pdf_tree: Path) -> None:
    long = "A paragraph that the handout prints twice, long enough to be flagged."
    pages = [["Handout", long, "1"], ["Handout", long, "2"], ["Handout", "End.", "3"]]
    source = pdf_tree.parent / "Handouts"
    source.mkdir()
    (source / "Sheet.pdf").write_bytes(build_pdf(pages))
    response = _submit(client, source, options={"engine": "fake", "optimization": "rules"})
    assert response.status_code in (200, 201, 202), response.text
    job = _wait(client, response.json()["id"])
    summary = job["files"][0]["result"]["optimization"]
    assert summary["status"] == "verified" and summary["flags"] == 1
    assert summary["rules"]["repeated_header_footer"] == 6

    query = {"output": str(pdf_tree.parent / "out"), "file": "Sheet.pdf"}
    record = client.get(f"{API_PREFIX}/results/file", params=query).json()["optimization_record"]
    assert record["mode"] == "rules" and record["verification"]["content_changes"] == 6
    assert [(f["rule"], f["page"]) for f in record["flags"]] == [("duplicate_paragraph", 2)]
    removed = [c for c in record["changes"] if c["effect"] == "remove_line"]
    assert [(c["page"], c["before"]) for c in removed][:2] == [(1, "Handout"), (1, "1")]


def test_presentation_results(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "deck"
    source.mkdir()
    (source / "Talk.pptx").write_bytes(
        build_pptx([Slide(title="Overview", body=TEXT), Slide(title="End", notes="Bye")])
    )
    assert _wait(client, _submit(client, source).json()["id"])["status"] == "completed"
    query = {"output": str(tmp_path / "out"), "file": "Talk.pptx"}
    detail = client.get(f"{API_PREFIX}/results/file", params=query).json()
    assert (detail["source_format"], detail["unit"], detail["page_count"]) == ("pptx", "slide", 2)
    served = client.get(f"{API_PREFIX}/results/source", params=query)
    assert served.status_code == 200
    assert served.headers["content-type"] == PPTX_TYPE
    assert served.content == (source / "Talk.pptx").read_bytes()
    sheets = client.get(f"{API_PREFIX}/results/source/sheets", params=query)
    assert sheets.status_code == 422 and sheets.json()["error"]["code"] == "not_a_workbook"
    page = client.get(f"{API_PREFIX}/results/source/page", params=query)
    assert page.status_code == 422 and page.json()["error"]["code"] == "not_a_web_page"
    book = client.get(f"{API_PREFIX}/results/source/sections", params=query)
    assert book.status_code == 422 and book.json()["error"]["code"] == "not_a_book"


def test_web_page_source(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "site"
    source.mkdir()
    (source / "Page.html").write_text(
        "<nav>Menu</nav><h1>Title</h1><p onclick='x()'>Text</p><script>x()</script>",
        encoding="utf-8",
    )
    assert _wait(client, _submit(client, source).json()["id"])["status"] == "completed"
    query = {"output": str(tmp_path / "out"), "file": "Page.html"}
    response = client.get(f"{API_PREFIX}/results/source/page", params=query)
    assert response.status_code == 200, response.text
    page = response.json()
    assert "<nav>Menu</nav><h1>Title</h1><p>Text</p></body>" in page["html"]
    assert page["images_left_out"] == 0
    assert page["source"] == (source / "Page.html").read_text(encoding="utf-8")

    (source / "Page.html").write_bytes(b"\0\1\2")
    broken = client.get(f"{API_PREFIX}/results/source/page", params=query)
    assert broken.status_code == 422 and broken.json()["error"]["code"] == "source_invalid"


def test_book_source_sections(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "books"
    source.mkdir()
    chapters = ["<h1>One</h1><p onclick='x()'>Text</p>", "<h1>Two</h1>"]
    (source / "Novel.epub").write_bytes(build_epub(chapters))
    assert _wait(client, _submit(client, source).json()["id"])["status"] == "completed"
    query: dict[str, str | int] = {"output": str(tmp_path / "out"), "file": "Novel.epub"}
    listed = client.get(f"{API_PREFIX}/results/source/sections", params=query)
    assert listed.status_code == 200, listed.text
    assert [(s["number"], s["title"]) for s in listed.json()] == [(1, "One"), (2, "Two")]

    url = f"{API_PREFIX}/results/source/section"
    shown = client.get(url, params={**query, "section": 1})
    assert shown.status_code == 200, shown.text
    assert "<h1>One</h1><p>Text</p></body>" in shown.json()["html"]
    beyond = client.get(url, params={**query, "section": 3})
    assert beyond.status_code == 404 and beyond.json()["error"]["code"] == "section_not_found"
    assert client.get(url, params={**query, "section": 0}).status_code == 422

    (source / "Novel.epub").write_bytes(b"not a zip")
    broken = client.get(f"{API_PREFIX}/results/source/sections", params=query)
    assert broken.status_code == 422 and broken.json()["error"]["code"] == "source_invalid"


def test_workbook_source_sheets(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "books"
    source.mkdir()
    sheets = [Sheet("Sales", rows=[["Item", "Price"], ["Tea", 2]]), Sheet("Spare", state="hidden")]
    (source / "Book.xlsx").write_bytes(build_xlsx(sheets))
    assert _wait(client, _submit(client, source).json()["id"])["status"] == "completed"
    query = {"output": str(tmp_path / "out"), "file": "Book.xlsx"}
    response = client.get(f"{API_PREFIX}/results/source/sheets", params=query)
    assert response.status_code == 200, response.text
    grids = response.json()
    assert [(g["name"], g["hidden"], g["total_rows"]) for g in grids] == [
        ("Sales", False, 2),
        ("Spare", True, 0),
    ]
    assert [r["cells"] for r in grids[0]["rows"]] == [["Item", "Price"], ["Tea", "2"]]

    (source / "Book.xlsx").write_bytes(b"not a zip")
    broken = client.get(f"{API_PREFIX}/results/source/sheets", params=query)
    assert broken.status_code == 422 and broken.json()["error"]["code"] == "source_invalid"


def test_results(client: TestClient, pdf_tree: Path) -> None:
    output = pdf_tree.parent / "out"
    assert _wait(client, _submit(client, pdf_tree).json()["id"])["status"] == "completed"
    query = {"output": str(output)}

    listed = client.get(f"{API_PREFIX}/results", params=query).json()
    assert [r["relative_path"] for r in listed] == ["Lecture1.pdf", "Math/Calculus.pdf"]
    raw_dir = Path(listed[1]["raw_dir"])
    assert not raw_dir.is_relative_to(output)
    assert sorted(p.name for p in output.rglob("*")) == ["Calculus.md", "Lecture1.md", "Math"]

    query["file"] = "Math/Calculus.pdf"
    detail = client.get(f"{API_PREFIX}/results/file", params=query).json()
    assert detail["source_state"] == "unchanged" and detail["export_state"] == "same"
    assert "".join(s["markdown"] for s in detail["segments"]) == (raw_dir / "raw.md").read_text(
        encoding="utf-8"
    )

    source = client.get(f"{API_PREFIX}/results/source", params=query)
    assert source.status_code == 200
    assert source.headers["content-type"] == "application/pdf"
    assert source.headers["cache-control"] == "no-store"
    assert source.content == (pdf_tree / "Math" / "Calculus.pdf").read_bytes()

    assert (detail["source_format"], detail["unit"]) == ("pdf", "page")

    (raw_dir / "fig.jpg").write_bytes(b"jpeg")
    asset = client.get(f"{API_PREFIX}/results/asset", params={**query, "path": "fig.jpg"})
    assert asset.headers["content-type"] == "image/jpeg" and asset.content == b"jpeg"
    query["path"] = "raw.md"
    response = client.get(f"{API_PREFIX}/results/asset", params=query)
    assert response.status_code == 400

    del query["path"]
    assert detail["quality_report"]["checks"][0]["id"] == "text_coverage"
    (raw_dir / "quality.json").unlink()
    recheck = client.post(f"{API_PREFIX}/results/quality", params=query)
    assert recheck.status_code == 200
    assert recheck.json()["checks"][0]["id"] == "text_coverage"
    assert (raw_dir / "quality.json").is_file()
    response = client.post(f"{API_PREFIX}/results/quality", params={**query, "file": "No.pdf"})
    assert response.status_code == 404


def test_results_of_another_engine(client: TestClient, pdf_tree: Path) -> None:
    """A result stored under ``variants/<engine>`` (as ``Name (engine).md``)."""
    output = pdf_tree.parent / "out"
    assert _wait(client, _submit(client, pdf_tree).json()["id"])["status"] == "completed"
    listed = client.get(f"{API_PREFIX}/results", params={"output": str(output)}).json()
    raw_dir = Path(listed[0]["raw_dir"])
    variant_dir = raw_dir.parent.parent / "variants" / "fake-alt" / "Lecture1.pdf"
    shutil.copytree(raw_dir, variant_dir)
    run = json.loads((variant_dir / "run.json").read_text(encoding="utf-8"))
    (variant_dir / "run.json").write_text(json.dumps({**run, "engine_id": "fake-alt"}))
    shutil.copy(output / "Lecture1.md", output / "Lecture1 (fake-alt).md")

    listed = client.get(f"{API_PREFIX}/results", params={"output": str(output)}).json()
    assert [(r["relative_path"], r["variant"]) for r in listed] == [
        ("Lecture1.pdf", None),
        ("Lecture1.pdf", "fake-alt"),
        ("Math/Calculus.pdf", None),
    ]
    assert listed[1]["output_relative_path"] == "Lecture1 (fake-alt).md"
    query = {"output": str(output), "file": "Lecture1.pdf", "variant": "fake-alt"}
    detail = client.get(f"{API_PREFIX}/results/file", params=query).json()
    assert detail["variant"] == "fake-alt" and detail["engine_id"] == "fake-alt"
    assert detail["export_state"] == "same"
    assert client.get(f"{API_PREFIX}/results/quality", params=query).status_code == 200
    assert client.get(f"{API_PREFIX}/results/source", params=query).status_code == 200
    bad = client.get(f"{API_PREFIX}/results/file", params={**query, "variant": "../x"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_path"
    none = client.get(f"{API_PREFIX}/results/file", params={**query, "variant": "other"})
    assert none.status_code == 404


def test_quality_report(client: TestClient, pdf_tree: Path, tmp_path: Path) -> None:
    output = pdf_tree.parent / "out"
    assert _wait(client, _submit(client, pdf_tree).json()["id"])["status"] == "completed"
    query = {"output": str(output), "file": "Math/Calculus.pdf"}

    stored = client.get(f"{API_PREFIX}/results/quality", params=query)
    assert stored.status_code == 200
    assert stored.json()["checks"][0]["id"] == "text_coverage"

    folder = client.get(f"{API_PREFIX}/results/report", params={"output": str(output)}).json()
    assert [f["relative_path"] for f in folder["files"]] == ["Lecture1.pdf", "Math/Calculus.pdf"]
    assert folder["not_checked"] == 0
    assert folder["checks"][0]["id"] == "text_coverage"

    markdown = client.get(f"{API_PREFIX}/results/report/markdown", params={"output": str(output)})
    assert markdown.status_code == 200
    assert markdown.headers["content-type"] == "text/markdown; charset=utf-8"
    assert markdown.text.startswith("# Quality report\n")

    destination = tmp_path / "report.md"
    exported = client.post(
        f"{API_PREFIX}/results/report/export",
        json={"output": str(output), "path": str(destination)},
    )
    assert exported.status_code == 200 and exported.json() == {"path": str(destination)}
    assert destination.read_text(encoding="utf-8").startswith("# Quality report\n")
    refused = client.post(
        f"{API_PREFIX}/results/report/export",
        json={"output": str(output), "path": str(output / "Lecture1.md")},
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "invalid_destination"

    listed = client.get(f"{API_PREFIX}/results", params={"output": str(output)}).json()
    raw_dir = Path(listed[1]["raw_dir"])
    (raw_dir / "quality.json").unlink()
    missing = client.get(f"{API_PREFIX}/results/quality", params=query)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_checked"
    folder = client.get(f"{API_PREFIX}/results/report", params={"output": str(output)}).json()
    assert folder["not_checked"] == 1


@pytest.mark.parametrize(
    ("route", "file", "status", "code"),
    [
        ("results/file", "../secret.pdf", 400, "invalid_path"),
        ("results/file", "Nope.pdf", 404, "result_not_found"),
        ("results/source", "Nope.pdf", 404, "result_not_found"),
        ("results/source", "C:/x.pdf", 400, "invalid_path"),
    ],
)
def test_result_errors(
    client: TestClient, tmp_path: Path, route: str, file: str, status: int, code: str
) -> None:
    response = client.get(f"{API_PREFIX}/{route}", params={"output": str(tmp_path), "file": file})
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_results_of_a_missing_output(client: TestClient, tmp_path: Path) -> None:
    response = client.get(f"{API_PREFIX}/results", params={"output": str(tmp_path / "nope")})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "output_not_found"


# --- token analytics ----------------------------------------------------------------------


def _fake_tokenizers(client: TestClient, tmp_path: Path) -> list[str]:
    """Swap in a manager whose ``o200k_base`` is a tiny byte vocabulary, fetched offline."""
    vocab = b"".join(base64.b64encode(bytes([b])) + b" %d\n" % b for b in range(256))
    spec = replace(
        TOKENIZERS["o200k_base"],
        url="https://example.invalid/o200k_base.tiktoken",
        sha256=hashlib.sha256(vocab).hexdigest(),
    )
    fetched: list[str] = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        return vocab

    app: Any = client.app
    app.state.services.tokenizers = TokenizerManager(
        tmp_path / "data", specs={"approx": TOKENIZERS["approx"], "o200k_base": spec}, fetch=fetch
    )
    return fetched


def test_tokenizers(client: TestClient, tmp_path: Path) -> None:
    fetched = _fake_tokenizers(client, tmp_path)
    listed = {t["id"]: t for t in client.get(f"{API_PREFIX}/tokenizers").json()}
    assert listed["approx"]["state"] == "available" and not listed["approx"]["downloadable"]
    assert listed["o200k_base"]["state"] == "not_downloaded"

    downloaded = client.post(f"{API_PREFIX}/tokenizers/o200k_base/download")
    assert downloaded.status_code == 200 and downloaded.json()["state"] == "available"
    assert fetched == ["https://example.invalid/o200k_base.tiktoken"]

    assert client.delete(f"{API_PREFIX}/tokenizers/o200k_base").status_code == 204
    assert client.delete(f"{API_PREFIX}/tokenizers/o200k_base").status_code == 204
    unknown = client.post(f"{API_PREFIX}/tokenizers/gpt-9/download")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "unknown_tokenizer"


def test_token_estimates(client: TestClient, pdf_tree: Path, tmp_path: Path) -> None:
    settings = client.get(f"{API_PREFIX}/settings").json()
    assert settings["tokens"] == {"tokenizer": "approx"}
    job = _submit(client, pdf_tree, options={"engine": "fake", "optimization": "lossless"})
    assert job.json()["options"]["tokenizer"] == "approx"
    done = _wait(client, job.json()["id"])
    assert all(f["result"]["tokens"]["tokenizer"] == "approx" for f in done["files"])
    stats = client.get(f"{API_PREFIX}/jobs/stats").json()
    assert [(t["tokenizer"], t["files"]) for t in stats["tokens"]] == [("approx", 2)]

    output = str(pdf_tree.parent / "out")
    folder = client.get(f"{API_PREFIX}/results/tokens", params={"output": output})
    assert folder.status_code == 200, folder.text
    report = folder.json()
    assert report["tokenizer"] == "approx" and report["method"] == "approximation"
    assert report["totals"]["files"] == 2 and report["not_counted"] == 0
    query = {"output": output, "file": "Math/Calculus.pdf"}
    single = client.get(f"{API_PREFIX}/results/file/tokens", params=query).json()
    assert single == report["files"][1]["counts"]

    # Not downloaded: the estimates refuse, the quality report falls back and says so.
    _fake_tokenizers(client, tmp_path)
    missing = client.get(
        f"{API_PREFIX}/results/tokens", params={"output": output, "tokenizer": "o200k_base"}
    )
    assert missing.status_code == 409 and missing.json()["error"]["code"] == "not_downloaded"
    settings["tokens"]["tokenizer"] = "o200k_base"
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 200
    markdown = client.get(f"{API_PREFIX}/results/report/markdown", params={"output": output})
    assert "## Token estimates" in markdown.text and "Approximate (no tokenizer)" in markdown.text

    client.post(f"{API_PREFIX}/tokenizers/o200k_base/download")
    counted = client.get(f"{API_PREFIX}/results/file/tokens", params=query).json()
    assert counted["tokenizer"] == "o200k_base" and counted["method"] == "tokenizer"
    destination = tmp_path / "report.json"
    exported = client.post(
        f"{API_PREFIX}/results/report/export",
        json={"output": output, "path": str(destination)},
    )
    assert exported.status_code == 200
    assert (
        json.loads(destination.read_text(encoding="utf-8"))["tokens"]["tokenizer"] == "o200k_base"
    )
    exported = client.post(
        f"{API_PREFIX}/results/report/export",
        json={"output": output, "path": str(destination), "tokenizer": "approx"},
    )
    assert json.loads(destination.read_text(encoding="utf-8"))["tokens"]["tokenizer"] == "approx"
    markdown = client.get(
        f"{API_PREFIX}/results/report/markdown", params={"output": output, "tokenizer": "approx"}
    )
    assert "Approximate (no tokenizer)" in markdown.text

    bad = _submit(client, pdf_tree, options={"engine": "fake", "tokenizer": "gpt-9"})
    assert bad.status_code == 422


def test_ai_tasks_providers_and_results(client: TestClient, pdf_tree: Path, tmp_path: Path) -> None:
    tasks = client.get(f"{API_PREFIX}/ai/tasks").json()
    assert [t["id"] for t in tasks] == ["compress"]
    assert "⟦0⟧" in tasks[0]["default_prompt"]
    assert client.get(f"{API_PREFIX}/ai/providers").json() == []

    settings = client.get(f"{API_PREFIX}/settings").json()
    assert settings["ai"] == {"providers": [], "default_provider": None, "prompts": {}}
    settings["ai"] = {
        "providers": [
            {"id": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "m"},
            {"id": "remote", "base_url": "https://api.example.com/v1", "model": "m"},
        ],
        "default_provider": "local",
    }
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 200
    providers = client.get(f"{API_PREFIX}/ai/providers").json()
    assert [(p["config"]["id"], p["usable"], p["default"]) for p in providers] == [
        ("local", True, True),
        ("remote", False, False),
    ]
    settings["ai"]["default_provider"] = "missing"
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 422

    _wait(client, _submit(client, pdf_tree, options={"engine": "fake"}).json()["id"])
    output = pdf_tree.parent / "out"
    query = {"output": str(output), "file": "Lecture1.pdf", "task": "compress"}
    none = client.get(f"{API_PREFIX}/results/file/ai", params=query)
    assert none.status_code == 404 and none.json()["error"]["code"] == "no_ai_result"
    unknown = client.get(f"{API_PREFIX}/results/file/ai", params={**query, "task": "nope"})
    assert unknown.json()["error"]["code"] == "unknown_task"

    exported = (output / "Lecture1.md").read_text(encoding="utf-8")
    raw_dir = result_dir(tmp_path / "data", output, "Lecture1.pdf")
    provider = ScriptedProvider(lambda m: m[-1].content.replace("long enough to ", ""))
    run_ai_task(raw_dir, CompressTask(), provider, min_chars=10)
    found = client.get(f"{API_PREFIX}/results/file/ai", params=query)
    assert found.status_code == 200, found.text
    result = found.json()
    assert result["record"]["counts"] == {"rewritten": 1} and not result["stale"]
    assert "long enough to" not in result["text"]
    assert (output / "Lecture1.md").read_text(encoding="utf-8") == exported  # not exported


def test_ai_runs_and_export(client: TestClient, pdf_tree: Path, tmp_path: Path, llm: str) -> None:
    _wait(client, _submit(client, pdf_tree, options={"engine": "fake"}).json()["id"])
    output = pdf_tree.parent / "out"
    exported = (output / "Lecture1.md").read_text(encoding="utf-8")
    start = {"output": str(output), "file": "Lecture1.pdf", "task": "compress", "min_chars": 10}

    none = client.post(f"{API_PREFIX}/ai/runs", json=start)
    assert none.status_code == 404 and none.json()["error"]["code"] == "no_provider"
    unknown = client.post(f"{API_PREFIX}/ai/runs", json={**start, "provider": "x"})
    assert unknown.json()["error"]["code"] == "unknown_provider"

    settings = client.get(f"{API_PREFIX}/settings").json()
    settings["ai"] = {
        "providers": [
            {"id": "local", "base_url": llm, "model": "m"},
            {"id": "remote", "base_url": "https://api.example.com/v1", "model": "m"},
        ],
        "default_provider": "local",
    }
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 200
    refused = client.post(f"{API_PREFIX}/ai/runs", json={**start, "provider": "remote"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "remote_not_allowed"
    missing = client.post(f"{API_PREFIX}/ai/runs", json={**start, "file": "Nope.pdf"})
    assert missing.status_code == 404

    started = client.post(f"{API_PREFIX}/ai/runs", json=start)
    assert started.status_code == 200, started.text
    run_id = started.json()["id"]
    deadline = time.monotonic() + 10
    while (run := client.get(f"{API_PREFIX}/ai/runs/{run_id}").json())["state"] in (
        "queued",
        "running",
    ):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert run["state"] == "completed", run
    assert run["counts"] == {"rewritten": 1} and run["done"] == run["total"] == 1
    listed = client.get(
        f"{API_PREFIX}/ai/runs", params={"output": str(output), "file": "Lecture1.pdf"}
    ).json()
    assert [r["id"] for r in listed] == [run_id]
    assert client.post(f"{API_PREFIX}/ai/runs/{run_id}/cancel").json()["state"] == "completed"
    assert client.get(f"{API_PREFIX}/ai/runs/nope").status_code == 404

    query = {"output": str(output), "file": "Lecture1.pdf", "task": "compress"}
    result = client.get(f"{API_PREFIX}/results/file/ai", params=query).json()
    assert result["record"]["usage"] == {"prompt_tokens": 40, "completion_tokens": 10}
    assert (output / "Lecture1.md").read_text(encoding="utf-8") == exported  # not exported

    export = f"{API_PREFIX}/results/file/ai/export"
    over = client.post(export, json={**query, "path": str(output / "Lecture1.md")})
    assert over.status_code == 400 and over.json()["error"]["code"] == "invalid_destination"
    inside = tmp_path / "data" / "x.md"
    assert client.post(export, json={**query, "path": str(inside)}).status_code == 400
    wrong = client.post(export, json={**query, "path": str(tmp_path / "x.txt")})
    assert wrong.status_code == 400
    target = tmp_path / "Lecture1.compress.md"
    saved = client.post(export, json={**query, "path": str(target)})
    assert saved.status_code == 200, saved.text
    assert target.read_text(encoding="utf-8") == result["text"]
    assert (output / "Lecture1.md").read_text(encoding="utf-8") == exported

    assert not result["stale"] and not result["record"]["custom_prompt"]
    settings["ai"]["prompts"] = {"compress": "   "}
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 422
    settings["ai"]["prompts"] = {"compress": "Shorten the paragraph."}
    assert client.put(f"{API_PREFIX}/settings", json=settings).status_code == 200
    assert client.get(f"{API_PREFIX}/results/file/ai", params=query).json()["stale"]
