"""Schema cards (vs the n8n Code node), config parsing, and provider message conversion."""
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


class _OllamaClient:
    def __init__(self):
        self.kwargs = None

    def chat(self, **kwargs):
        self.kwargs = kwargs
        return {"message": {"content": "", "tool_calls": [{"function": {"name": "t", "arguments": {"input": "x"}}}]}}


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
    def __init__(self):
        self.ops = []

    def delete(self, **kw):
        self.ops.append(("delete", kw))

    def upsert(self, **kw):
        self.ops.append(("upsert", kw["ids"]))


class _Emb:
    def __init__(self, fail=False):
        self.fail = fail

    def embed_documents(self, texts):
        if self.fail:
            raise RuntimeError("ollama down")
        return [[0.0]] * len(texts)


def _store(fail=False):
    from docs_assistant.vectorstore import ChromaStore

    s = ChromaStore(None, "c", _Emb(fail))
    s._collection = _Coll()
    return s


def test_reupload_replaces_old_chunks_with_stable_ids():
    from docs_assistant.vectorstore import Document

    s = _store()
    docs = [Document("a", {"source": "g.pdf", "chunk": 0}), Document("b", {"source": "g.pdf", "chunk": 1})]
    assert s.add_documents(docs) == 2
    assert s.collection.ops == [("delete", {"where": {"source": {"$in": ["g.pdf"]}}}), ("upsert", ["g.pdf:0", "g.pdf:1"])]


def test_failed_embedding_keeps_old_chunks():
    import pytest

    from docs_assistant.vectorstore import Document

    s = _store(fail=True)
    with pytest.raises(RuntimeError):
        s.add_documents([Document("a", {"source": "g.pdf", "chunk": 0})])
    assert s.collection.ops == []
