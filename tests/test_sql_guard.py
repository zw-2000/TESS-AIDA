"""SQL guard: matches the n8n "Validate Report Request" node, plus the stricter checks."""
import pytest

from docs_assistant.sql_guard import (MSG_FORBIDDEN, MSG_MULTI, MSG_ONLY_SELECT, MSG_UNTERMINATED,
                                      SqlGuardError, apply_row_cap, guard_select, read_only_errors,
                                      validate_report_request)


def test_matches_js_node_on_golden_cases(golden, fixed_now):
    for case in golden["validate"]:
        got = validate_report_request(case["agent_output"], case["question"], now=fixed_now).as_dict()
        assert got == case["expected"], case["question"]


@pytest.mark.parametrize("sql", [
    "SELECT CASE_ID FROM dbo.RF_CASE WHERE CASE_STATUS = 'DELETED'",
    "SELECT [Update], [Drop Date] FROM dbo.T",
    "SELECT NOTE FROM dbo.T WHERE NOTE = 'a;b'",
    "SELECT UPDATE_DATE, CREATED_BY FROM dbo.T",
    "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
    "SELECT 1 -- trailing comment with DELETE",
    "select it from t;",
])
def test_read_only_queries_pass(sql):
    assert read_only_errors(sql) == []


@pytest.mark.parametrize("sql,expected", [
    ("UPDATE dbo.T SET a = 1", MSG_ONLY_SELECT),
    ("SELECT 1; DELETE FROM dbo.T", MSG_MULTI),
    ("SELECT * INTO dbo.Copy FROM dbo.T", MSG_FORBIDDEN),
    ("WITH x AS (SELECT 1 AS a) DELETE FROM x", MSG_FORBIDDEN),
    ("SELECT 1 /* ; */ ; EXEC xp_cmdshell 'dir'", MSG_MULTI),
    ("SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')", MSG_FORBIDDEN),
    ("SELECT 1 WAITFOR DELAY '00:00:10'", MSG_FORBIDDEN),
    ("/* hidden */ DROP TABLE dbo.T", MSG_ONLY_SELECT),
    ("SELECT 'unterminated FROM T", MSG_UNTERMINATED),
    ("SELECT 1 /* never closed", MSG_UNTERMINATED),
    ("SELECT 1 /* outer /* inner */ still comment */; DROP TABLE t", MSG_MULTI),
])
def test_writes_and_tricks_are_blocked(sql, expected):
    assert expected in read_only_errors(sql)


def test_guard_select_returns_clean_sql_or_raises():
    assert guard_select("  SELECT a FROM t -- note\n;  ") == "SELECT a FROM t"
    with pytest.raises(SqlGuardError) as exc:
        guard_select("DELETE FROM t")
    assert MSG_ONLY_SELECT in exc.value.errors
    with pytest.raises(SqlGuardError):
        guard_select("   ")


def test_comment_cannot_dodge_row_cap(fixed_now):
    req = validate_report_request('{"format":"excel","sql":"/* x */ SELECT a FROM t"}', "export a", now=fixed_now)
    assert req.valid and req.sql.startswith("SELECT TOP 5000 a")


@pytest.mark.parametrize("sql,expected", [
    ("SELECT a FROM t", "SELECT TOP 5000 a FROM t"),
    ("SELECT DISTINCT a FROM t", "SELECT DISTINCT TOP 5000 a FROM t"),
    ("SELECT TOP 10 a FROM t", "SELECT TOP 10 a FROM t"),
    ("SELECT TOP (20000) a FROM t", "SELECT TOP 5000  a FROM t"),  # double space, as in n8n
    ("WITH x AS (SELECT 1 a) SELECT a FROM x", "WITH x AS (SELECT 1 a) SELECT a FROM x"),
    ("SELECT TOP 50 PERCENT * FROM t", "SELECT TOP 50 PERCENT * FROM t"),
    ("SELECT TOP (1+1) a FROM t", "SELECT TOP (1+1) a FROM t"),
    ("SELECT TOP (@n) a FROM t", "SELECT TOP (@n) a FROM t"),
])
def test_row_cap(sql, expected):
    assert apply_row_cap(sql, 5000) == expected
