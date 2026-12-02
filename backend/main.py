"""Labronics Attendance Tracker - FastAPI + ChromaDB backend.

ChromaDB collections
  staff       one vector per face sample (128-d), metadata = staff profile
  attendance  one record per login/logout (metadata holds time, place, stamped photo path)
  pending     imported profiles waiting for a face
  documents   chunks of files uploaded for the Ask assistant (see rag.py)
"""
import base64
import csv
import io
import math
import os
import secrets
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import rag
from core import (CAPTURE_DIR, CREDENTIALS, SECRET_KEY, THRESHOLD, WORK_HOURS, all_staff, att_col, hours_between, now,
                  pending_col, records_for, require_role, signer, staff_col)
from stamp import stamp_photo

app = FastAPI(title="Labronics Attendance")
app.include_router(rag.router)

for _role, (_u, _p) in CREDENTIALS.items():
    if _p.endswith("-change-me"):
        print(f"WARNING: the '{_role}' login is using the default password. Set {_role.upper()}_PASS.")

if SECRET_KEY.startswith("dev-only") or SECRET_KEY.startswith("change-me"):
    print("WARNING: SECRET_KEY is not set. Set a long random value.")
if not os.getenv("OPENAI_API_KEY"):
    print("NOTE: OPENAI_API_KEY is not set. Ask / file upload will be disabled.")

report_only = [Depends(require_role("report"))]
register_only = [Depends(require_role("register"))]


# ---------------- Schemas ----------------
class Login(BaseModel):
    username: str
    password: str
    role: str = "report"  # "report" (dashboard + reports + data) or "register"


class StaffIn(BaseModel):
    name: str
    project_name: str = ""
    designation: str = ""
    gender: str = ""
    email: str = ""
    contact: str = ""
    employee_since: str = ""
    state: str = ""
    district: str = ""
    descriptors: list[list[float]]
    pending_id: str = ""


class ImportIn(BaseModel):
    csv: str


class MarkIn(BaseModel):
    descriptor: list[float]
    kind: str  # "login" | "logout"
    lat: float = 0
    lon: float = 0
    city: str = ""
    state: str = ""
    snapshot: Optional[str] = None  # data:image/jpeg;base64,...


# ---------------- Helpers ----------------
def find_match(desc: list[float]):
    """Nearest registered face -> (metadata, distance) or (None, distance)."""
    if len(desc) != 128:
        raise HTTPException(400, "Invalid face data")
    if staff_col.count() == 0:
        return None, None
    r = staff_col.query(query_embeddings=[desc], n_results=1, include=["metadatas", "distances"])
    if not r["ids"][0]:
        return None, None
    dist = math.sqrt(max(r["distances"][0][0], 0))  # chroma l2 is squared
    return (r["metadatas"][0][0], dist) if dist < THRESHOLD else (None, dist)


def build_summary(day: str) -> list[dict]:
    by: dict[str, dict] = {}
    for r in records_for(day):
        by.setdefault(r["staff_id"], {})[r["kind"]] = r
    rows = []
    for s in all_staff():
        d = by.get(s["staff_id"], {})
        li, lo = d.get("login"), d.get("logout")
        hours = None
        if li and lo:
            hours = hours_between(li["timestamp"], lo["timestamp"])
            status = "Green" if hours >= WORK_HOURS else "Red"
        elif li:
            status = "Working"
        else:
            status = "Absent"
        rows.append({
            "staff_id": s["staff_id"], "name": s["name"],
            "project_name": s.get("project_name", ""), "designation": s.get("designation", ""),
            "check_in": li["timestamp"][11:19] if li else "",
            "check_out": lo["timestamp"][11:19] if lo else "",
            "hours": hours, "status": status,
            "city": (li or {}).get("city", ""), "state": (li or {}).get("state", ""),
            "in_image": (li or {}).get("image", ""), "out_image": (lo or {}).get("image", ""),
        })
    return rows


