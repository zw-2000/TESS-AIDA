# TESS-AIDA settings walkthroughs: implementation plan

Plan only, 13 Dec 2026. No code has been written and the repository is unchanged. It builds on `settings-assistant-design.md` (revision 3) in the same folder and on the code at github.com/zw-2000/TESS-AIDA (commit `ae8664c`).

## 0. Scope and ground rules

**In scope**

- Phase 0: discovery and the first label file.
- Phase 1: walkthroughs built from the user guide, shown as numbered text in the chat. No iSEM.AI frontend change.
- Phase 2: the on-screen overlay in the iSEM.AI frontend, plus drift checks.
- Phase 3 (optional): deep links that open the exact tab and field.

**Out of scope for this plan:** prefill-without-save and propose-and-confirm. Both stay optional later ideas in the design. The assistant never writes a setting, and nothing touches settings through SQL.

**Repository rules that apply** (from `CLAUDE.md`):

- Every change starts with a failing test, then the fix.
- New features add tests under `tests/`.
- Existing prompts, the splitter and the report modules mirror n8n and must not be changed casually.
- Commit messages carry no "Generated with AI" or "Co-Authored-By" lines.

**Design rules this plan keeps**

1. Existing routes, prompts and response shapes stay as they are. All new behaviour sits behind new modules and a new route.
2. The model never produces a URL, a selector, a marker or a step on its own. It only chooses from lists that code gives it.
3. No walkthrough reaches users until a person has approved it.
4. The overlay only highlights. It never clicks, types, saves or opens anything by itself.

## 1. What the current code means for this plan

These are facts from reading the repo. Each one leads to a specific task below.

| Finding | Where | Consequence |
|---|---|---|
| PDF pages are joined into one string before splitting, so chunks carry no page number | `ingest/documents.py` (`extract_pdf_text`, `ingest_pdf`) | Walkthrough extraction reads the PDF page by page itself instead of working from chunks. The doc upload flow stays unchanged, keeping parity with n8n. |
| `similarity_search` returns documents but not their distances | `vectorstore.py` | Add a `similarity_search_with_scores` method. The clarifying-question rules need the scores. |
| `ChatModel.chat(messages, tools)` has no way to ask for structured output | `llm.py` | Add an optional `response_format` argument. Ollama passes it as `format`; Anthropic uses a single forced tool. The test fake `ScriptedModel` must accept it too. |
| Model roles are a fixed tuple | `config.py` (`ROLE_NAMES`) | Add two roles: `WALKTHROUGH_EXTRACT` (used at build time) and `SETTINGS_ROUTER` (used per question). |
| Each collection is tied to one embedding model | `container.py`, `config.py` | Add `WALKTHROUGH_COLLECTION` and `WALKTHROUGH_EMBED_MODEL` settings and a `walkthrough_store` in the container. |
| Responses are `{"output": ...}` and the iSEM.AI backend depends on their exact shape | `pipelines/responses.py`, `server.py` | Use a new route, `/settings/assist`. Its `output` holds the plain text, and the structured data sits in extra fields. |
| The WebSocket side isn't in this repo | iSEM.AI .NET | The message types in section 6.2 are a contract for the iSEM.AI team to implement in the gateway. |

## 2. Module changes in TESS-AIDA

### New files

