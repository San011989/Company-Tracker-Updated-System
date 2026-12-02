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
from core import (CAPTURE_DIR, TABLES_DIR, UPLOAD_DIR, WORK_HOURS, TZ, all_staff, daily_rows, docs_col,
                  now, require_role)

router = APIRouter(prefix="/api", dependencies=[Depends(require_role("report"))])

CHAT_MODEL = os.getenv("CHAT_MODEL", "gpt-4o-mini")
EMBED_MODEL = os.getenv("EMBED_MODEL", "text-embedding-3-small")
MAX_UPLOAD_MB = 50
EXPORT_COLS = ["date", "name", "project_name", "designation", "check_in", "check_out", "hours", "status",
               "city", "state", "lat", "lon", "in_photo", "out_photo"]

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
        "name": "search_documents",
        "description": "Search the files the admin uploaded (PDF, CSV, Excel, TXT). For summary / overview / column "
                       "questions include the word 'overview' in the query.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "file": {"type": "string", "description": "Optional file name to limit the search"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_table",
        "description": "Rows of an uploaded CSV/Excel file. Use for 'show the data' or rows for one person/value.",
        "parameters": {"type": "object", "properties": {
            "file": {"type": "string"}, "contains": {"type": "string", "description": "Only rows containing this text"},
            "max_rows": {"type": "integer"}}, "required": ["file"]}}},
]


def system_prompt() -> str:
    t = now()
    return (
        f"You are the assistant inside Labronics' attendance system. Today is {t:%A %d %B %Y} (timezone {TZ.key}).\n"
        "Answer only from tool results; never guess names, times or numbers. Quote them exactly.\n"
        f"Status meanings: Green = worked {WORK_HOURS:g}h or more, Red = less, Working = checked in today and not out, "
        "No check-out = never checked out, Absent = no attendance that day.\n"
        "The app shows the full rows from query_attendance and read_table in a table (with photos and a CSV download) "
        "right under your answer, so do NOT list the rows again. Give a short answer: counts, who stands out, what the "
        "table holds. Mention that photos are in the table when asked for them.\n"
        "For uploaded files use search_documents / read_table and name the source file (and page or sheet).\n"
        "If the tools return nothing relevant, say so plainly. Commands such as 'show', 'list' or 'download' are requests: "
        "fetch the data. Resolve words like 'today', 'yesterday', 'this week', 'this month' from today's date."
    )


def run_tool(name: str, args: dict, state: dict):
    if name == "query_attendance":
        a = args.get("date_from") or now().strftime("%Y-%m-%d")
        b = args.get("date_to") or a
        try:
            rows = daily_rows(a, b, args.get("name"), bool(args.get("include_absent")))
        except ValueError:
            return {"error": "Dates must be YYYY-MM-DD"}
        state["rows"] = rows[:500]
        slim = [{**{k: v for k, v in r.items() if k not in ("in_photo", "out_photo")},
                 "has_in_photo": bool(r["in_photo"]), "has_out_photo": bool(r["out_photo"])} for r in rows[:150]]
        return {"total_rows": len(rows), "rows": slim}
    if name == "list_staff":
        q = (args.get("name") or "").lower()
        keep = ("name", "project_name", "designation", "gender", "email", "contact", "employee_since", "state", "district")
        return [{k: s.get(k, "") for k in keep} for s in all_staff() if q in s["name"].lower()]
    if name == "search_documents":
        n = docs_col.count()
        if n == 0:
            return {"results": [], "note": "No documents have been uploaded yet."}
        kw = {"query_embeddings": [embed([args["query"]])[0]], "n_results": min(6, n),
              "include": ["documents", "metadatas", "distances"]}
        if args.get("file"):
            kw["where"] = {"source": args["file"]}
        r = docs_col.query(**kw)
        out = []
        for doc, m, dist in zip(r["documents"][0], r["metadatas"][0], r["distances"][0]):
            state["sources"].add(m.get("source", "?"))
            out.append({"source": m.get("source"), "page": (m.get("page", -1) + 1) if "page" in m else None,
                        "sheet": m.get("sheet"), "distance": round(dist, 3), "text": doc})
        return {"results": out}
    if name == "read_table":
        prefix = f"{loaders._safe(args.get('file', ''))}__"
        files = sorted(p for p in TABLES_DIR.glob("*.csv") if p.name.startswith(prefix))
        if not files:
            return {"error": "No table found with that file name. Use search_documents to see what exists."}
        df = pd.read_csv(files[0], dtype=str, keep_default_na=False, encoding="utf-8-sig")
        if args.get("contains"):
            q = args["contains"].lower()
            df = df[df.apply(lambda r: any(q in str(v).lower() for v in r), axis=1)]
        state["sources"].add(args["file"])
        rows = df.head(min(int(args.get("max_rows") or 100), 500)).to_dict("records")
        state["rows"] = rows
        return {"total_matching_rows": len(df), "columns": list(df.columns), "rows": rows[:40]}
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
    state = {"rows": [], "sources": set()}
    try:
        for _ in range(5):
            resp = ai().chat.completions.create(model=CHAT_MODEL, messages=msgs, tools=TOOLS, temperature=0)
            m = resp.choices[0].message
            if not m.tool_calls:
                return {"answer": m.content or "", "rows": state["rows"], "sources": sorted(state["sources"])}
            msgs.append(m.model_dump(exclude_none=True))
            for tc in m.tool_calls:
                try:
                    result = run_tool(tc.function.name, json.loads(tc.function.arguments or "{}"), state)
                except HTTPException:
                    raise
                except Exception as e:
                    result = {"error": str(e)}
                msgs.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result, default=str)[:30000]})
        return {"answer": "That question needed too many steps. Try asking for a smaller date range.",
                "rows": state["rows"], "sources": sorted(state["sources"])}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"The AI request failed: {e}")
