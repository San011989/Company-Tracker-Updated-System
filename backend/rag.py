"""Data & Ask: upload documents (RAG), ask questions by prompt over documents AND live
attendance data, and export data. All routes need the Dashboard/Report login."""
import io
import json
import os
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

import loaders
from tablesearch import search_tables
from core import (CAPTURE_DIR, TABLES_DIR, UPLOAD_DIR, WORK_HOURS, TZ, all_staff, daily_rows, docs_col,
                  now, require_role)

router = APIRouter(prefix="/api", dependencies=[Depends(require_role("report"))])

CHAT_MODEL = os.getenv("CHAT_MODEL", "gpt-4o-mini")
EMBED_MODEL = os.getenv("EMBED_MODEL", "text-embedding-3-small")
MAX_UPLOAD_MB = 50
EXPORT_COLS = ["date", "name", "project_name", "designation", "check_in", "check_out", "hours", "status",
               "city", "district", "state", "lat", "lon", "in_photo", "out_photo"]

_client = None


def ai():
    global _client
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(503, "AI features need OPENAI_API_KEY set on the server.")
    if _client is None:
        from openai import OpenAI
        _client = OpenAI()
    return _client


def embed(texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), 100):
        r = ai().embeddings.create(model=EMBED_MODEL, input=texts[i:i + 100])
        out += [d.embedding for d in r.data]
    return out


# ---------------------------------------------------------------- indexing
def split_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    text, chunks, i = text.strip(), [], 0
    while i < len(text):
        end = min(i + size, len(text))
        if end < len(text):
            cut = max(text.rfind("\n\n", i, end), text.rfind("\n", i, end), text.rfind(". ", i, end))
            if cut > i + size * 0.5:
                end = cut + 1
        chunks.append(text[i:end].strip())
        if end >= len(text):
            break
        i = max(end - overlap, i + 1)
    return [c for c in chunks if c]


def chunk_prose(docs: list) -> list:
    out = []
    for d in docs:
        label = f"[Source: {d.metadata.get('source')}"
        if d.metadata.get("page") is not None:
            label += f", Page {d.metadata['page'] + 1}"
        label += "]"
        for piece in split_text(d.page_content):
            out.append(loaders.Document(f"{label}\n{piece}", {**d.metadata, "type": "text"}))
    return out


def pdf_documents(data: bytes, name: str) -> list:
    import pdfplumber
    docs = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages):
            t = page.extract_text()
            if t and t.strip():
                docs.append(loaders.Document(t, {"source": name, "page": i}))
    if not docs:
        raise ValueError("This PDF has no selectable text (it looks scanned). OCR is not enabled.")
    return docs


def overview_doc(docs: list, name: str):
    sample = "\n\n".join(d.page_content for d in docs[:5])[:8000]
    prompt = ("Give a short overview of what this document contains: its main topics and key themes, "
              "based on these initial pages:\n\n" + sample)
    text = ai().chat.completions.create(model=CHAT_MODEL, temperature=0,
                                        messages=[{"role": "user", "content": prompt}]).choices[0].message.content
    return loaders.Document(f"DOCUMENT OVERVIEW AND SUMMARY:\nFile Name: {name}\n\n{text}",
                            {"source": name, "type": "overview"})


def process_upload(name: str, data: bytes) -> int:
    ext = loaders.get_ext(name)
    tables = {}
    if ext in loaders.TABULAR_EXTS:
        chunks = loaders.load_tabular(data, name)
        tables = loaders.load_tables(data, name)
    elif ext in loaders.TEXT_EXTS:
        docs = loaders.load_text(data, name)
        chunks = chunk_prose(docs)
        if chunks:
            chunks.append(overview_doc(docs, name))
    elif ext == ".pdf":
        docs = pdf_documents(data, name)
        chunks = chunk_prose(docs)
        if chunks:
            chunks.append(overview_doc(docs, name))
    else:
        raise ValueError(f"Unsupported file type: {ext or 'none'}. Use PDF, CSV, Excel, TXT or MD.")
    if not chunks:
        raise ValueError("No readable content found in this file.")

    vectors = embed([c.page_content for c in chunks])      # embed first: a failure keeps the old version
    docs_col.delete(where={"source": name})
    loaders.delete_tables(str(TABLES_DIR), name)
    stamp = now().isoformat(timespec="seconds")
    for s in range(0, len(chunks), 500):
        part = chunks[s:s + 500]
        docs_col.add(
            ids=[uuid.uuid4().hex for _ in part],
            documents=[c.page_content for c in part],
            metadatas=[{**{k: v for k, v in c.metadata.items() if v is not None}, "uploaded_at": stamp} for c in part],
            embeddings=vectors[s:s + 500],
        )
    if tables:
        loaders.save_tables(str(TABLES_DIR), name, tables)
    (UPLOAD_DIR / loaders._safe(name)).write_bytes(data)
    return len(chunks)