| File | Purpose |
|---|---|
| `src/docs_assistant/walkthroughs/__init__.py` | Package marker. |
| `src/docs_assistant/walkthroughs/models.py` | Dataclasses for `Walkthrough`, `Step`, `UiLabel` and `Source`, with load and validate functions for the files in section 3. Pure code, no I/O beyond reading files. |
| `src/docs_assistant/walkthroughs/labels.py` | Loads `ui_labels.yaml`, builds a lookup from label text to marker (case- and whitespace-insensitive), and checks for duplicate labels or markers. |
| `src/docs_assistant/walkthroughs/extract.py` | Reads a guide PDF page by page, finds navigation passages, calls the extraction model with a JSON schema, and maps labels to markers. Writes draft files. |
| `src/docs_assistant/walkthroughs/review.py` | Lists drafts, shows the differences from the approved set, and marks drafts approved or rejected with the reviewer's name and date. |
| `src/docs_assistant/walkthroughs/publish.py` | Embeds approved walkthroughs into `isem_walkthroughs`, replacing the previous version per guide. |
| `src/docs_assistant/pipelines/settings.py` | The per-question pipeline: retrieve, apply score rules, one constrained routing call, then build the reply from the stored walkthrough. |
| `src/docs_assistant/pipelines/settings_responses.py` | Builds the response bodies: text, walkthrough, clarify and fallback. |
| `src/docs_assistant/prompts_settings.py` | The new prompts, kept apart from the verbatim n8n prompts in `prompts.py`. |
| `walkthroughs/ui_labels.yaml` | The label-to-marker map (section 3.2). The source of truth later moves to the frontend repo (section 8). |
| `walkthroughs/drafts/` and `walkthroughs/approved/` | Review folders (section 4.3). |
| `tests/test_walkthrough_models.py`, `tests/test_walkthrough_extract.py`, `tests/test_walkthrough_review_publish.py`, `tests/test_settings_pipeline.py`, `tests/test_settings_route.py` | New tests (section 9). |
| `tests/fixtures/guide_nav_sample.pdf`, `tests/fixtures/ui_labels_sample.yaml` | A small made-up guide and label file, with no real iSEM.AI content. |

### Changed files

| File | Change |
|---|---|
| `llm.py` | Optional `response_format: dict \| None` on `chat` for both providers. Behaviour is unchanged when it is left out. |
| `vectorstore.py` | New `similarity_search_with_scores(query, k)` returning `(Document, distance)` pairs. `similarity_search` is untouched. |
| `config.py` | New roles, collection and embedding settings, `UI_LABELS_PATH`, `WALKTHROUGH_DIR`, and thresholds `SETTINGS_MAX_DISTANCE` and `SETTINGS_AMBIGUITY_MARGIN` (tuned during phase 1, section 10). |
| `container.py` | `walkthrough_store` and `ui_labels` properties. |
| `server.py` | New `POST /settings/assist` route, behind the same API-key check. |
| `cli.py` | New commands: `build-walkthroughs GUIDE.pdf --version V`, `review-walkthroughs [--approve ID --by NAME] [--reject ID]`, `publish-walkthroughs`, `settings "question"`, `eval-settings FILE`. |
| `config/.env.example`, `README.md`, `docs/workflow-map.md` | Document the new settings and commands, and note that this flow is new rather than part of the n8n port. |
| `tests/fakes.py` | `ScriptedModel.chat` accepts `response_format` and records it. `FakeStore` gains `similarity_search_with_scores`. |

### Not changed

`prompts.py`, `agent.py`, `tools.py`, `sql_guard.py`, `db.py`, `splitter.py`, `ingest/documents.py`, `ingest/schema.py`, `pipelines/chat.py`, `pipelines/report.py`, `pipelines/responses.py` and everything under `report/`.

## 3. Data model

### 3.1 Walkthrough (draft and approved files)

One YAML file per guide version, holding many walkthroughs. YAML is easy to review in a diff.

