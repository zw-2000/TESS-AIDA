"""HTTP entry points, with a fake container."""
import io
import json

from fastapi.testclient import TestClient

from docs_assistant.config import Settings
from docs_assistant.memory import WindowMemory
from docs_assistant.pipelines.report import ReportDeps
from docs_assistant.server import create_app
from docs_assistant.splitter import RecursiveCharacterTextSplitter

from fakes import FakeDb, FakeStore, ScriptedModel, call


class FakeContainer:
    def __init__(self, models):
        self.models = models
        self.doc_store = FakeStore()
        self.schema_store = FakeStore()
        self.db = FakeDb(rows=[{"A": 1}])
        self.ask_memory = WindowMemory()
        self.chat_memory = WindowMemory()
        self.doc_splitter = RecursiveCharacterTextSplitter(1000, 200)

    def model(self, role):
        return self.models[role]

    def report_deps(self):
        return ReportDeps(self.models["REPORT_AGENT"], self.models["EXPLANATION"], self.db, self.schema_store,
                          lambda html: b"%PDF")


def make_client(models, **settings):
    s = Settings(**settings)
    return TestClient(create_app(s, FakeContainer(models)))


def test_ask_webhook_route():
    client = make_client({"ASK_AGENT": ScriptedModel("Hello"), "ASK_QA": ScriptedModel()})
    r = client.post("/webhook/ask", json={"question": "hi", "id": "s1"})
    assert r.status_code == 200 and r.json() == {"output": "Hello"}
    assert client.post("/webhook/ask", json={"id": "s1"}).status_code == 400


def test_chat_route():
    client = make_client({"CHAT_AGENT": ScriptedModel("Hi there"), "CHAT_QA": ScriptedModel()})
    r = client.post("/chat", json={"action": "sendMessage", "sessionId": "x", "chatInput": "hello"})
    assert r.json() == {"output": "Hi there"}


def test_report_route_returns_json_array():
    agent = ScriptedModel(json.dumps({"format": "excel", "title": "A", "sql": "SELECT A FROM T", "notes": ""}))
    client = make_client({"REPORT_AGENT": agent, "EXPLANATION": ScriptedModel()}, report_webhook_path="isem-report")
    r = client.post("/webhook/isem-report", json={"question": "export A"})
    assert r.status_code == 200 and isinstance(r.json(), list) and r.json()[0]["valid"] is True


def test_form_upload_rejects_non_pdf_and_serves_form():
    client = make_client({})
    assert "Upload User Guide" in client.get("/form/user-guide").text
    r = client.post("/form/user-guide", files=[("files", ("notes.txt", io.BytesIO(b"hello"), "text/plain"))])
    assert r.status_code == 200 and "only PDF" in r.json()["files"][0]["error"]


def test_form_upload_ingests_pdf():
    from pypdf import PdfWriter

    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    w.write(buf)
    client = make_client({})
    r = client.post("/form/user-guide", files=[("files", ("guide.pdf", io.BytesIO(buf.getvalue()), "application/pdf"))])
    assert r.json()["files"][0] == {"filename": "guide.pdf", "mimetype": "application/pdf", "size": len(buf.getvalue()),
                                    "chunks": 0}


def test_api_key_when_configured():
    client = make_client({"ASK_AGENT": ScriptedModel("ok"), "ASK_QA": ScriptedModel()}, api_key="k")
    assert client.post("/webhook/ask", json={"question": "hi"}).status_code == 401
    r = client.post("/webhook/ask", json={"question": "hi"}, headers={"X-API-Key": "k"})
    assert r.status_code == 200


def test_non_ascii_api_key_is_401_not_500():
    client = make_client({"ASK_AGENT": ScriptedModel("ok"), "ASK_QA": ScriptedModel()}, api_key="k")
    r = client.post("/webhook/ask", json={"question": "hi"}, headers={"X-API-Key": "é".encode("latin-1")})
    assert r.status_code == 401


def test_upload_over_limit_is_413(monkeypatch):
    monkeypatch.setattr("docs_assistant.server.MAX_UPLOAD_BYTES", 10)
    r = make_client({}).post("/form/user-guide", files=[("files", ("a.pdf", io.BytesIO(b"x" * 11), "application/pdf"))])
    assert r.status_code == 413


def test_report_returns_429_when_all_slots_busy(monkeypatch):
    monkeypatch.setattr("docs_assistant.server.MAX_CONCURRENT_REPORTS", 0)
    r = make_client({}).post("/webhook/isem-report", json={"question": "x"})
    assert r.status_code == 429


def test_oversized_json_body_is_413(monkeypatch):
    monkeypatch.setattr("docs_assistant.server.MAX_JSON_BYTES", 100)
    client = make_client({"ASK_AGENT": ScriptedModel("ok"), "ASK_QA": ScriptedModel()})
    assert client.post("/webhook/ask", json={"question": "x" * 200}).status_code == 413
    assert client.post("/webhook/ask", json={"question": "hi"}).status_code == 200


def test_oversized_upload_request_is_413(monkeypatch):
    monkeypatch.setattr("docs_assistant.server.MAX_UPLOAD_REQUEST_BYTES", 100)
    r = make_client({}).post("/form/user-guide", files=[("files", ("a.pdf", io.BytesIO(b"x" * 200), "application/pdf"))])
    assert r.status_code == 413


def test_missing_user_secret_is_warned_about(caplog):
    with caplog.at_level("WARNING"):
        make_client({}, settings_user_secret="s")
        assert "SETTINGS_USER_SECRET" not in caplog.text
        make_client({})
    assert "SETTINGS_USER_SECRET" in caplog.text
