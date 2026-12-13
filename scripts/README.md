# scripts

`js_golden.js` runs the workflow's own JavaScript code nodes ("Validate Report Request",
"Compute Report Stats", "Build Report HTML", "Code in JavaScript") and the "Write Explanation"
template on fixed inputs, and writes their outputs to `tests/fixtures/js_golden.json`. The
Python tests compare the port against those outputs.

    node scripts/js_golden.js path/to/workflow.n8n.json tests/fixtures/js_golden.json

`tests/fixtures/splitter_js.json` holds outputs of LangChain JS's
`RecursiveCharacterTextSplitter` (`@langchain/textsplitters`, what n8n runs) on random texts.
