"""Schema Retrieval Pipeline: MS SQL schema -> one "table card" per table -> Chroma.

n8n nodes: When clicking 'Execute workflow' -> Microsoft SQL:getSchema -> Code in JavaScript ->
Chroma Vector Store: Schema Insert (+ Default Schema Loader, Recursive Character Text
Splitter1 5000/500, Embeddings Schema).

Edit KNOWLEDGE (and SKIP) here the same way the Code node's `knowledge` object was edited.
"""
from __future__ import annotations

import logging

from ..db import Database
from ..splitter import RecursiveCharacterTextSplitter
from ..vectorstore import ChromaStore, Document

log = logging.getLogger(__name__)

# Verbatim from the "Microsoft SQL:getSchema" node.
SCHEMA_QUERY = """WITH cols AS (
    SELECT 
        c.TABLE_SCHEMA,
        c.TABLE_NAME,
        STRING_AGG(
            CAST(c.COLUMN_NAME + ' ' + c.DATA_TYPE
                 + CASE WHEN c.IS_NULLABLE = 'NO' THEN ' NOT NULL' ELSE '' END
            AS NVARCHAR(MAX)), ', '
        ) WITHIN GROUP (ORDER BY c.ORDINAL_POSITION) AS columns
    FROM INFORMATION_SCHEMA.COLUMNS c
    JOIN INFORMATION_SCHEMA.TABLES t
      ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
    WHERE t.TABLE_TYPE = 'BASE TABLE'
      -- Optional allowlist (recommended):
      AND t.TABLE_NAME NOT LIKE '%log%'
      AND c.TABLE_NAME NOT IN ('_ACCOUNTS', '_CUSTOMERS', '_TXN')
    GROUP BY c.TABLE_SCHEMA, c.TABLE_NAME
),
fks AS (
    SELECT 
        OBJECT_SCHEMA_NAME(f.parent_object_id) AS TABLE_SCHEMA,
        OBJECT_NAME(f.parent_object_id) AS TABLE_NAME,
        STRING_AGG(
            CAST(COL_NAME(fc.parent_object_id, fc.parent_column_id) + ' -> '
                 + OBJECT_NAME(f.referenced_object_id) + '.'
                 + COL_NAME(fc.referenced_object_id, fc.referenced_column_id)
            AS NVARCHAR(MAX)), '; '
        ) AS relations
    FROM sys.foreign_keys f
    JOIN sys.foreign_key_columns fc ON f.object_id = fc.constraint_object_id
    GROUP BY f.parent_object_id
)
SELECT 
    cols.TABLE_SCHEMA + '.' + cols.TABLE_NAME AS [table],
    cols.TABLE_NAME AS table_name,
    cols.columns,
    ISNULL(fks.relations, '') AS relations
FROM cols
LEFT JOIN fks 
  ON fks.TABLE_SCHEMA = cols.TABLE_SCHEMA AND fks.TABLE_NAME = cols.TABLE_NAME
ORDER BY cols.TABLE_NAME;"""

# ============================================================
# TABLE KNOWLEDGE (from the "Code in JavaScript" node) — this is what makes retrieval accurate.
# purpose:   what the table holds, in plain language
# questions: example questions this table answers (helps matching)
# joins:     how it links to other tables
# columns:   meanings of cryptic columns (optional)
# Tables not listed here are still indexed, just found less reliably.
# ============================================================
KNOWLEDGE: dict[str, dict] = {
    "_CUSTOMERS": {
        "purpose": "Customer master data. One row per customer: CIF number, full name, status, branch, "
                   "nationality, date of birth, gender.",
        "questions": [
            "how many customers are there",
            "find customer by name",
            "customer details or profile",
            "customer nationality, age, or date of birth",
        ],
        "joins": "Links to AW_* tables via ENTITY_ID.",  # <- verify
        "columns": {
            "INFO_NAT": "nationality code",
            "INFO_GEN": "gender (1 = male)",  # <- verify
            "INFO_MARRY": "marital status",
            "CIF_STATUS": "customer status (1 = active)",  # <- verify
        },
    },
    "AW_FDS": {
        "purpose": "Watchlist FDS entries per entity.",
        "questions": ["watchlist matches for a person", "FDS codes for an entity"],
        "joins": "Links to other AW_* tables via ENTITY_ID and SYS_ID.",
        "columns": {},
    },
    # ... add more tables
}

# Skip noisy/irrelevant tables entirely (optional)
SKIP: set[str] = set()


def build_table_card(row: dict, knowledge: dict | None = None) -> str:
    k = (knowledge if knowledge is not None else KNOWLEDGE).get(row.get("table_name"), {})
    lines = [f"Table: {row.get('table')}"]
    if k.get("purpose"):
        lines.append(f"Purpose: {k['purpose']}")
    if k.get("questions"):
        lines.append("Answers questions like: " + "; ".join(k["questions"]))
    if k.get("joins"):
        lines.append(f"Joins: {k['joins']}")
    if row.get("relations"):
        lines.append(f"Foreign keys: {row['relations']}")
    lines.append(f"Columns: {row.get('columns')}")
    col_notes = list((k.get("columns") or {}).items())
    if col_notes:
        lines.append("Column meanings: " + "; ".join(f"{c} = {m}" for c, m in col_notes))
    return "\n".join(lines)


def build_table_docs(rows: list[dict], knowledge: dict | None = None, skip: set[str] | None = None) -> list[Document]:
    knowledge = KNOWLEDGE if knowledge is None else knowledge
    skip = SKIP if skip is None else skip
    docs = []
    for row in rows:
        if row.get("table_name") in skip:
            continue
        docs.append(Document(
            build_table_card(row, knowledge),
            {"table": row.get("table"), "table_name": row.get("table_name"),
             "documented": bool((knowledge.get(row.get("table_name")) or {}).get("purpose"))},
        ))
    returned = {r.get("table_name") for r in rows}
    for name in knowledge:
        if name not in returned:
            log.warning("KNOWLEDGE documents %s, but the schema query did not return it "
                        "(check the NOT IN / NOT LIKE filters in SCHEMA_QUERY)", name)
    return docs


def ingest_schema(db: Database, store: ChromaStore, splitter: RecursiveCharacterTextSplitter) -> int:
    rows = db.query(SCHEMA_QUERY).rows
    docs = build_table_docs(rows)
    chunks: list[Document] = []
    for d in docs:
        for i, c in enumerate(splitter.split_text(d.page_content)):
            chunks.append(Document(c, {**d.metadata, "chunk": i}))
    return store.add_documents(chunks, batch_size=5000, key="table")
