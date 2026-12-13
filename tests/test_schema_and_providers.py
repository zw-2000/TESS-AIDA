"""Schema cards (vs the n8n Code node), config parsing, and provider message conversion."""
import json
from types import SimpleNamespace

from docs_assistant.config import Settings
from docs_assistant.ingest.schema import KNOWLEDGE, build_table_docs
from docs_assistant.llm import AnthropicChat, OllamaChat, ToolCall, ToolSpec


def test_table_cards_match_js_code_node(golden):
    docs = build_table_docs(golden["schema"]["rows"])
    got = [{"pageContent": d.page_content, "metadata": d.metadata} for d in docs]
    assert got == golden["schema"]["expected"]


def test_knowledge_keeps_customers_entry_even_though_query_excludes_it():
    assert "_CUSTOMERS" in KNOWLEDGE


def test_settings_from_env_roles_and_requirements():
    s = Settings.from_env({"REPORT_AGENT_PROVIDER": "Ollama", "REPORT_AGENT_MODEL": "m",
                           "REPORT_AGENT_TEMPERATURE": "0.1", "REPORT_AGENT_NUM_CTX": "32768",
                           "ASK_WEBHOOK_PATH": "/ask/"})
    r = s.role("REPORT_AGENT")
    assert (r.provider, r.model, r.temperature, r.num_ctx) == ("ollama", "m", 0.1, 32768)
    assert s.ask_webhook_path == "ask"
    try:
        s.role("ASK_AGENT")
    except RuntimeError as exc:
        assert "ASK_AGENT_PROVIDER" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")


def test_settings_walkthrough_roles_and_paths():
    s = Settings.from_env({"WALKTHROUGH_EXTRACT_PROVIDER": "ollama", "WALKTHROUGH_EXTRACT_MODEL": "m",
                           "WALKTHROUGH_EXTRACT_TEMPERATURE": "0", "SETTINGS_ROUTER_PROVIDER": "anthropic",
                           "SETTINGS_ROUTER_MODEL": "r", "WALKTHROUGH_COLLECTION": "isem_walkthroughs",
                           "WALKTHROUGH_EMBED_MODEL": "e", "UI_LABELS_PATH": "x/labels.yaml",
                           "WALKTHROUGH_DIR": "x", "SETTINGS_MAX_DISTANCE": "0.4",
                           "SETTINGS_AMBIGUITY_MARGIN": "0.1", "SETTINGS_USER_SECRET": "shh"})
    assert (s.role("WALKTHROUGH_EXTRACT").model, s.role("WALKTHROUGH_EXTRACT").temperature) == ("m", 0.0)
    assert s.role("SETTINGS_ROUTER").provider == "anthropic"
    assert (s.walkthrough_collection, s.walkthrough_embed_model) == ("isem_walkthroughs", "e")
    assert (s.ui_labels_path, s.walkthrough_dir) == ("x/labels.yaml", "x")
    assert (s.settings_max_distance, s.settings_ambiguity_margin, s.settings_user_secret) == (0.4, 0.1, "shh")
    d = Settings.from_env({})
    assert (d.ui_labels_path, d.walkthrough_dir) == ("walkthroughs/ui_labels.yaml", "walkthroughs")
    assert d.walkthrough_collection is None and d.settings_user_secret is None


def test_walkthrough_store_needs_its_collection_and_model():
    import pytest

    from docs_assistant.container import Container

    with pytest.raises(RuntimeError, match="WALKTHROUGH_COLLECTION"):
        Container(Settings()).walkthrough_store


SCHEMA = {"type": "object", "properties": {"goal": {"type": "string"}}, "required": ["goal"]}


class _OllamaClient:
    def __init__(self):
        self.kwargs = None

    def chat(self, **kwargs):
        self.kwargs = kwargs
        return {"message": {"content": "", "tool_calls": [{"function": {"name": "t", "arguments": {"input": "x"}}}]}}


def test_ollama_response_format_is_sent_as_format():
    client = _OllamaClient()
    m = OllamaChat("m", client=client)
    m.chat([{"role": "user", "content": "u"}], response_format=SCHEMA)
    assert client.kwargs["format"] == SCHEMA
    m.chat([{"role": "user", "content": "u"}])
    assert "format" not in client.kwargs