```yaml
guide:
  file: iSEM.AI_User_Guide.pdf
  version: "3.2"                 # given on the command line, not guessed
  sha256: "…"                    # of the PDF, to detect re-uploads
built_at: 2026-12-20T03:00:00Z
builder: {model: ministral-3, prompt_version: wt-extract-1}
walkthroughs:
  - id: fraud-scoring.auto-decline-threshold     # stable, from the goal; unchanged across rebuilds if the goal is the same
    goal: Change the auto-decline score threshold
    synonyms: [auto decline cutoff, block score]  # filled in by the reviewer
    source: {page: 47, section: "5.3 Fraud scoring", excerpt_sha256: "…"}
    permission: FRAUD_CONFIG_VIEW                 # optional; from the label file's first step, editable by the reviewer
    status: draft | approved | rejected
    reviewed_by: null
    reviewed_at: null
    notes: ""
    steps:
      - n: 1
        text: Open System Configuration from the main menu.
        ui_label: System Configuration
        marker: nav.system_configuration          # filled in by code from ui_labels.yaml, never by the model
        kind: menu
        route: /settings
      - n: 2
        text: Select Fraud Scoring.
        ui_label: Fraud Scoring
        marker: settings.fraud_scoring
        kind: menu
        route: /settings/fraud/scoring
      - n: 3
        text: Open the Thresholds tab.
        ui_label: Thresholds tab
        marker: settings.fraud_scoring.tab.thresholds
        kind: tab
      - n: 4
        text: Edit Auto-decline score, then click Save.
        ui_label: Auto-decline score
        marker: settings.fraud_scoring.auto_decline_threshold
        kind: field
        user_action: edit-then-save     # describes what the user does; the overlay never does it
```

Validation rules, enforced in `models.py` and tested:

- `id` is unique within the file and matches `^[a-z0-9.-]+$`.
- Steps are numbered 1 to n with no gaps. A walkthrough has at least 2 and at most 12 steps.
- `marker`, `kind` and `route` are either empty or exactly as in `ui_labels.yaml`.
- `text` is under 200 characters and contains no URL.
- A step with `ui_label: unmapped` has an empty marker. A walkthrough with any unmapped step can be approved, but it is served as text only, with no overlay, until the mapping is fixed.
- `status: approved` requires `reviewed_by` and `reviewed_at`.

### 3.2 Label file (`ui_labels.yaml`)

```yaml
version: 1
labels:
  - marker: nav.system_configuration
    kind: menu                     # menu | page | tab | section | button | field | list | dialog
    labels: ["System Configuration", "System Config", "Configuration"]
    route: /settings               # only for menu and page entries
    screen: settings-home          # groups markers by screen, for rollout and checks
  - marker: settings.fraud_scoring.tab.thresholds
    kind: tab
    labels: ["Thresholds tab", "Thresholds"]
    screen: fraud-scoring
```

Rules:

- `marker` is unique and matches `^[a-z0-9_.]+$`.
- No label text (after lowercasing and trimming spaces) may point to two markers on the same screen.
- A label may repeat across screens, for example "Save". The extractor then picks the one on the screen reached by the previous step. If the screen still can't be told apart, the step is marked `unmapped` and flagged for the reviewer.

### 3.3 What is embedded in `isem_walkthroughs`

One document per approved walkthrough. The text is `goal`, `synonyms` and the step texts joined together. The metadata holds `id`, `guide_version`, `permission` and `has_unmapped`, plus `source` set to the guide file name, so that republishing replaces the previous version (the same pattern `ChromaStore.add_documents` already uses).

## 4. Building walkthroughs from the guide

### 4.1 Finding navigation passages (`extract.py`)

1. Read the PDF with `pypdf` page by page and keep `(page_number, text)`.
2. Split each page into paragraphs and numbered-list blocks. Keep a block if it matches the navigation cues: "go to", "navigate to", "click", "select", "open the … tab", "Path:", "Menu >", arrow characters (">", "→"), or numbered steps. Matching is done by code with patterns, not by the model.
3. Join a kept block with the next block when the list continues on it, including across a page break. This covers steps split over two pages.
4. Group consecutive kept blocks under the nearest heading. The heading text becomes the first draft of `goal` and `source.section`.

### 4.2 Turning a passage into steps (one constrained call per passage)

- Role: `WALKTHROUGH_EXTRACT`, temperature 0.
- Input: the passage text and the list of allowed labels for the screens involved. The list is narrowed by the labels found in the passage, so the enum stays short for an 8B model.
- `response_format` schema: `goal` (string), and `steps` as an array of `{text, ui_label}`, where `ui_label` is an enum of the allowed labels plus `"unmapped"`. Both `minItems` and `maxItems` are set.
- Code then: fills `marker`, `kind` and `route` from the label file; works out which screen applies for repeated labels (section 3.2); drops empty steps; and creates the `id` from the goal.
- If the model returns invalid JSON or the schema check fails, the passage is written to the draft with `status: draft`, `notes: extraction failed`, and its raw text, so the reviewer sees it instead of losing it.