# ---------------------------------------------------------------- file routes
@router.post("/data/upload")
def upload(files: list[UploadFile] = File(...)):
    results = []
    for f in files:
        name = os.path.basename(f.filename or "file")
        data = f.file.read()
        if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
            results.append({"name": name, "error": f"Larger than {MAX_UPLOAD_MB} MB"})
            continue
        try:
            results.append({"name": name, "chunks": process_upload(name, data)})
        except HTTPException:
            raise
        except Exception as e:
            results.append({"name": name, "error": str(e)})
    return results


@router.get("/data/files")
def list_files():
    counts: dict[str, int] = {}
    for m in docs_col.get(include=["metadatas"])["metadatas"]:
        counts[m.get("source", "?")] = counts.get(m.get("source", "?"), 0) + 1
    out = []
    for s, n in sorted(counts.items()):
        p = UPLOAD_DIR / loaders._safe(s)
        out.append({"name": s, "chunks": n, "size_kb": round(p.stat().st_size / 1024, 1) if p.exists() else None})
    return out


@router.get("/data/file")
def get_file(name: str):
    p = UPLOAD_DIR / loaders._safe(name)
    if not p.exists():
        raise HTTPException(404, "File not found")
    return FileResponse(p, filename=name)


@router.delete("/data/file")
def delete_file(name: str):
    docs_col.delete(where={"source": name})
    loaders.delete_tables(str(TABLES_DIR), name)
    (UPLOAD_DIR / loaders._safe(name)).unlink(missing_ok=True)
    return {"deleted": name}


