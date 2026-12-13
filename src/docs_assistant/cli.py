"""Command line: run the server, ingest, and try each pipeline from a terminal."""
from __future__ import annotations

import argparse
import base64
import json
import logging
import sys
from pathlib import Path

from .config import Settings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="docs-assistant", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the HTTP server")
    d = sub.add_parser("ingest-docs", help="Upload Document Pipeline: add PDF user guides / FSDs")
    d.add_argument("pdfs", nargs="+", type=Path)
    sub.add_parser("ingest-schema", help="Schema Retrieval Pipeline (the manual trigger)")
    a = sub.add_parser("ask", help="Chat Querying Pipeline (webhook agent)")
    a.add_argument("question")
    a.add_argument("--session", default="cli")
    c = sub.add_parser("chat", help="Testing Chat Querying Pipeline (docs + SQL agent)")
    c.add_argument("message")
    c.add_argument("--session", default="cli")
    r = sub.add_parser("report", help="Report Generation Pipeline")
    r.add_argument("question")
    r.add_argument("--out", type=Path, default=Path("reports_out"))
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()

    if args.cmd == "serve":
        import uvicorn

        from .server import create_app

        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
        return 0

    from .container import Container

    ct = Container(settings)
    if args.cmd == "ingest-docs":
        from .ingest.documents import UploadedFile, ingest_files

        files = [UploadedFile(f.name, "application/pdf", f.read_bytes()) for f in args.pdfs]
        print(json.dumps(ingest_files(files, ct.doc_store, ct.doc_splitter), indent=2))
    elif args.cmd == "ingest-schema":
        from .ingest.schema import ingest_schema

        print(f"Inserted {ingest_schema(ct.db, ct.schema_store, ct.schema_splitter)} schema chunks")
    elif args.cmd == "ask":
        from .pipelines.chat import ask_webhook

        out = ask_webhook(args.question, args.session, agent_model=ct.model("ASK_AGENT"),
                          qa_model=ct.model("ASK_QA"), doc_store=ct.doc_store, memory=ct.ask_memory,
                          qa_top_k=settings.qa_top_k, max_iterations=settings.agent_max_iterations)
        print(out["output"])
    elif args.cmd == "chat":
        from .pipelines.chat import chat_message

        out = chat_message(args.message, args.session, agent_model=ct.model("CHAT_AGENT"),
                           qa_model=ct.model("CHAT_QA"), doc_store=ct.doc_store, tables_store=ct.schema_store,
                           db=ct.db, memory=ct.chat_memory, qa_top_k=settings.qa_top_k,
                           tables_top_k=settings.chat_tables_top_k, sql_max_rows=settings.chat_sql_max_rows,
                           max_iterations=settings.agent_max_iterations)
        print(out["output"])
    elif args.cmd == "report":
        from .pipelines.report import run_report

        body = run_report(args.question, ct.report_deps())[0]
        file_uri = body.pop("file", None)
        print(json.dumps(body, indent=2))
        if file_uri:
            header, b64 = file_uri.split(",", 1)
            ext = ".pdf" if "pdf" in header else ".xlsx"
            args.out.mkdir(parents=True, exist_ok=True)
            path = args.out / (body["fileBase"] + ext)
            path.write_bytes(base64.b64decode(b64))
            print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
