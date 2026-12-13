"""Report Generation Pipeline end to end with fakes: each branch of the n8n flow."""
import base64
import io
import json

from docs_assistant.pipelines.report import ReportDeps, run_report
from docs_assistant.pipelines.responses import SORRY
from docs_assistant.prompts import REPORT_AGENT_SYSTEM
from docs_assistant.vectorstore import Document

from fakes import FakeDb, FakeStore, ScriptedModel, call

ROWS = [{"Status": "OPEN", "Total": 3}, {"Status": "CLOSED", "Total": 5}]


def deps(agent, db, explanation=None, pdf=lambda html: b"%PDF-fake"):
    return ReportDeps(agent_model=agent, explanation_model=explanation or ScriptedModel("<h2>Summary</h2><p>ok</p>"),
                      db=db, tables_store=FakeStore([Document("Table: dbo.RF_CASE", {})]), render_pdf=pdf)


def agent_json(fmt, sql, title="Cases by status", notes="Counts per status."):
    return json.dumps({"format": fmt, "title": title, "sql": sql, "notes": notes})


def test_excel_branch(fixed_now):
    db = FakeDb(rows=ROWS)
    agent = ScriptedModel(
        call("findRelevantTables", input="RF_CASE case status"),
        call("testReportQuery", sql_query="SELECT TOP 5 CASE_STATUS AS Status FROM dbo.RF_CASE"),
        agent_json("excel", "SELECT CASE_STATUS AS Status, COUNT(*) AS Total FROM dbo.RF_CASE GROUP BY CASE_STATUS"),
    )
    body = run_report("export case counts by status", deps(agent, db), now=fixed_now)
    assert agent.calls[0]["messages"][0]["content"] == REPORT_AGENT_SYSTEM
    assert db.queries[0][1] == 5  # test query is capped at 5 rows
    assert db.queries[1] == ("SELECT TOP 5000 CASE_STATUS AS Status, COUNT(*) AS Total FROM dbo.RF_CASE "
                             "GROUP BY CASE_STATUS", 5000)
    b = body[0]
    assert b["valid"] and b["format"] == "excel" and b["fileBase"] == "Cases_by_status_202612130530"
    header, data = b["file"].split(",", 1)
    assert header == "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64"
    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(base64.b64decode(data)))["Report"]
    assert [c.value for c in ws[1]] == ["Status", "Total"]


def test_pdf_branch_builds_html_and_renders(fixed_now):
    seen = {}

    def pdf(html):
        seen["html"] = html
        return b"%PDF-1.7 fake"

    explanation = ScriptedModel("<h2>Summary</h2><p>8 cases.</p>")
    agent = ScriptedModel(agent_json("pdf", "SELECT CASE_STATUS AS Status, COUNT(*) AS Total FROM dbo.RF_CASE GROUP BY CASE_STATUS"))
    body = run_report("summarise cases by status", deps(agent, FakeDb(rows=ROWS), explanation, pdf), now=fixed_now)
    assert body[0]["valid"] and body[0]["file"].startswith("data:application/pdf;base64,")
    assert base64.b64decode(body[0]["file"].split(",", 1)[1]) == b"%PDF-1.7 fake"
    assert "<h2>Summary</h2><p>8 cases.</p>" in seen["html"]
    assert "Rows returned: 2" in explanation.calls[0]["messages"][0]["content"]


def test_invalid_branch_when_agent_writes_delete(fixed_now):
    db = FakeDb(rows=ROWS)
    agent = ScriptedModel(agent_json("pdf", "DELETE FROM dbo.RF_CASE"))
    body = run_report("remove all cases", deps(agent, db), now=fixed_now)
    assert body[0]["valid"] is False and "Query contains a forbidden keyword." in body[0]["errors"]
    assert body[0]["agentRaw"] == "Counts per status."  # notes win, as in n8n
    assert db.queries == []


def test_agent_failure_is_invalid_not_a_crash(fixed_now):
    class Broken:
        def chat(self, *a, **k):
            raise ConnectionError("ollama unreachable")

    body = run_report("cases", deps(Broken(), FakeDb()), now=fixed_now)
    assert body[0]["errors"] == ["The agent did not return a SQL query."]
    assert body[0]["agentRaw"] == SORRY


def test_query_error_branch(fixed_now):
    agent = ScriptedModel(agent_json("pdf", "SELECT NOPE FROM dbo.RF_CASE"))
    body = run_report("cases", deps(agent, FakeDb(error=RuntimeError("Invalid column name 'NOPE'."))), now=fixed_now)
    assert body[0]["errors"] == ["The report query failed: see the server log"]


def test_pdf_renderer_failure_is_reported(fixed_now):
    def pdf(html):
        raise RuntimeError("Gotenberg unreachable")

    agent = ScriptedModel(agent_json("pdf", "SELECT CASE_STATUS AS Status FROM dbo.RF_CASE"))
    body = run_report("summary of cases", deps(agent, FakeDb(rows=ROWS), pdf=pdf), now=fixed_now)
    assert body[0]["valid"] is False
    assert body[0]["errors"] == ["The report file could not be built: see the server log"]


def test_explanation_failure_still_gives_the_pdf(fixed_now):
    class Down:
        def chat(self, *a, **k):
            raise ConnectionError("ollama unreachable")

    agent = ScriptedModel(agent_json("pdf", "SELECT CASE_STATUS AS Status FROM dbo.RF_CASE"))
    seen = []
    body = run_report("summary of cases", deps(agent, FakeDb(rows=ROWS), explanation=Down(),
                                               pdf=lambda html: seen.append(html) or b"%PDF"), now=fixed_now)
    assert body[0]["valid"] is True and body[0]["file"].startswith("data:application/pdf")
    assert "No explanation was generated." in seen[0]


def test_full_page_adds_cap_note(fixed_now):
    db = FakeDb(rows=ROWS)
    d = deps(ScriptedModel(agent_json("excel", "SELECT Status, Total FROM t")), db)
    d.max_rows = 2
    body = run_report("list all", d, now=fixed_now)[0]
    assert body["valid"] and "Capped at 2 rows" in body["agentRaw"]