# ---------------------------------------------------------------- exports
def _range(date_from: Optional[str], date_to: Optional[str]):
    today = now().strftime("%Y-%m-%d")
    a, b = date_from or today, date_to or date_from or today
    try:
        datetime.strptime(a, "%Y-%m-%d"), datetime.strptime(b, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")
    return a, b


@router.get("/data/export")
def export_data(request: Request, date_from: Optional[str] = None, date_to: Optional[str] = None,
                name: Optional[str] = None, format: str = "csv"):
    a, b = _range(date_from, date_to)
    rows = daily_rows(a, b, name)
    base = str(request.base_url).rstrip("/")
    for r in rows:
        for k in ("in_photo", "out_photo"):
            r[k] = base + r[k] if r[k] else ""
    df = pd.DataFrame(rows, columns=EXPORT_COLS)
    tag = a if a == b else f"{a}_to_{b}"
    if format == "xlsx":
        buf = io.BytesIO()
        df.to_excel(buf, index=False)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=attendance_{tag}.xlsx"})
    return StreamingResponse(iter([df.to_csv(index=False)]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=attendance_{tag}.csv"})


@router.get("/data/photos")
def export_photos(date_from: Optional[str] = None, date_to: Optional[str] = None, name: Optional[str] = None):
    a, b = _range(date_from, date_to)
    buf, n = io.BytesIO(), 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in daily_rows(a, b, name):
            for k in ("in_photo", "out_photo"):
                f = CAPTURE_DIR / Path(r[k]).name if r[k] else None
                if f and f.exists():
                    z.write(f, arcname=f"{r['date']}/{f.name}")
                    n += 1
    if not n:
        raise HTTPException(404, "No photos in this date range")
    tag = a if a == b else f"{a}_to_{b}"
    return StreamingResponse(iter([buf.getvalue()]), media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename=photos_{tag}.zip"})


# ---------------------------------------------------------------- ask (tool-using assistant)
TOOLS = [
    {"type": "function", "function": {
        "name": "query_attendance",
        "description": "Live attendance from the database: one row per person per day with check-in/out times, hours, "
                       "status, place, coordinates and photos. Use for any question about who came, when, hours, "
                       "late/short days, locations or photos.",
        "parameters": {"type": "object", "properties": {
            "date_from": {"type": "string", "description": "YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "YYYY-MM-DD (same as date_from for one day)"},
            "name": {"type": "string", "description": "Optional person name (partial match)"},
            "include_absent": {"type": "boolean", "description": "For a single day, also list registered staff with no attendance"}},
            "required": ["date_from"]}}},
    {"type": "function", "function": {
        "name": "list_staff",
        "description": "Registered staff profiles (project, designation, email, contact, state, district, joining date).",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "read_table",
        "description": "Rows of uploaded CSV/Excel files. Case-insensitive text match on every cell, so use it for ANY "
                       "question about a person, value or row in a spreadsheet ('data of venna', 'score of Punit', "
                       "'show the table'). 'contains' takes the user's own words (partial words are fine). "
                       "Leave 'file' empty to search all uploaded tables.",
        "parameters": {"type": "object", "properties": {
            "contains": {"type": "string", "description": "Word(s) to find in a row, exactly as the user typed them. Omit to read the first rows."},
            "file": {"type": "string", "description": "Optional file name (partial is fine)"},
            "max_rows": {"type": "integer"}}}}},
    {"type": "function", "function": {
        "name": "search_documents",
        "description": "Meaning-based search of uploaded PDF / TXT / MD files and spreadsheet summaries. Best for "
                       "questions about topics and content. For a specific person or value inside a spreadsheet use "
                       "read_table instead. For summary / overview / column questions include 'overview' in the query.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "file": {"type": "string", "description": "Optional file name to limit the search"}},
            "required": ["query"]}}},
]


def system_prompt() -> str:
    t = now()
    return (
        f"You are the assistant inside Labronics' attendance system. Today is {t:%A %d %B %Y} (timezone {TZ.key}).\n"
        "Answer only from tool results; never guess names, times or numbers. Quote them exactly.\n"
        "Use the user's words exactly: 'venna' stays 'venna'. Never add a surname or detail the user did not type. "
        "A short follow-up refers to the previous turn.\n"
        f"Status meanings: Green = worked {WORK_HOURS:g}h or more, Red = less, Working = checked in today and not out, "
        "No check-out = never checked out, Absent = no attendance that day.\n"
        "UPLOADED FILES: for anything about a person, value or row in a spreadsheet/CSV, call read_table with "
        "contains=<the user's word(s)> BEFORE saying anything is missing. If it returns did_you_mean, try those. "
        "Say 'not found' only after read_table (and search_documents when useful) found nothing, and then mention "
        "which files you searched and any did_you_mean names. For PDF/TXT content use search_documents.\n"
        "The app shows the full rows from query_attendance and read_table in a table (with photos and a CSV download) "
        "and lists the exact references (file, sheet/page, rows, text) under your answer, so do NOT repeat the rows. "
        "Give a short answer: what was found, counts, who stands out.\n"
        "When your answer used uploaded files, finish with one line: Reference: <file name> (sheet / page / rows).\n"
        "Commands such as 'show', 'list' or 'download' are requests: fetch the data. "
        "Resolve 'today', 'yesterday', 'this week', 'this month' from today's date."
    )


def add_ref(state: dict, kind: str, file: str, where: str = "", snippet: str = ""):
    key = (kind, file, where, snippet[:60])
    if key in state["seen"] or len(state["refs"]) >= 12:
        return
    state["seen"].add(key)
    state["refs"].append({"kind": kind, "file": file, "where": where, "snippet": snippet})


def _source_names() -> dict:
    return {loaders._safe(m.get("source", "")): m.get("source", "")
            for m in docs_col.get(include=["metadatas"])["metadatas"]}


def run_tool(name: str, args: dict, state: dict):
    if name == "query_attendance":
        a = args.get("date_from") or now().strftime("%Y-%m-%d")
        b = args.get("date_to") or a
        try:
            rows = daily_rows(a, b, args.get("name"), bool(args.get("include_absent")))
        except ValueError:
            return {"error": "Dates must be YYYY-MM-DD"}
        state["rows"] = rows[:500]
        who = f" · {args['name']}" if args.get("name") else ""
        add_ref(state, "attendance", "Attendance database", f"{a} to {b}{who}", f"{len(rows)} attendance rows found")
        slim = [{**{k: v for k, v in r.items() if k not in ("in_photo", "out_photo")},
                 "has_in_photo": bool(r["in_photo"]), "has_out_photo": bool(r["out_photo"])} for r in rows[:150]]
        return {"total_rows": len(rows), "rows": slim}
    if name == "list_staff":
        q = (args.get("name") or "").lower()
        keep = ("name", "project_name", "designation", "gender", "email", "contact", "employee_since", "state", "district")
        out = [{k: s.get(k, "") for k in keep} for s in all_staff() if q in s["name"].lower()]
        add_ref(state, "staff", "Registered staff", args.get("name") or "all", f"{len(out)} staff profiles")
        return out
    if name == "read_table":
        r = search_tables(str(TABLES_DIR), args.get("file"), args.get("contains"),
                          min(int(args.get("max_rows") or 100), 500), _source_names())
        if not r["searched"]:
            return {"error": "No uploaded spreadsheet or CSV matches. Upload one first, or use search_documents."}
        for ref in r["refs"]:
            add_ref(state, ref["kind"], ref["file"], ref["where"], ref["snippet"])
            state["sources"].add(ref["file"])
        if r["rows"]:
            state["rows"] = r["rows"]
        return {"total_matching_rows": r["total_matching"], "searched": r["searched"], "note": r["note"],
                "did_you_mean": r["did_you_mean"], "columns": r["columns"], "rows": r["rows"][:40]}
    if name == "search_documents":
        n = docs_col.count()
        if n == 0:
            return {"results": [], "note": "No documents have been uploaded yet."}
        kw = {"query_embeddings": [embed([args["query"]])[0]], "n_results": min(8, n),
              "include": ["documents", "metadatas", "distances"]}
        if args.get("file"):
            kw["where"] = {"source": args["file"]}
        r = docs_col.query(**kw)
        out = []
        for doc, m, dist in zip(r["documents"][0], r["metadatas"][0], r["distances"][0]):
            src = m.get("source", "?")
            parts = []
            if m.get("sheet"):
                parts.append(f"Sheet {m['sheet']}")
            if "page" in m:
                parts.append(f"Page {m['page'] + 1}")
            if m.get("row_start"):
                parts.append(f"Rows {m['row_start']}-{m['row_end']}")
            if m.get("type") == "overview":
                parts.append("Overview")
            where = " · ".join(parts)
            state["sources"].add(src)
            add_ref(state, "table" if m.get("sheet") else "document", src, where, doc[:600])
            out.append({"source": src, "where": where, "distance": round(dist, 3), "text": doc})
        return {"results": out}
    return {"error": f"Unknown tool {name}"}


class AskIn(BaseModel):
    question: str
    history: list[dict] = []


@router.post("/ask")
def ask(b: AskIn):
    if not b.question.strip():
        raise HTTPException(400, "Type a question first")
    msgs = [{"role": "system", "content": system_prompt()}]
    for m in b.history[-6:]:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            msgs.append({"role": m["role"], "content": m["content"][:1500]})
    msgs.append({"role": "user", "content": b.question})
    state = {"rows": [], "sources": set(), "refs": [], "seen": set()}

    def reply(text):
        return {"answer": text, "rows": state["rows"], "sources": sorted(state["sources"]), "references": state["refs"]}

    try:
        for _ in range(6):
            resp = ai().chat.completions.create(model=CHAT_MODEL, messages=msgs, tools=TOOLS, temperature=0)
            m = resp.choices[0].message
            if not m.tool_calls:
                return reply(m.content or "")
            msgs.append(m.model_dump(exclude_none=True))
            for tc in m.tool_calls:
                try:
                    result = run_tool(tc.function.name, json.loads(tc.function.arguments or "{}"), state)
                except HTTPException:
                    raise
                except Exception as e:
                    result = {"error": str(e)}
                msgs.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result, default=str)[:30000]})
        return reply("That question needed too many steps. Try asking for a smaller date range.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"The AI request failed: {e}")
