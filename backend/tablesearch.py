"""Case-insensitive search inside the cleaned copies of uploaded CSV/Excel tables.
Used by the Ask assistant so 'show the data of venna' finds the row even when the
semantic (vector) search would miss a name in a table."""
import difflib
import re
from pathlib import Path

import pandas as pd

import loaders


def list_tables(directory: str, file: str | None = None):
    q = loaders._safe(file).lower() if file else ""
    out = []
    for p in sorted(Path(directory).glob("*.csv")):
        source, _, sheet = p.stem.partition("__")
        if q and q not in source.lower():
            continue
        out.append((p, source, sheet))
    return out


def _close(df: pd.DataFrame, term: str, n: int = 5) -> list[str]:
    vals: dict[str, str] = {}
    for c in df.columns:
        for v in df[c].unique()[:2000]:
            s = str(v).strip()
            if 2 <= len(s) <= 60 and not re.fullmatch(r"[\d.,\- ]+", s):
                vals.setdefault(s.lower(), s)
    words: dict[str, str] = {}
    for low, orig in vals.items():
        for w in re.split(r"\W+", low):
            if len(w) >= 3:
                words.setdefault(w, orig)
    hits = difflib.get_close_matches(term, list(vals) + list(words), n=n, cutoff=0.6)
    return [vals.get(h) or words.get(h) for h in hits]


def search_tables(directory: str, file: str | None, contains: str | None, max_rows: int = 100,
                  names: dict | None = None) -> dict:
    names = names or {}
    terms = [t for t in re.split(r"\s+", (contains or "").lower().strip()) if t]
    tables = list_tables(directory, file)
    multi = len(tables) > 1
    rows, refs, searched, suggestions, note = [], [], [], [], ""
    total = 0
    for p, source, sheet in tables:
        df = pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        name = names.get(source, source)
        searched.append(f"{name} / {sheet}")
        if terms and len(df.columns):
            txt = df.astype(str).agg(" ".join, axis=1).str.lower()
            sel = df[txt.map(lambda t: all(x in t for x in terms))]
            if sel.empty and len(terms) > 1:
                sel = df[txt.map(lambda t: any(x in t for x in terms))]
                if not sel.empty:
                    note = "No row contained all the words, so these rows match some of them."
        else:
            sel = df
        if sel.empty:
            refs.append({"kind": "table", "file": name, "where": f"Sheet {sheet}",
                         "snippet": f"Searched {len(df)} rows for '{contains}': no row matched."})
            if terms:
                suggestions += _close(df, terms[0])
            continue
        total += len(sel)
        recs = sel.head(max_rows).to_dict("records")
        if multi:
            recs = [{"source_file": name, "sheet": sheet, **r} for r in recs]
        rows += recs
        nums = ", ".join(str(i + 1) for i in sel.index[:12]) + ("…" if len(sel) > 12 else "")
        snippet = "\n".join(" | ".join(f"{c}: {v}" for c, v in r.items() if v != "") for r in sel.head(3).to_dict("records"))
        refs.append({"kind": "table", "file": name, "where": f"Sheet {sheet} · Rows {nums}", "snippet": snippet[:700]})
    return {
        "rows": rows[:500], "refs": refs, "total_matching": total, "searched": searched, "note": note,
        "did_you_mean": list(dict.fromkeys(s for s in suggestions if s))[:6],
        "columns": list(rows[0].keys()) if rows else [],
    }