### 4.3 Review and approval

The review uses files and the command line first, so it needs no new UI:

1. `build-walkthroughs guide.pdf --version 3.2` writes `walkthroughs/drafts/<guide>-3.2.yaml`.
2. `review-walkthroughs` prints a summary: new walkthroughs, changed ones (compared with `approved/`), unchanged ones, unmapped steps, and failed extractions.
3. The reviewer edits the YAML where needed (wording, synonyms, permission, removing a bad step), then runs `review-walkthroughs --approve <id> --by "<name>"`, or approves all unchanged walkthroughs at once with `--approve-unchanged`.
4. Approved walkthroughs move to `walkthroughs/approved/<guide>.yaml`. Rejected ones stay in drafts with a note.
5. `publish-walkthroughs` embeds only approved entries. It refuses to run if any approved entry fails validation.

Upload hook: the existing upload form (`/form/user-guide`) is left as it is. After uploading a new guide, the person runs `build-walkthroughs`. An automatic trigger can come later, once the review step has proven itself.

Later option: a small review page served by TESS-AIDA, behind the API key, showing the guide excerpt beside the extracted steps with Approve and Reject buttons. It isn't needed for phase 1.

## 5. Answering a question (`pipelines/settings.py`)

### 5.1 Flow

```
question, session_id, user_ctx
  │
  ├─ 1. retrieve: walkthrough_store.similarity_search_with_scores(question, k=5)
  ├─ 2. permission filter: drop walkthroughs whose `permission` is not in user_ctx.roles
  ├─ 3. score rules (code):
  │       none left, or best score below SETTINGS_MAX_DISTANCE   → not_settings
  │       top two within SETTINGS_AMBIGUITY_MARGIN, and they differ by screen or goal → clarify (top 2–3)
  ├─ 4. one routing call (SETTINGS_ROUTER, response_format):
  │       intent ∈ {navigate, explain, clarify, not_settings}
  │       walkthrough_id ∈ {ids from step 2} ∪ {"none"}
  │       clarify_ids: array, max 3, items ∈ ids from step 2
  │       needs_record: boolean   # e.g. "which rule?"
  └─ 5. build the reply from the stored walkthrough (never from model text)
```

- `navigate`: the walkthrough as numbered text, plus the structured walkthrough.
- `explain`: the stored steps, plus the existing doc Q&A answer for "what does this setting do", called through `answer_from_store`. No new prompt is needed for that part.
- `clarify`: one short question with 2 to 3 options. The question text comes from a fixed template ("Which one do you mean?"), not from the model.
- `not_settings`: returns `{"handled": false}` so the caller falls back to the existing chat route (section 5.3).

### 5.2 Clarifying questions

- Ask at most once per session per topic. The last clarify is stored in the existing `WindowMemory` under a separate key prefix, so the next message can be read as an answer.
- If the next message names one of the options (by number, button id or label), serve that walkthrough without another model call.
- If it's still unclear after one round, list up to 5 matches with their breadcrumbs (taken from the step labels) and let the user pick.
- Record-scoped steps (`needs_record` set, or a `kind: list` step) keep the "Pick the rule you want to change" step. The assistant doesn't guess the record.
- Broad goals ("make screening stricter") come back from the router as `explain`, with several `clarify_ids`. The reply lists each related walkthrough as an option and doesn't choose one.

### 5.3 Who decides to call `/settings/assist`

This depends on how the iSEM.AI gateway picks between `/webhook/{ASK}` and `/chat` today (open question B1). Recommended order:

1. The gateway sends every chat message to `/settings/assist` first.
2. That route runs step 1 and the score rules, which need no model call. If the best score is low, it returns `handled: false` in a few milliseconds, and the gateway sends the message to its usual route.
3. Only messages that look like settings questions pay for the routing call.

