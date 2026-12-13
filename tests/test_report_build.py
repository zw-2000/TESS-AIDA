"""Report stats, HTML, explanation prompt and export: compared with the n8n JS nodes."""
import base64
import io

from docs_assistant.pipelines.responses import SORRY, encode_report_file, respond_error, respond_invalid
from docs_assistant.prompts import explanation_prompt
from docs_assistant.report.excel import XLSX_MIME, rows_to_xlsx
from docs_assistant.report.html import build_report_html, sanitize_explanation
from docs_assistant.report.jsfmt import locale_num
from docs_assistant.report.stats import compute_report_stats
from docs_assistant.sql_guard import validate_report_request


def test_stats_html_and_prompt_match_js(golden, fixed_now):
    for case in golden["stats"]:
        stats = compute_report_stats(case["meta"], case["rows"])
        assert stats == case["expected_stats"], case["name"]
        assert explanation_prompt(stats) == case["expected_prompt"], case["name"]
        html = build_report_html(stats, case["explanation"], now=fixed_now)
        assert html == case["expected_html"], case["name"]


def test_sanitizer_drops_attributes_and_unknown_tags():
    out = sanitize_explanation('<p style="background:url(http://x)" onclick="y">Hi</p><img src=x><a href="z">l</a>')
    assert out == "<p>Hi</p>l"


def test_locale_num():
    assert locale_num(1234567.891) == "1,234,567.891"
    assert locale_num(2.5) == "2.5"
    assert locale_num(1000) == "1,000"
    assert locale_num(0.12345) == "0.123"


def test_excel_export_round_trip():
    from openpyxl import load_workbook

    data = rows_to_xlsx(["Name", "Total"], [{"Name": "A", "Total": 3}, {"Name": "B\x07", "Total": None}])
    ws = load_workbook(io.BytesIO(data))["Report"]
    assert [[c.value for c in r] for r in ws.iter_rows()] == [["Name", "Total"], ["A", 3], ["B", None]]


def test_encode_report_file_data_uri(fixed_now):
    req = validate_report_request('{"format":"excel","title":"T","sql":"SELECT a FROM t","notes":"All a."}',
                                  "export a", now=fixed_now)
    body = encode_report_file(req, b"abc", XLSX_MIME)
    assert body[0]["valid"] is True and body[0]["sql"] == "" and body[0]["agentRaw"] == "All a."
    assert body[0]["file"] == f"data:{XLSX_MIME};base64," + base64.b64encode(b"abc").decode()


def test_respond_invalid_hides_internal_text(fixed_now):
    leaky = validate_report_request('Calling findRelevantTables with input {"input":"x"}', "q", now=fixed_now)
    assert respond_invalid(leaky)[0]["agentRaw"] == SORRY
    plain = validate_report_request("I could not find any table about loans.", "q", now=fixed_now)
    assert respond_invalid(plain)[0]["agentRaw"] == "I could not find any table about loans."
    noted = validate_report_request('{"sql":"","notes":"No loan data exists."}', "q", now=fixed_now)
    assert respond_invalid(noted)[0]["agentRaw"] == "No loan data exists."


def test_respond_error_shape(fixed_now):
    req = validate_report_request('{"sql":"SELECT a FROM t"}', "q", now=fixed_now)
    body = respond_error(req, "Invalid column name 'a'.")[0]
    assert body["errors"] == ["The report query failed: Invalid column name 'a'."]
    assert body["valid"] is False and body["agentRaw"] == SORRY


def test_excel_text_starting_with_equals_is_not_a_formula():
    from openpyxl import load_workbook

    data = rows_to_xlsx(["=1+1"], [{"=1+1": "=HYPERLINK(\"http://x\",\"y\")"}])
    ws = load_workbook(io.BytesIO(data))["Report"]
    assert [c.data_type for r in ws.iter_rows() for c in r] == ["s", "s"]


def test_money_column_named_paid_is_not_id_like():
    from docs_assistant.report.stats import is_id_like

    assert not is_id_like("AmountPaid") and not is_id_like("AccountBalance")
    assert is_id_like("CustomerID") and is_id_like("order_no") and is_id_like("RefCode")
