"""POST /settings/assist (plan 6.1): API key, signed user context, response shape, choose."""
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from docs_assistant.config import Settings
from docs_assistant.container import Container
from docs_assistant.server import create_app
from docs_assistant.vectorstore import Document

from fakes import FakeStore, ScriptedModel
from test_settings_pipeline import LEVEL, LEVEL_TEXT, LIMIT, USER, make, route

SECRET = "s3cret"
AMBIGUOUS = [(LEVEL.id, 0.20), (LIMIT.id, 0.23)]


class FakeContainer:
    def __init__(self, deps):
        self.deps = deps

    def settings_deps(self):
        return self.deps


def client(deps, **settings):
    return TestClient(create_app(Settings(**settings), FakeContainer(deps)))


def user(secret=SECRET, **fields):
    """A user context signed like the gateway does: HMAC-SHA256 over the canonical JSON of the other fields."""
    fields = {"id": "u-42", "roles": ["ADMIN_VIEW"], "tenant": "client-a", "exp": int(time.time()) + 60, **fields}
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    return {**fields, "sig": hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()}


def test_api_key_is_required(tmp_path):
    c = client(make(tmp_path, [(LEVEL.id, 0.2)], route("navigate", LEVEL.id)), api_key="k")
    assert c.post("/settings/assist", json={"question": "alert level"}).status_code == 401
    r = c.post("/settings/assist", json={"question": "alert level"}, headers={"X-API-Key": "k"})
    assert r.status_code == 200 and r.json()["walkthrough"]["id"] == LEVEL.id


def test_bad_or_expired_user_signature_is_rejected(tmp_path):
    c = client(make(tmp_path, [(LEVEL.id, 0.2, "ADMIN_VIEW")]), settings_user_secret=SECRET)
    tampered = {**user(roles=[]), "roles": ["ADMIN_VIEW"]}
    for u in (None, "u-42", user(secret="other"), tampered, user(exp=int(time.time()) - 1), user(exp="never"),
              user(roles="ADMIN_VIEW"), {**user(), "sig": "é"}):
        r = c.post("/settings/assist", json={"question": "alert level", "user": u})
        assert r.status_code == 401, u


def test_signed_roles_drive_the_permission_filter(tmp_path):
    hits = [(LEVEL.id, 0.2, "ADMIN_VIEW")]
    c = client(make(tmp_path, hits, route("navigate", LEVEL.id)), settings_user_secret=SECRET)
    r = c.post("/settings/assist", json={"question": "alert level", "user": user()})
    assert r.json()["walkthrough"]["id"] == LEVEL.id
    r = c.post("/settings/assist", json={"question": "alert level", "user": user(roles=[])})
    assert r.json() == {"handled": False}
    # No secret: the user context is not checked, and its roles are not trusted to filter anything.
    c = client(make(tmp_path, hits, route("navigate", LEVEL.id)))
    r = c.post("/settings/assist", json={"question": "alert level", "user": {"roles": [], "sig": "x"}})
    assert r.json()["walkthrough"]["id"] == LEVEL.id


def test_response_shape(tmp_path):
    c = client(make(tmp_path, [(LEVEL.id, 0.2), (USER.id, 0.9)], route("navigate", LEVEL.id)))
    body = c.post("/settings/assist", json={"question": "alert level"}).json()
    assert list(body) == ["handled", "kind", "output", "walkthrough"] and body["output"] == LEVEL_TEXT
    assert list(body["walkthrough"]) == ["id", "goal", "guideVersion", "source", "overlayReady", "steps"]
    c = client(make(tmp_path, AMBIGUOUS))
    body = c.post("/settings/assist", json={"question": "alert setting"}).json()
    assert list(body) == ["handled", "kind", "output", "question", "options"] and body["kind"] == "clarify"
    assert body["options"][0] == {"walkthroughId": LEVEL.id, "label": "Change the alert level"}
    assert client(make(tmp_path, [])).post("/settings/assist", json={"question": "weather"}).json() == {
        "handled": False}
    assert c.post("/settings/assist", json={"sessionId": "s1"}).status_code == 400


def test_choose_accepts_only_an_id_from_the_last_offer(tmp_path):
    c = client(make(tmp_path, AMBIGUOUS), settings_user_secret=SECRET)
    body = c.post("/settings/assist", json={"question": "alert setting", "sessionId": "s1", "user": user()}).json()
    assert [o["walkthroughId"] for o in body["options"]] == [LEVEL.id, LIMIT.id]
    # The widget's button sends no user context: the options were filtered when they were offered.
    for wid, session in ((USER.id, "s1"), (LIMIT.id, "s2")):  # approved but not offered; offered elsewhere
        assert c.post("/settings/assist", json={"choose": wid, "sessionId": session}).json() == {"handled": False}
    r = c.post("/settings/assist", json={"choose": LIMIT.id, "sessionId": "s1"})
    assert r.json()["walkthrough"]["id"] == LIMIT.id
    assert c.post("/settings/assist", json={"choose": LEVEL.id, "sessionId": "s1"}).json() == {"handled": False}


def test_container_wires_explain_to_the_doc_answer_lazily():
    ct = Container(Settings(walkthrough_dir="w", settings_max_distance=0.3, qa_top_k=2))
    ct.__dict__["walkthrough_store"] = FakeStore()
    ct._models["SETTINGS_ROUTER"] = ScriptedModel()
    deps = ct.settings_deps()  # no doc store or QA model needed until a question is explained
    assert (deps.root, deps.max_distance) == ("w", 0.3)
    # Clarify state is not kept in a chat memory: a /chat sessionId could otherwise collide with its keys.
    assert deps.memory is ct.settings_deps().memory and deps.memory not in (ct.chat_memory, ct.ask_memory)
    ct.__dict__["doc_store"] = docs = FakeStore([Document("Alert level sets the limit.", {})])
    ct._models["ASK_QA"] = ScriptedModel("It sets the limit.")
    assert deps.explain("what is the alert level") == "It sets the limit."
    assert docs.queries == [("what is the alert level", 2)]