This keeps the extra cost low on a CPU-only server. The existing routes still work alone if the gateway skips the settings route.

### 5.4 Logging

Each request writes one log line: a request id, the question's hash (not the text, unless the iSEM.AI team agrees to keep text), the retrieved ids and scores, the intent, the walkthrough served, whether a question was asked, the model and prompt version, and how long it took. These are inputs for tuning and for the drift reports.

## 6. Contract between TESS-AIDA and the gateway

### 6.1 HTTP: `POST /settings/assist`

Request:

```json
{
  "question": "where do I change the auto decline score",
  "sessionId": "abc123",
  "user": {"id": "u-42", "roles": ["FRAUD_CONFIG_VIEW"], "tenant": "client-a", "exp": 1765600000, "sig": "hmac…"}
}
```

`user` is signed by the gateway with a shared secret (HMAC-SHA256 over the canonical JSON of the other fields). TESS-AIDA rejects it if the signature fails or `exp` has passed. Until the gateway can sign it (open question B2), phase 1 can run with permission filtering turned off by a setting, and every walkthrough treated as visible.

Response:

```json
{
  "handled": true,
  "kind": "walkthrough",                 
  "output": "To change the auto-decline score:\n1. Open System Configuration from the main menu.\n2. …\n\nFrom the User Guide 3.2, section 5.3 (page 47).",
  "walkthrough": {
    "id": "fraud-scoring.auto-decline-threshold",
    "goal": "Change the auto-decline score threshold",
    "guideVersion": "3.2",
    "source": {"section": "5.3 Fraud scoring", "page": 47},
    "overlayReady": true,
    "steps": [
      {"n": 1, "text": "Open System Configuration from the main menu.", "marker": "nav.system_configuration", "kind": "menu", "route": "/settings"},
      {"n": 2, "text": "Select Fraud Scoring.", "marker": "settings.fraud_scoring", "kind": "menu", "route": "/settings/fraud/scoring"},
      {"n": 3, "text": "Open the Thresholds tab.", "marker": "settings.fraud_scoring.tab.thresholds", "kind": "tab"},
      {"n": 4, "text": "Edit Auto-decline score, then click Save.", "marker": "settings.fraud_scoring.auto_decline_threshold", "kind": "field"}
    ]
  }
}
```

`kind` is one of `walkthrough`, `clarify` or `fallback`. A `clarify` response carries `"question"` and `"options": [{"walkthroughId", "label"}]` in place of `walkthrough`. `overlayReady` is false when any step has no marker.

### 6.2 WebSocket messages (implemented by the iSEM.AI gateway and widget)

Server to widget:

```json
{"type": "aida.walkthrough", "version": 1, "requestId": "r-1", "sessionId": "abc123",
 "text": "…same as output…", "walkthrough": { …as above… }}

{"type": "aida.clarify", "version": 1, "requestId": "r-2", "sessionId": "abc123",
 "question": "Which threshold do you mean?",
 "options": [{"walkthroughId": "fraud-scoring.auto-decline-threshold", "label": "Auto-decline score"},
             {"walkthroughId": "fraud-scoring.hold-threshold", "label": "Hold for review score"}]}
```

Widget to server:

```json
{"type": "aida.clarify.choose", "version": 1, "requestId": "r-2", "walkthroughId": "fraud-scoring.hold-threshold"}

{"type": "aida.walkthrough.event", "version": 1, "walkthroughId": "…", "event": "started|step|completed|closed|marker_missing",
 "step": 3, "marker": "settings.fraud_scoring.tab.thresholds"}
```

- Phase 1 widgets that don't know these types show `text` as a normal message. The gateway can also send `text` alone as an ordinary chat message.
- `aida.clarify.choose` is passed to `/settings/assist` as `{"choose": "<walkthroughId>", "sessionId": …}`. The chosen id must be one of the options last offered to that session; anything else is ignored.
- `aida.walkthrough.event` messages are only logged. They drive the drift report (a `marker_missing` event from real users is the earliest sign of drift).

