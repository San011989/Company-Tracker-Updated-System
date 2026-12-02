"""Shared config, ChromaDB collections, role-based auth and attendance helpers."""
import os
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import chromadb
from fastapi import Header, HTTPException
from dotenv import load_dotenv
from itsdangerous import BadSignature, URLSafeTimedSerializer

# Local run: settings come from the .env file (project root, or backend/).
# Cloud (Render, EC2...): real environment variables are used and always win over .env.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
load_dotenv()

# ---------------- Config (environment variables) ----------------
DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
CAPTURE_DIR = DATA_DIR / "captures"   # stamped check-in / check-out photos
UPLOAD_DIR = DATA_DIR / "uploads"     # original files the admin uploads
TABLES_DIR = DATA_DIR / "tables"      # cleaned copies of uploaded CSV/Excel
for _p in (CAPTURE_DIR, UPLOAD_DIR, TABLES_DIR):
    _p.mkdir(parents=True, exist_ok=True)

# Two separate logins:
#   report   -> Dashboard, Monthly report, Data & Ask
#   register -> Register staff
CREDENTIALS = {
    "report": (os.getenv("REPORT_USER", "report"), os.getenv("REPORT_PASS", "report-change-me")),
    "register": (os.getenv("REGISTER_USER", "register"), os.getenv("REGISTER_PASS", "register-change-me")),
}
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-secret")
THRESHOLD = float(os.getenv("MATCH_THRESHOLD", "0.5"))  # face distance, lower = stricter
WORK_HOURS = float(os.getenv("WORK_HOURS", "8"))
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Kolkata"))

# ---------------- ChromaDB ----------------
chroma = chromadb.PersistentClient(path=str(DATA_DIR / "chroma"))
staff_col = chroma.get_or_create_collection("staff", metadata={"hnsw:space": "l2"}, embedding_function=None)
att_col = chroma.get_or_create_collection("attendance", embedding_function=None)
pending_col = chroma.get_or_create_collection("pending", embedding_function=None)
docs_col = chroma.get_or_create_collection("documents", metadata={"hnsw:space": "cosine"}, embedding_function=None)

signer = URLSafeTimedSerializer(SECRET_KEY)


# ---------------- Auth ----------------
def now() -> datetime:
    return datetime.now(TZ)


def require_role(role: str):
    def dep(authorization: Optional[str] = Header(None)):
        token = (authorization or "").removeprefix("Bearer ").strip()
        try:
            data = signer.loads(token, max_age=12 * 3600)
        except BadSignature:
            raise HTTPException(401, "Please sign in")
        if not isinstance(data, dict) or data.get("role") != role:
            raise HTTPException(401, "Please sign in")
    return dep


# ---------------- Attendance helpers ----------------
def all_staff() -> list[dict]:
    seen: dict[str, dict] = {}
    for m in staff_col.get(include=["metadatas"])["metadatas"]:
        seen.setdefault(m["staff_id"], m)
    return sorted(seen.values(), key=lambda m: m["name"].lower())


def records_for(day: str, staff_id: Optional[str] = None) -> list[dict]:
    where = {"date": day}
    if staff_id:
        where = {"$and": [{"date": day}, {"staff_id": staff_id}]}
    return att_col.get(where=where, include=["metadatas"])["metadatas"]


def hours_between(login_ts: str, logout_ts: str) -> float:
    return round((datetime.fromisoformat(logout_ts) - datetime.fromisoformat(login_ts)).total_seconds() / 3600, 2)


def daily_rows(date_from: str, date_to: str, name: Optional[str] = None, include_absent: bool = False) -> list[dict]:
    """One row per person per day between two YYYY-MM-DD dates (inclusive)."""
    a = int(datetime.strptime(date_from, "%Y-%m-%d").strftime("%Y%m%d"))
    b = int(datetime.strptime(date_to, "%Y-%m-%d").strftime("%Y%m%d"))
    where = {"$and": [{"day_num": {"$gte": a}}, {"day_num": {"$lte": b}}]}
    recs = att_col.get(where=where, include=["metadatas"])["metadatas"]
    per: dict[tuple, dict] = {}
    for r in recs:
        per.setdefault((r["staff_id"], r["date"]), {})[r["kind"]] = r
    today = now().strftime("%Y-%m-%d")
    q = (name or "").strip().lower()
    rows = []
    for (sid, d), k in per.items():
        li, lo = k.get("login"), k.get("logout")
        base = li or lo
        if q and q not in base["name"].lower():
            continue
        hours = None
        if li and lo:
            hours = hours_between(li["timestamp"], lo["timestamp"])
            status = "Green" if hours >= WORK_HOURS else "Red"
        elif li:
            status = "Working" if d == today else "No check-out"
        else:
            status = "No check-in"
        rows.append({
            "date": d, "name": base["name"], "project_name": base.get("project_name", ""),
            "designation": base.get("designation", ""),
            "check_in": li["timestamp"][11:19] if li else "", "check_out": lo["timestamp"][11:19] if lo else "",
            "hours": hours, "status": status,
            "city": base.get("city", ""), "state": base.get("state", ""),
            "lat": base.get("lat", 0), "lon": base.get("lon", 0),
            "in_photo": (li or {}).get("image", ""), "out_photo": (lo or {}).get("image", ""),
        })
    if include_absent and date_from == date_to:
        present = {sid for (sid, _d) in per}
        for s in all_staff():
            if s["staff_id"] not in present and (not q or q in s["name"].lower()):
                rows.append({
                    "date": date_from, "name": s["name"], "project_name": s.get("project_name", ""),
                    "designation": s.get("designation", ""), "check_in": "", "check_out": "", "hours": None,
                    "status": "Absent", "city": "", "state": "", "lat": 0, "lon": 0, "in_photo": "", "out_photo": "",
                })
    rows.sort(key=lambda r: (r["date"], r["name"].lower()))
    return rows