def build_report(month: str) -> dict:
    per: dict[str, dict] = {}
    for r in att_col.get(where={"month": month}, include=["metadatas"])["metadatas"]:
        per.setdefault(r["staff_id"], {}).setdefault(r["date"], {})[r["kind"]] = r
    daily: dict[str, int] = {}
    rows = []
    for s in all_staff():
        days = per.get(s["staff_id"], {})
        full = short = 0
        total = 0.0
        for d, k in days.items():
            daily[d] = daily.get(d, 0) + 1
            if "login" in k and "logout" in k:
                h = hours_between(k["login"]["timestamp"], k["logout"]["timestamp"])
                total += h
                if h >= WORK_HOURS:
                    full += 1
                else:
                    short += 1
        done = full + short
        rows.append({
            "name": s["name"], "project_name": s.get("project_name", ""),
            "days_present": len(days), "full_days": full, "short_days": short,
            "total_hours": round(total, 1), "avg_hours": round(total / done, 2) if done else None,
        })
    return {"month": month, "registered": len(rows), "staff": rows,
            "daily": [{"date": d, "present": n} for d, n in sorted(daily.items())]}


def csv_response(rows: list[dict], cols: list[str], filename: str):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={filename}"})


# ---------------- Routes ----------------
@app.get("/api/health")
def health():
    return {"ok": True, "staff_vectors": staff_col.count(), "attendance": att_col.count()}


@app.post("/api/login")
def login(b: Login):
    if b.role not in CREDENTIALS:
        raise HTTPException(400, "Unknown login type")
    user, pw = CREDENTIALS[b.role]
    ok = secrets.compare_digest(b.username.encode(), user.encode()) and secrets.compare_digest(b.password.encode(), pw.encode())
    if not ok:
        raise HTTPException(401, "Wrong ID or password")
    return {"token": signer.dumps({"role": b.role})}


# ---- registration (register login) ----
@app.get("/api/staff", dependencies=register_only)
def list_staff():
    return all_staff()


@app.post("/api/staff", dependencies=register_only)
def add_staff(s: StaffIn):
    if not s.name.strip():
        raise HTTPException(400, "Name is required")
    if not s.descriptors or any(len(d) != 128 for d in s.descriptors):
        raise HTTPException(400, "Capture at least one face sample")
    existing, _ = find_match(s.descriptors[0])
    if existing:
        raise HTTPException(409, f"This face is already registered as {existing['name']}")
    sid = uuid.uuid4().hex[:12]
    meta = s.model_dump(exclude={"descriptors", "pending_id"})
    meta.update(staff_id=sid, registered_at=now().isoformat(timespec="seconds"))
    n = len(s.descriptors)
    staff_col.add(ids=[f"{sid}:{i}" for i in range(n)], embeddings=s.descriptors,
                  metadatas=[meta] * n, documents=[s.name] * n)
    if s.pending_id:
        pending_col.delete(ids=[s.pending_id])
    return {"staff_id": sid}


@app.delete("/api/staff/{staff_id}", dependencies=register_only)
def delete_staff(staff_id: str):
    staff_col.delete(where={"staff_id": staff_id})
    return {"deleted": staff_id}