## 7. iSEM.AI frontend work (phase 2)

### 7.1 Components

| Piece | What it does |
|---|---|
| `AidaWalkthroughOverlay` | Draws the dimmed backdrop, the highlight ring around the current marker, and a tooltip with the step text, a step count ("Step 3 of 4"), Back, Next, Skip and Close. Moves on when the user clicks the highlighted element or presses Next. |
| `useAidaWalkthrough` | Holds the step list and the current step. On each step: if `route` is set and differs from the current route, navigate with the app's router (no reload); wait up to a few seconds for `[data-aida-target="<marker>"]` to appear, using a `MutationObserver`; scroll it into view and position the highlight; handle window resizes and scrolling. |
| Marker allow-list | The overlay accepts only markers in the bundled copy of `ui_labels.yaml` (built into a JSON file at build time). Unknown markers count as missing. |
| Missing marker | Shows "I can't find this on your screen." and the remaining steps as text, then sends a `marker_missing` event. Never guesses a nearby element. |
| Widget changes | Shows a "Show me" button on `aida.walkthrough` messages where `overlayReady` is true, option buttons on `aida.clarify`, and sends the two widget-to-server message types. |

A tour library (for example driver.js or React Joyride) can provide the backdrop and highlight. Check its licence and React version support first. The marker lookup, waiting, allow-list and missing-marker handling are needed whichever library is used.

### 7.2 Markers

- Add `data-aida-target="<marker>"` to: main menu items, settings sub-menu items, tab headers, section or accordion headers, record lists, the buttons that open dialogs, and the fields named in approved walkthroughs.
- Marker names come from `ui_labels.yaml` and never from visible text, so translated labels or new wording don't break them.
- For shared components (a common `Tabs` or `FormField`), add an optional `aidaTarget` prop that renders the attribute, so screens only pass a name.

### 7.3 Which screens first

Pick by evidence, not by guess:

1. From the phase 1 logs, take the walkthroughs served most often, and the questions that got a `clarify` or `not_settings` reply.
2. Mark only the screens those walkthroughs pass through, until about 20 to 30 walkthroughs are fully `overlayReady`.

Likely candidates, to confirm with the team: the fraud scoring and risk factor configuration screens, rule configuration, and the user and permission screens (view only).

### 7.4 What the frontend doesn't need in phase 2

URL-driven tabs, record ids in links, any settings API, or any change to how pages save.

## 8. Drift checks

| Check | Where it runs | Fails when | Owner |
|---|---|---|---|
| D1 Label file is valid | TESS-AIDA tests, and frontend CI | Duplicate markers, or a label pointing to two markers on one screen | Whoever edits the file |
| D2 Every marker in `ui_labels.yaml` exists as a `data-aida-target` in the frontend source | Frontend CI (a script searching the source for the attribute and the `aidaTarget` prop) | A marker was removed or renamed | Frontend |
| D3 Every `data-aida-target` in the source is in `ui_labels.yaml` | Frontend CI, warning only | An element can't be pointed to yet | Frontend |
| D4 Every approved walkthrough refers only to markers in the current `ui_labels.yaml` | `publish-walkthroughs`, and TESS-AIDA CI | A walkthrough uses a marker that no longer exists | TESS-AIDA |
| D5 Rebuild report on each new guide version: new, changed, removed and unmapped steps compared with `approved/` | `build-walkthroughs` and `review-walkthroughs` | Guide wording no longer maps to a label, or a path changed | Reviewer |
| D6 Playwright replay: for each approved walkthrough, open the app as a test user, follow each step, and check the marker is visible after the previous click | Nightly, and before each iSEM.AI release, against a test environment | A path no longer works end to end | Frontend and QA |
| D7 Live `marker_missing` events above a set rate | Log review, weekly | Real users hit a broken step | TESS-AIDA |

