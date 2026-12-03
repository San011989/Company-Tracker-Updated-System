"""Case-insensitive search inside the cleaned copies of uploaded CSV/Excel tables.
Used by the Ask assistant so 'show the data of venna' finds the row even when the
semantic (vector) search would miss a name in a table.

If nothing matches exactly, the closest spelling found in the tables (e.g. 'Vennela'
for 'venna') is searched automatically and the result carries a note saying so."""
import difflib
import re
from pathlib import Path

import pandas as pd

import loaders

# Filler words people type around a name ("show the data of venna"). They are ignored
# so they cannot make every row match.
STOPWORDS = {"a", "an", "the", "of", "for", "about", "me", "my", "show", "tell", "give", "get", "find",
             "data", "details", "detail", "info", "information", "record", "records", "row", "rows", "is", "are"}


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
    for c in list(df.columns)[1:]:          # people are often the COLUMN headers
        vals.setdefault(str(c).lower(), str(c))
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


def _row_text(df: pd.DataFrame) -> pd.Series:
    return df.astype(str).agg(" ".join, axis=1).str.lower()


def _column_hit(df: pd.DataFrame, terms: list[str]):
    """Sheets laid out with one PERSON PER COLUMN (names in the header row, items down the side)
    never match a row search. Return the label column + the matching person column(s),
    keeping only rows where that person has a value."""
    if len(df.columns) < 2:
        return None, []
    cols = [c for c in df.columns[1:] if all(t in str(c).lower() for t in terms)]
    if not cols:
        return None, []
    sub = df[[df.columns[0], *cols]]
    keep = sub[cols].apply(lambda col: ~col.str.strip().isin(["", "-"])).any(axis=1)
    return sub[keep], cols


def _add_hit(sel: pd.DataFrame, name: str, sheet: str, multi: bool, max_rows: int, rows: list, refs: list):
    recs = sel.head(max_rows).to_dict("records")
    if multi:
        recs = [{"source_file": name, "sheet": sheet, **r} for r in recs]
    rows += recs
    nums = ", ".join(str(i + 1) for i in sel.index[:12]) + ("…" if len(sel) > 12 else "")
    snippet = "\n".join(" | ".join(f"{c}: {v}" for c, v in r.items() if v != "")
                        for r in sel.head(3).to_dict("records"))
    refs.append({"kind": "table", "file": name, "where": f"Sheet {sheet} · Rows {nums}", "snippet": snippet[:700]})


def search_tables(directory: str, file: str | None, contains: str | None, max_rows: int = 100,
                  names: dict | None = None) -> dict:
    names = names or {}
    words = [t for t in re.split(r"\s+", (contains or "").lower().strip()) if t]
    terms = [t for t in words if t not in STOPWORDS]   # only filler words -> empty -> show the table
    tables = list_tables(directory, file)
    multi = len(tables) > 1
    rows, refs, searched, suggestions, note = [], [], [], [], ""
    total = 0
    frames = {}
    for p, source, sheet in tables:
        df = pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        frames[(source, sheet)] = df
        name = names.get(source, source)
        searched.append(f"{name} / {sheet}")
        cols = []
        if terms and len(df.columns):
            txt = _row_text(df)
            sel = df[txt.map(lambda t: all(x in t for x in terms))]
            if sel.empty and len(terms) > 1:
                sel = df[txt.map(lambda t: any(x in t for x in terms))]
                if not sel.empty:
                    note = "No row contained all the words, so these rows match some of them."
        else:
            sel = df
        if terms:
            col_sel, cols = _column_hit(df, terms)
            if col_sel is not None and not col_sel.empty:
                total += len(col_sel)
                _add_hit(col_sel, name, sheet, multi, max_rows, rows, refs)
                note = (f"'{contains}' is a COLUMN header in this sheet (one column per person, items listed "
                        f"down the side): {', '.join(cols)}. Rows are that person's values; '-' means no score.")
        if sel.empty:
            if not (terms and cols):
                refs.append({"kind": "table", "file": name, "where": f"Sheet {sheet}",
                             "snippet": f"Searched {len(df)} rows for '{contains}': no row matched."})
            if not (terms and cols):
                for t in terms:
                    suggestions += _close(df, t)
            continue
        total += len(sel)
        _add_hit(sel, name, sheet, multi, max_rows, rows, refs)

    # Nothing matched: search the closest spellings found in the tables.
    did_you_mean = list(dict.fromkeys(s for s in suggestions if s))[:6]
    if not total and terms and did_you_mean:
        guesses = [did_you_mean[0].lower()]   # best single guess
        for (source, sheet), df in frames.items():
            if not len(df.columns):
                continue
            sel = df[_row_text(df).map(lambda t: any(g in t for g in guesses))]
            if not sel.empty:
                total += len(sel)
                _add_hit(sel, names.get(source, source), sheet, multi, max_rows, rows, refs)
            for g in guesses:
                col_sel, _c = _column_hit(df, [g])
                if col_sel is not None and not col_sel.empty:
                    total += len(col_sel)
                    _add_hit(col_sel, names.get(source, source), sheet, multi, max_rows, rows, refs)
        if rows:
            note = (f"No exact match for '{contains}'. These rows are the closest match "
                    f"({did_you_mean[0]}). Tell the user it was not an exact match.")

    return {
        "rows": rows[:500], "refs": refs, "total_matching": total, "searched": searched, "note": note,
        "did_you_mean": did_you_mean,
        "columns": list(rows[0].keys()) if rows else [],
    }