@app.post("/api/pending/import", dependencies=register_only)
def import_pending(b: ImportIn):
    reader = csv.DictReader(io.StringIO(b.csv.lstrip("\ufeff")))
    if not reader.fieldnames or "Staff Name" not in reader.fieldnames:
        raise HTTPException(400, "This file has no 'Staff Name' column")
    known = {s["name"].strip().lower() for s in all_staff()}
    known |= {m["name"].strip().lower() for m in pending_col.get(include=["metadatas"])["metadatas"]}
    added = skipped = 0
    for row in reader:
        name = (row.get("Staff Name") or "").strip()
        if not name:
            continue
        if name.lower() in known:
            skipped += 1
            continue
        since = (row.get("Employee Since (DD-MM-YYYY)") or "").strip()
        try:
            since = datetime.strptime(since, "%d-%m-%Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
        pid = uuid.uuid4().hex[:12]
        meta = {
            "pending_id": pid, "name": name,
            "project_name": (row.get("Project Name") or "").strip(),
            "designation": (row.get("Designation") or "").strip(),
            "gender": (row.get("Gender") or "").strip(),
            "email": (row.get("Email ID") or "").strip(),
            "contact": (row.get("Contact No") or "").strip(),
            "employee_since": since,
            "state": (row.get("State") or "").strip(),
            "district": (row.get("District") or "").strip(),
        }
        pending_col.add(ids=[pid], embeddings=[[0.0]], metadatas=[meta], documents=[name])
        known.add(name.lower())
        added += 1
    return {"added": added, "skipped": skipped}


@app.get("/api/pending", dependencies=register_only)
def list_pending():
    return sorted(pending_col.get(include=["metadatas"])["metadatas"], key=lambda m: m["name"].lower())


@app.delete("/api/pending/{pid}", dependencies=register_only)
def delete_pending(pid: str):
    pending_col.delete(ids=[pid])
    return {"deleted": pid}


# ---- check in / out (public kiosk) ----
@app.post("/api/attendance")
def mark(b: MarkIn):
    if b.kind not in ("login", "logout"):
        raise HTTPException(400, "kind must be login or logout")
    m, _ = find_match(b.descriptor)
    if not m:
        raise HTTPException(404, "Face not recognised. Ask an admin to register you.")

    t = now()
    day = t.strftime("%Y-%m-%d")
    done = {r["kind"]: r for r in records_for(day, m["staff_id"])}
    if b.kind == "login" and "login" in done:
        raise HTTPException(409, f"{m['name']} already checked in at {done['login']['timestamp'][11:19]}")
    if b.kind == "logout":
        if "login" not in done:
            raise HTTPException(409, f"{m['name']} has not checked in today")
        if "logout" in done:
            raise HTTPException(409, f"{m['name']} already checked out at {done['logout']['timestamp'][11:19]}")

    # Stamped proof photo: name, CHECK IN/OUT, date-time, place, lat/lon and a mini map
    image = ""
    if b.snapshot and b.snapshot.startswith("data:image"):
        try:
            raw = base64.b64decode(b.snapshot.split(",", 1)[1])
            if len(raw) < 3_000_000:
                try:
                    raw = stamp_photo(raw, name=m["name"], kind=b.kind, when=t, lat=b.lat, lon=b.lon,
                                      city=b.city, state=b.state)
                except Exception:
                    pass  # keep the plain photo if stamping fails
                fname = f"{m['staff_id']}_{t:%Y%m%d_%H%M%S}_{b.kind}_{uuid.uuid4().hex[:8]}.jpg"
                (CAPTURE_DIR / fname).write_bytes(raw)
                image = f"/captures/{fname}"
        except Exception:
            pass

    rec = {
        "staff_id": m["staff_id"], "name": m["name"], "project_name": m.get("project_name", ""),
        "designation": m.get("designation", ""), "kind": b.kind, "date": day, "month": day[:7],
        "day_num": int(day.replace("-", "")),
        "timestamp": t.isoformat(timespec="seconds"), "lat": b.lat, "lon": b.lon,
        "city": b.city, "state": b.state, "image": image,
    }
    att_col.add(ids=[uuid.uuid4().hex], embeddings=[[0.0]],
                documents=[f"{m['name']} {b.kind} {rec['timestamp']} {b.city} {b.state}"], metadatas=[rec])
    return {"name": m["name"], "designation": rec["designation"], "kind": b.kind,
            "time": rec["timestamp"][11:19], "image": image}


# ---- dashboard / reports (report login) ----
@app.get("/api/summary", dependencies=report_only)
def summary(date: Optional[str] = None):
    return build_summary(date or now().strftime("%Y-%m-%d"))


@app.get("/api/export", dependencies=report_only)
def export(date: Optional[str] = None):
    day = date or now().strftime("%Y-%m-%d")
    cols = ["name", "project_name", "designation", "check_in", "check_out", "hours", "status", "city", "state"]
    return csv_response(build_summary(day), cols, f"attendance_{day}.csv")


@app.get("/api/report", dependencies=report_only)
def report(month: Optional[str] = None):
    return build_report(month or now().strftime("%Y-%m"))


@app.get("/api/report/export", dependencies=report_only)
def report_export(month: Optional[str] = None):
    m = month or now().strftime("%Y-%m")
    cols = ["name", "project_name", "days_present", "full_days", "short_days", "total_hours", "avg_hours"]
    return csv_response(build_report(m)["staff"], cols, f"monthly_report_{m}.csv")


# ---------------- Static files (stamped photos + built React app) ----------------
app.mount("/captures", StaticFiles(directory=CAPTURE_DIR), name="captures")
STATIC = Path(__file__).parent / "static"
if STATIC.exists():
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="web")