Who owns the label file: during phase 1 it lives in TESS-AIDA. From phase 2 the source of truth moves to the frontend repository, because the markers live there. TESS-AIDA then gets a copy at build time, through `UI_LABELS_PATH`.

## 9. Tests and acceptance criteria

### Phase 0: discovery

Done when:

- The navigation passages for the top 20 to 30 settings questions are collected, from the guide and from real questions where available.
- A first `ui_labels.yaml` covers the labels those passages use.
- An evaluation file of at least 150 real or realistic questions exists, each labelled with the expected walkthrough id, or `clarify`, or `not_settings`. It includes vague and mixed-language wording.

### Phase 1: text walkthroughs (TESS-AIDA only)

Tests, written first and fully offline with `ScriptedModel`, `FakeStore` and the sample PDF:

- `test_walkthrough_models.py`: every validation rule in section 3.1 and 3.2, on both good and bad inputs.
- `test_walkthrough_extract.py`:
  - passage detection, including a list split across two pages and a page with no navigation;
  - the schema is passed in `response_format`;
  - markers are filled by code;
  - a repeated label ("Save") is resolved by screen;
  - an invalid model reply becomes a flagged draft.
- `test_walkthrough_review_publish.py`:
  - the change summary;
  - approving needs a name;
  - only approved entries are published;
  - republishing replaces the previous version;
  - publish refuses a walkthrough with an unknown marker (D4).
- `test_settings_pipeline.py`:
  - each score rule;
  - the permission filter;
  - the routing call can only return retrieved ids;
  - the reply text comes from the stored walkthrough and not from model text;
  - a clarify answer by number or label serves the chosen walkthrough with no model call;
  - only one clarify round;
  - `not_settings` returns `handled: false`.
- `test_settings_route.py`:
  - the API key is required;
  - a bad or expired user signature is rejected;
  - the response shape;
  - `choose` accepts only an id from the last options offered.
- `test_schema_and_providers.py` (extended): `response_format` reaches Ollama as `format` and Anthropic as a forced tool; leaving it out changes nothing.
- All existing tests still pass unchanged.

Acceptance:

- On the evaluation file, using the real model, measured with `eval-settings`:
  - the correct walkthrough or a correct clarify: at least 85% (a starting target; set the final bar with the team);
  - a wrong walkthrough served without asking: no more than 3%;
  - `not_settings` questions wrongly handled: no more than 5%.
- The 95th-percentile response time on the target CPU server for a handled question is agreed with the team and recorded. Messages rejected by the score rules return without any model call.
- Every served walkthrough is approved and shows its guide version and page.
- The iSEM.AI chat shows the text with no frontend change.

### Phase 2: overlay

Tests:

- Frontend unit tests for `useAidaWalkthrough`: route change, waiting for a late element, timeout leading to `marker_missing`, unknown markers rejected, Close and Skip.
- Playwright replay (D6) for every `overlayReady` walkthrough.
- A check that the overlay never sends clicks or key presses into the page, by asserting that no form value changes during a replay that only presses Next.
- D2 and D3 running in frontend CI.

Acceptance:

- Every walkthrough for the first screens replays cleanly in the test environment.
- A missing marker always falls back to text and is logged.
- Keyboard use works (Tab to Next and Close, Escape closes), and the highlight is visible in the app's themes.
- No change to how any settings page saves or validates.

### Phase 3 (optional): deep links

Tests and acceptance to be written if this phase is chosen. It needs URL-driven tabs and a focus hook on the screens involved, as described in design revision 2.

## 10. Order of work and dependencies

```
Phase 0  discovery ──┬──> labels v1 ──┐
                     └──> eval file ──┤
                                      v
Phase 1  llm.response_format ─┐
         vectorstore scores ──┼──> walkthroughs/models + labels ──> extract ──> review/publish ──┐
         config + container ──┘                                                                 v
                                               pipelines/settings + route ──> eval-settings ──> tune thresholds
                                                                                                 │
         gateway: call /settings/assist first, pass text through (iSEM.AI) ────────────────────────┤
                                                                                                 v
Phase 2  frontend: overlay + hook ──┐                                                    phase 1 live
         markers on first screens ──┼──> widget "Show me" + WS types ──> D2/D3 in CI ──> D6 replay ──> overlay live
         label file moves to frontend repo ┘
```

