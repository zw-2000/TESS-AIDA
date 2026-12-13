"""Agent loop, tool wiring and pipeline routing, with scripted models (no network)."""
import json

from docs_assistant.agent import MAX_ITERATIONS_MESSAGE, run_agent, single_input_tool
from docs_assistant.memory import WindowMemory
from docs_assistant.pipelines.chat import ask_webhook, chat_message
from docs_assistant.prompts import CHAT_AGENT_SYSTEM, QA_SYSTEM, WEBHOOK_AGENT_SYSTEM
from docs_assistant.vectorstore import Document

from fakes import FakeDb, FakeStore, ScriptedModel, call


def test_agent_runs_tool_then_answers():
    tool = single_input_tool("echo", "echo", lambda s: s.upper())
    model = ScriptedModel(call("echo", input="hi"), "done")
    res = run_agent(model, "sys", "q", [tool])
    assert res.output == "done"
    assert res.steps == [{"tool": "echo", "input": {"input": "hi"}, "output": "HI"}]
    tool_msg = model.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["content"] == "HI"


def test_unknown_tool_and_tool_error_go_back_to_model():
    def boom(_):
        raise RuntimeError("db down")

    model = ScriptedModel(call("nope", input="x"), call("boom", input="x"), "sorry")
    res = run_agent(model, "sys", "q", [single_input_tool("boom", "b", boom)])
    assert "does not exist" in res.steps[0]["output"]
    assert res.steps[1]["output"] == "Error: db down"
    assert res.output == "sorry"


def test_max_iterations():
    model = ScriptedModel(*[call("t", input="x") for _ in range(3)])
    res = run_agent(model, "sys", "q", [single_input_tool("t", "t", lambda s: "ok")], max_iterations=3)
    assert res.output == MAX_ITERATIONS_MESSAGE


def test_window_memory_keeps_last_k_exchanges_per_session():
    mem = WindowMemory(k=2)
    for i in range(3):
        mem.save("a", f"q{i}", f"a{i}")
    mem.save("b", "other", "x")
    assert [m["content"] for m in mem.history("a")] == ["q1", "a1", "q2", "a2"]
    assert mem.history(None) == []


def test_ask_webhook_uses_doc_tool_with_qa_model_and_memory():
    store = FakeStore([Document("To add a false positive, open Case > Add.", {}),
                       Document("FDS code means ...", {})])
    agent = ScriptedModel(call("Answer_questions_with_a_vector_store", input="how to add a false positive"),
                          "- Open Case\n- Press Add")
    qa = ScriptedModel("Open Case, then press Add.")
    mem = WindowMemory(5)
    out = ask_webhook("how do I add a false positive?", "s1", agent_model=agent, qa_model=qa,
                      doc_store=store, memory=mem)
    assert out == {"output": "- Open Case\n- Press Add"}
    assert agent.calls[0]["messages"][0] == {"role": "system", "content": WEBHOOK_AGENT_SYSTEM}
    assert agent.calls[0]["tools"] == ["Answer_questions_with_a_vector_store"]
    assert store.queries == [("how to add a false positive", 6)]
    qa_sys = qa.calls[0]["messages"][0]["content"]
    assert qa_sys == QA_SYSTEM.replace("{context}", "To add a false positive, open Case > Add.\n\nFDS code means ...")
    assert len(mem.history("s1")) == 2


def test_chat_routes_data_question_through_tables_then_guarded_sql():
    tables = FakeStore([Document("Table: dbo.RF_CASE\nColumns: CASE_ID int", {"table_name": "RF_CASE"})])
    db = FakeDb(rows=[{"Total": 42}])
    agent = ScriptedModel(
        call("findRelevantTables", input="how many cases"),
        call("MSSQL_runSelectQuery", sql_query="SELECT COUNT(*) AS Total FROM dbo.RF_CASE"),
        "There are 42 cases.",
    )
    out = chat_message("how many cases?", "s", agent_model=agent, qa_model=ScriptedModel(),
                       doc_store=FakeStore(), tables_store=tables, db=db, memory=WindowMemory())
    assert out["output"] == "There are 42 cases."
    assert agent.calls[0]["messages"][0]["content"] == CHAT_AGENT_SYSTEM
    assert set(agent.calls[0]["tools"]) == {"Answer_questions_with_a_vector_store", "findRelevantTables",
                                            "MSSQL_runSelectQuery"}
    tables_result = json.loads(agent.calls[1]["messages"][-1]["content"])
    assert tables_result[0]["pageContent"].startswith("Table: dbo.RF_CASE")
    assert db.queries == [("SELECT TOP 100 COUNT(*) AS Total FROM dbo.RF_CASE", 100)]
    assert json.loads(agent.calls[2]["messages"][-1]["content"]) == [{"Total": 42}]


def test_chat_sql_tool_refuses_writes():
    db = FakeDb()
    agent = ScriptedModel(call("MSSQL_runSelectQuery", sql_query="DELETE FROM dbo.RF_CASE"), "I can't do that.")
    chat_message("delete all cases", "s", agent_model=agent, qa_model=ScriptedModel(), doc_store=FakeStore(),
                 tables_store=FakeStore(), db=db, memory=WindowMemory())
    assert db.queries == []
    assert agent.calls[1]["messages"][-1]["content"].startswith("Error: query rejected")


def test_memory_drops_oldest_session_beyond_limit():
    mem = WindowMemory(5, max_sessions=2)
    for s in ("a", "b", "c"):
        mem.save(s, "q", "a")
    assert mem.history("a") == [] and mem.history("c") != []


def test_sql_tool_flags_full_page_as_possibly_cut_off():
    from docs_assistant.tools import run_guarded_sql

    db = FakeDb(rows=[{"n": i} for i in range(3)])
    out = json.loads(run_guarded_sql(db, "SELECT n FROM t", 3))
    assert out["truncated"] and len(out["rows"]) == 3
    assert json.loads(run_guarded_sql(db, "SELECT n FROM t", 4)) == db.rows


def test_sql_tool_caps_the_query_itself_not_just_the_fetch():
    from docs_assistant.tools import run_guarded_sql

    db = FakeDb(rows=[{"n": 1}])
    run_guarded_sql(db, "SELECT n FROM t ORDER BY n", 3)
    run_guarded_sql(db, "SELECT TOP 50 n FROM t", 3)
    assert db.queries == [("SELECT TOP 3 n FROM t ORDER BY n", 3), ("SELECT TOP 3 n FROM t", 3)]


def test_report_test_query_is_not_flagged_as_capped_but_chat_is():
    from docs_assistant.tools import run_guarded_sql

    db = FakeDb(rows=[{"n": i} for i in range(5)])
    assert json.loads(run_guarded_sql(db, "SELECT TOP 5 n FROM t", 5, flag_cap=False)) == db.rows
    assert json.loads(run_guarded_sql(db, "SELECT TOP 5 n FROM t", 5))["truncated"] is True


def test_sql_tool_error_drops_driver_prefix():
    from docs_assistant.tools import run_guarded_sql

    db = FakeDb(error=RuntimeError("('42S22', \"[42S22] [Microsoft][ODBC Driver 18][SQL Server]Invalid column name 'X'.\")"))
    out = run_guarded_sql(db, "SELECT X FROM t", 5)
    assert "Invalid column name" in out and "Microsoft" not in out