class _AnthropicClient:
    def __init__(self, blocks):
        self.blocks, self.kwargs = blocks, None
        self.messages = self

    def create(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(content=self.blocks)


def test_anthropic_response_format_is_a_forced_tool():
    client = _AnthropicClient([SimpleNamespace(type="text", text="Here you go:"),
                               SimpleNamespace(type="tool_use", name="reply", id="u1", input={"goal": "g"}),
                               SimpleNamespace(type="text", text="Done.")])
    res = AnthropicChat("m", client=client).chat([{"role": "user", "content": "u"}], response_format=SCHEMA)
    assert [t["input_schema"] for t in client.kwargs["tools"]] == [SCHEMA]
    assert client.kwargs["tool_choice"] == {"type": "tool", "name": client.kwargs["tools"][0]["name"]}
    assert json.loads(res.content) == {"goal": "g"} and res.tool_calls == []


def test_anthropic_without_response_format_is_unchanged():
    client = _AnthropicClient([SimpleNamespace(type="text", text="hi")])
    res = AnthropicChat("m", client=client).chat([{"role": "user", "content": "u"}])
    assert "tool_choice" not in client.kwargs and "tools" not in client.kwargs
    assert res.content == "hi"


def test_ollama_conversion_and_options():
    client = _OllamaClient()
    m = OllamaChat("ministral-3:latest", temperature=0.1, num_ctx=32768, client=client)
    tc = ToolCall("t", {"input": "a"}, id="c1")
    res = m.chat([{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
                  {"role": "assistant", "content": "", "tool_calls": [tc]},
                  {"role": "tool", "tool_call_id": "c1", "name": "t", "content": "r"}],
                 tools=[ToolSpec("t", "d", {"type": "object", "properties": {}})])
    assert client.kwargs["options"] == {"temperature": 0.1, "num_ctx": 32768}
    assert client.kwargs["messages"][3] == {"role": "tool", "content": "r", "tool_name": "t"}
    assert client.kwargs["tools"][0]["function"]["name"] == "t"
    assert res.tool_calls[0].name == "t" and res.tool_calls[0].arguments == {"input": "x"}


def test_anthropic_conversion_merges_tool_results():
    tc1, tc2 = ToolCall("a", {"x": 1}, id="u1"), ToolCall("b", {}, id="u2")
    system, msgs = AnthropicChat._to_anthropic([
        {"role": "system", "content": "S"}, {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": [tc1, tc2]},
        {"role": "tool", "tool_call_id": "u1", "name": "a", "content": "r1"},
        {"role": "tool", "tool_call_id": "u2", "name": "b", "content": "r2"},
    ])
    assert system == "S"
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert [b["tool_use_id"] for b in msgs[2]["content"]] == ["u1", "u2"]


def test_duplicate_column_names_are_renamed():
    from docs_assistant.db import _unique

    assert _unique(["Id", "Name", "Id", "Id"]) == ["Id", "Name", "Id_2", "Id_3"]


class _Coll:
    def __init__(self, existing=(), fail_upsert=False):
        self.ops = []
        self.existing = list(existing)  # ids already stored for the file being re-uploaded
        self.fail_upsert = fail_upsert

    def get(self, **kw):
        return {"ids": self.existing}

    def delete(self, **kw):
        self.ops.append(("delete", kw))

    def upsert(self, **kw):
        if self.fail_upsert:
            raise RuntimeError("chroma down")
        self.ops.append(("upsert", kw["ids"]))

    def query(self, **kw):
        return {"documents": [["a", "b"]], "metadatas": [[{"id": "x"}, {"id": "y"}]], "distances": [[0.2, 0.7]]}


class _Emb:
    def __init__(self, fail=False):
        self.fail = fail

    def embed_documents(self, texts):
        if self.fail:
            raise RuntimeError("ollama down")
        return [[0.0]] * len(texts)

    def embed_query(self, text):
        return [0.0]


def _store(fail=False, **coll):
    from docs_assistant.vectorstore import ChromaStore

    s = ChromaStore(None, "c", _Emb(fail))
    s._collection = _Coll(**coll)
    return s


def test_reupload_replaces_old_chunks_with_stable_ids():
    from docs_assistant.vectorstore import Document

    s = _store(existing=["g.pdf:0", "g.pdf:1", "g.pdf:2"])  # the old upload had three chunks
    docs = [Document("a", {"source": "g.pdf", "chunk": 0}), Document("b", {"source": "g.pdf", "chunk": 1})]
    assert s.add_documents(docs) == 2
    # New chunks first, then only the ones the new upload no longer has.
    assert s.collection.ops == [("upsert", ["g.pdf:0", "g.pdf:1"]), ("delete", {"ids": ["g.pdf:2"]})]


def test_failed_upsert_keeps_old_chunks():
    import pytest

    from docs_assistant.vectorstore import Document

    s = _store(existing=["g.pdf:0"], fail_upsert=True)
    with pytest.raises(RuntimeError):
        s.add_documents([Document("a", {"source": "g.pdf", "chunk": 0})])
    assert s.collection.ops == []  # nothing was deleted


def test_ollama_clients_get_a_timeout(monkeypatch):
    import ollama

    from docs_assistant.embeddings import OllamaEmbeddings

    seen = []
    monkeypatch.setattr(ollama, "Client", lambda **kw: seen.append(kw))
    OllamaChat("m", host="h", timeout=7)
    OllamaEmbeddings("e", host="h", timeout=8)
    assert [kw["timeout"] for kw in seen] == [7, 8]
    assert Settings.from_env({}).ollama_timeout == 300 and Settings.from_env({"OLLAMA_TIMEOUT": "9"}).ollama_timeout == 9


def test_failed_embedding_keeps_old_chunks():
    import pytest

    from docs_assistant.vectorstore import Document

    s = _store(fail=True)
    with pytest.raises(RuntimeError):
        s.add_documents([Document("a", {"source": "g.pdf", "chunk": 0})])
    assert s.collection.ops == []


def test_similarity_search_with_scores_returns_distances():
    from docs_assistant.vectorstore import Document

    assert _store().similarity_search_with_scores("q", k=2) == [
        (Document("a", {"id": "x"}), 0.2), (Document("b", {"id": "y"}), 0.7)]