Suggested order inside phase 1:

1. `llm.py` structured output, `vectorstore.py` scores, config and container.
2. Data model and label loader.
3. Extraction.
4. Review and publish.
5. Settings pipeline.
6. Route and CLI.
7. Evaluation run and threshold tuning.

Steps 1 to 4 can be done without any iSEM.AI involvement. Step 5 onward needs the evaluation file. Going live needs the gateway change.

Phase 2 can start on the frontend side (overlay component, marker convention) while phase 1 is being tuned. It needs only the step-list format in section 6, which phase 1 fixes early.

## 11. Risks

| Risk | Effect | How the plan reduces it |
|---|---|---|
| The guide's navigation text is inconsistent, out of date, or doesn't name tabs and buttons as they appear on screen | Many unmapped steps, or wrong paths | Unmapped steps are shown to the reviewer and served as text only; D5 reports them on each guide upload; Phase 0 checks guide quality before any build work |
| The guide version doesn't match a client's iSEM.AI release (on-prem clients upgrade at different times) | Walkthroughs describe screens the client doesn't have | Walkthroughs carry `guideVersion`; the gateway can pass the client's release so the matching set is used (open question B4) |
| The 8B model picks the wrong walkthrough | User follows the wrong path | Choices limited to retrieved ids; score rules ask a question when unsure; an accuracy target that must be met before going live |
| Extraction misreads a passage | Wrong steps in a draft | A person approves every walkthrough; failed extractions are kept and flagged, not dropped |
| Text in an uploaded document tries to steer the model | Bad steps or wording | Output limited to listed labels; overlay only highlights; human approval before use |
| Markers drift as the UI changes | Overlay can't find elements | D2, D4, D6 and D7; missing markers always fall back to text |
| Extra model call per message on a CPU-only server | Slower chat | Score rules return non-settings messages without a model call; one routing call at most per question |
| The review step becomes a bottleneck | Walkthroughs stay in drafts | `--approve-unchanged` for repeat builds; the review list shows only new and changed items |
| The tour library's licence or React version doesn't fit | Rework of the overlay | Check before choosing; the hook and allow-list don't depend on the library |
| Logging questions may capture customer data typed into the chat | Privacy and compliance exposure | Log a hash by default; keep text only if the iSEM.AI team agrees and sets a retention period |

## 12. Open questions that block each phase

**Before phase 0 and phase 1 can start**

- A1. Can you share the current user guide (or the sections on settings) so the navigation style can be checked? Does it use "Path: A > B > C" or free prose, and does it use the on-screen labels?
- A2. Who will review and approve the walkthroughs: you, a business analyst, or the documentation owner?
- A3. Which 20 to 30 settings do users ask about most? Support tickets or chat history would help if they exist.

**Before phase 1 can go live**

- B1. How does the iSEM.AI gateway decide today between the ask route and the chat route, and can it call `/settings/assist` first?
- B2. Can the gateway sign a user context (user id, roles, tenant, expiry) with a shared secret? Without it, phase 1 runs without permission filtering.
- B3. What response time is acceptable for a settings answer on the target CPU-only server?
- B4. Can the gateway pass the client's iSEM.AI release, so the right guide version's walkthroughs are used?
- B5. May question text be kept in logs, and for how long?

**Before phase 2 can start**

- C1. Who owns the frontend work, and can `ui_labels.yaml` live in the frontend repository with the CI checks?
- C2. Is the chat widget in the same React app as the screens (so it can drive an overlay), or in a separate frame?
- C3. Is there a test environment and a test user for the Playwright replay?
- C4. Are shared `Tabs` and form-field components used across settings screens, so markers can be added through one prop?

**Before phase 3**

- E1. Are tabs and sections driven by the URL anywhere today?
