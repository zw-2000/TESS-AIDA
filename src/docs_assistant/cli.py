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
    b = sub.add_parser("build-walkthroughs", help="Draft settings walkthroughs from a user guide PDF")
    b.add_argument("pdf", type=Path)
    b.add_argument("--version", required=True, help="guide version, e.g. 3.2")
    b.add_argument("--force", action="store_true", help="overwrite an existing draft of this version")
    rv = sub.add_parser("review-walkthroughs", help="Change summary of a draft; approve or reject entries")
    rv.add_argument("--draft", type=Path, help="draft file (default: the only one in WALKTHROUGH_DIR/drafts)")
    rv.add_argument("--approve", metavar="ID")
    rv.add_argument("--reject", metavar="ID")
    rv.add_argument("--approve-unchanged", action="store_true", help="approve every unchanged entry")
    rv.add_argument("--by", metavar="NAME", help="reviewer's name, needed to approve or reject")
    sub.add_parser("publish-walkthroughs", help="Embed approved walkthroughs into WALKTHROUGH_COLLECTION")
    st = sub.add_parser("settings", help="Settings walkthrough for a question (the /settings/assist route)")
    st.add_argument("question")
    st.add_argument("--session", default="cli")
    ev = sub.add_parser("eval-settings", help="Score the settings route on a labelled question file")
    ev.add_argument("file", type=Path, help="YAML list or JSONL of {question, expected}")
    ev.add_argument("--sweep", action="store_true", help="also rescore nearby distance limits, with no model calls")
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
    elif args.cmd == "build-walkthroughs":
        from .walkthroughs.extract import build_walkthroughs
        from .walkthroughs.models import draft_path

        out = draft_path(settings.walkthrough_dir, {"file": args.pdf.name, "version": args.version})
        if out.exists() and not args.force:  # it may hold review decisions
            return _fail(f"{out} already exists; pass --force to rebuild it")
        print("Wrote", build_walkthroughs(args.pdf.read_bytes(), args.pdf.name, args.version, ct.ui_labels,
                                          ct.model("WALKTHROUGH_EXTRACT"), settings.role("WALKTHROUGH_EXTRACT").model,
                                          settings.walkthrough_dir))
    elif args.cmd == "review-walkthroughs":
        from .walkthroughs.review import approve, reject, summarize

        root = settings.walkthrough_dir
        drafts = [args.draft] if args.draft else sorted((Path(root) / "drafts").glob("*.yaml"))
        if len(drafts) != 1:
            return _fail(f"{len(drafts)} drafts in {root}/drafts; pick one with --draft")
        ids = [args.approve] if args.approve else []
        if args.approve_unchanged:
            ids += summarize(root, drafts[0])["unchanged"]
        try:
            for wid in ids:
                approve(root, drafts[0], wid, args.by, ct.ui_labels)
            if args.reject:
                reject(drafts[0], args.reject, args.by)
        except ValueError as exc:
            return _fail(str(exc))
        print(json.dumps(summarize(root, drafts[0]), indent=2))
    elif args.cmd == "publish-walkthroughs":
        from .walkthroughs.publish import publish

        try:
            print(f"Published {publish(settings.walkthrough_dir, ct.ui_labels, ct.walkthrough_store)} walkthroughs")
        except ValueError as exc:
            return _fail(str(exc))
    elif args.cmd == "settings":
        from .pipelines.settings import assist

        out = assist(ct.settings_deps(), args.question, args.session)
        print(out["output"] if out["handled"] else "Not a settings question: the chat route would answer it.")
    elif args.cmd == "eval-settings":
        from .walkthroughs.evaluate import load_cases, report, run, sweep
        from .walkthroughs.models import load_approved

        deps = ct.settings_deps()
        try:
            cases = load_cases(args.file, load_approved(deps.root))
        except (OSError, ValueError) as exc:
            return _fail(str(exc))
        results = run(deps, cases)
        print(report(deps, results, sweep(deps, results) if args.sweep else None))
    return 0


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
