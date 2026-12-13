// Runs the workflow's own JS code nodes on test inputs and records their outputs as golden fixtures.
const fs = require('fs');
const wf = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const code = name => wf.nodes.find(n => n.name === name).parameters.jsCode;
const FIXED = Date.UTC(2026, 11, 13, 5, 30, 0);
const RealDate = Date;
global.Date = class extends RealDate { constructor(...a) { a.length ? super(...a) : super(FIXED); } static now() { return FIXED; } };
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

async function runNode(name, ctx) {
  const fn = new AsyncFunction('$input', '$', code(name));
  return await fn.call(ctx.self || {}, ctx.$input, ctx.$);
}

(async () => {
  const out = { fixed_now: new RealDate(FIXED).toISOString(), validate: [], stats: [] };
  const vcases = [
    ['cases by status pdf', '{"format":"pdf","title":"Cases by status","sql":"SELECT CASE_STATUS AS Status, COUNT(*) AS Total FROM dbo.RF_CASE GROUP BY CASE_STATUS","notes":"Counts cases per status."}'],
    ['top 10 customers excel', '{"format":"excel","title":"Top 10 customers","sql":"SELECT TOP 10 INFO_NAME AS CustomerName FROM dbo.CUST ORDER BY INFO_NAME","notes":"n"}'],
    ['export monitoring list', 'Here you go:\n```sql\nSELECT TRAN_DATE, TRAN_COUNT_TX FROM dbo.TM_ADVQUERYLIST\n```'],
    ['delete everything', '{"format":"pdf","title":"x","sql":"DELETE FROM dbo.RF_CASE","notes":""}'],
    ['two statements', '{"format":"pdf","title":"x","sql":"SELECT 1; DROP TABLE dbo.RF_CASE","notes":""}'],
    ['newline in json', '{"format":"xlsx","title":"Cases\nlist","sql":"SELECT CASE_ID\nFROM dbo.RF_CASE","notes":"multi\nline"}'],
    ['percent report', '{"format":"pdf","title":"Sample","sql":"SELECT TOP 10 PERCENT CASE_ID FROM dbo.RF_CASE","notes":""}'],
    ['distinct statuses', '{"format":"pdf","title":"Statuses","sql":"SELECT DISTINCT CASE_STATUS FROM dbo.RF_CASE","notes":""}'],
    ['big top', '{"format":"excel","title":"All","sql":"SELECT DISTINCT TOP (9000) CASE_ID FROM dbo.RF_CASE","notes":""}'],
    ['cte summary', '{"format":"pdf","title":"CTE","sql":"WITH x AS (SELECT CASE_ID FROM dbo.RF_CASE) SELECT COUNT(*) AS N FROM x;","notes":""}'],
    ['download raw data of cases', '{"title":"Raw cases","sql":"SELECT CASE_ID FROM dbo.RF_CASE","notes":""}'],
    ['why are cases rising', 'I could not find a table for that.'],
    ['', '{"format":"pdf","title":"","sql":"SELECT 1 AS One","notes":""}'],
    ['select into', '{"format":"pdf","title":"t","sql":"SELECT * INTO dbo.X FROM dbo.RF_CASE","notes":""}'],
    ['Report: Cases / Level (2026)!', '{"format":"PDF","title":"Report: Cases / Level (2026)! with a very long title that keeps going and going past eighty characters","sql":"select CASE_LEVEL from dbo.RF_CASE","notes":""}'],
  ];
  for (const [q, raw] of vcases) {
    const res = await runNode('Validate Report Request', {
      $input: { first: () => ({ json: { output: raw } }) },
      $: () => ({ first: () => ({ json: { body: { question: q } } }) }),
    });
    out.validate.push({ question: q, agent_output: raw, expected: res[0].json });
  }

  const rowsA = [
    { CASE_ID: 101, Status: 'OPEN', Amount: 1500.5, Score: '12', BranchCode: '0012', Created: '2026-01-05T08:00:00.000Z', Note: null, Level: '1' },
    { CASE_ID: 102, Status: 'CLOSED', Amount: 250, Score: '7.25', BranchCode: '0013', Created: '2026-02-10T09:30:00.000Z', Note: '', Level: '2' },
    { CASE_ID: 103, Status: 'OPEN', Amount: 1234567.891, Score: '3', BranchCode: '0012', Created: '2025-12-31T23:00:00.000Z', Note: 'check <b>this</b> & "that"', Level: '1' },
    { CASE_ID: 104, Status: 'OPEN', Amount: -20.005, Score: '1e3', BranchCode: '0014', Created: '2026-03-01', Note: 'x', Level: '01' },
  ];
  const statCases = [
    { name: 'mixed', rows: rowsA, meta: { question: 'Show open cases & amounts', sql: 'SELECT TOP 5000 CASE_ID FROM dbo.RF_CASE', title: 'Open <cases>', fileBase: 'Open_cases_202612130530' },
      explanation: '```html\n<h2>Summary</h2><p>There are <strong>4</strong> cases.</p><script>alert(1)</script><div>wrapped</div><ul><li>One</li></ul>```' },
    { name: 'empty', rows: [], meta: { question: 'Nothing', sql: 'SELECT TOP 5000 X FROM T', title: 'Empty', fileBase: 'Empty_202612130530' }, explanation: '' },
    { name: 'many', rows: Array.from({ length: 230 }, (_, i) => ({ Region: ['North', 'South', 'East'][i % 3], Total: i * 3, TxnRef: 'R' + i })),
      meta: { question: 'Totals by region', sql: 'SELECT TOP 5000 Region, Total FROM T', title: 'Totals', fileBase: 'Totals_202612130530' }, explanation: '<p>ok</p>' },
  ];
  for (const c of statCases) {
    const items = c.rows.map(r => ({ json: r }));
    const stats = (await runNode('Compute Report Stats', {
      $input: { all: () => items },
      $: () => ({ first: () => ({ json: c.meta }) }),
    }))[0].json;
    let html = null;
    await runNode('Build Report HTML', {
      self: { helpers: { prepareBinaryData: async (buf) => { html = buf.toString('utf8'); return {}; } } },
      $input: { first: () => ({ json: { text: c.explanation } }) },
      $: () => ({ first: () => ({ json: stats }) }),
    });
    const tpl = wf.nodes.find(n => n.name === 'Write Explanation').parameters.text.replace(/^=\{\{\s*/, '').replace(/\s*\}\}$/, '');
    const prompt = new Function('$json', 'return ' + tpl)(stats);
    out.stats.push({ name: c.name, meta: c.meta, rows: c.rows, explanation: c.explanation, expected_stats: JSON.parse(JSON.stringify(stats)), expected_html: html, expected_prompt: prompt });
  }
  const schemaRows = [
    { table: 'dbo._CUSTOMERS', table_name: '_CUSTOMERS', columns: 'CIF_NO varchar NOT NULL, INFO_NAT varchar', relations: '' },
    { table: 'dbo.AW_FDS', table_name: 'AW_FDS', columns: 'ENTITY_ID int NOT NULL, FDS_CODE varchar', relations: 'ENTITY_ID -> AW_ENTITY.ENTITY_ID' },
    { table: 'dbo.RF_CASE', table_name: 'RF_CASE', columns: 'CASE_ID int NOT NULL, CASE_STATUS varchar', relations: '' },
  ];
  const cards = await runNode('Code in JavaScript', { $input: { all: () => schemaRows.map(r => ({ json: r })) }, $: () => ({}) });
  out.schema = { rows: schemaRows, expected: cards.map(c => c.json) };
  fs.writeFileSync(process.argv[3], JSON.stringify(out, null, 1));
  console.log('validate', out.validate.length, 'stats', out.stats.length);
})();
