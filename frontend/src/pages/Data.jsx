import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

const today = () => new Date().toLocaleDateString("en-CA");
const PHOTO = ["in_photo", "out_photo"];
const SUGGEST = [
  "Who is absent today?",
  "Show attendance for this week",
  "Who worked less than 8 hours this month?",
  "Summarize the uploaded files",
];

const columnsOf = (rows) => [...new Set(rows.flatMap((r) => Object.keys(r)))];
const ICON = { document: "📄", table: "📊", attendance: "🗓️", staff: "👥" };

function toCsv(rows) {
  const cols = columnsOf(rows);
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const full = (c, v) => (PHOTO.includes(c) && v ? location.origin + v : v);
  return "\ufeff" + [cols.map(esc).join(","), ...rows.map((r) => cols.map((c) => esc(full(c, r[c]))).join(","))].join("\n");
}

function References({ refs, onDownload }) {
  if (!refs?.length) return null;
  return (
    <div className="refs">
      <strong>References</strong>
      {refs.map((r, i) => (
        <details key={i} className="ref" open>
          <summary>
            <span>{ICON[r.kind] || "📄"} <b>{r.file}</b></span>
            {r.where && <span className="muted"> · {r.where}</span>}
          </summary>
          {r.snippet && <pre>{r.snippet}</pre>}
          {(r.kind === "document" || r.kind === "table") && (
            <button type="button" className="ghost" onClick={() => onDownload(r.file)}>Download this file</button>
          )}
        </details>
      ))}
    </div>
  );
}

function RowsTable({ rows }) {
  if (!rows?.length) return null;
  const cols = columnsOf(rows);
  const save = () => {
    const url = URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv" }));
    Object.assign(document.createElement("a"), { href: url, download: "result.csv" }).click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="rows">
      <div className="row">
        <span className="muted">{rows.length} rows{rows.length > 100 ? " (first 100 shown)" : ""}</span>
        <button onClick={save}>Download CSV</button>
      </div>
      <div className="tablewrap">
        <table>
          <thead><tr>{cols.map((c) => <th key={c}>{c.replace(/_/g, " ")}</th>)}</tr></thead>
          <tbody>
            {rows.slice(0, 100).map((r, i) => (
              <tr key={i}>
                {cols.map((c) => (
                  <td key={c}>
                    {PHOTO.includes(c) ? (r[c] ? <a href={r[c]} target="_blank" rel="noreferrer"><img className="thumb" src={r[c]} alt="" /></a> : "–") : String(r[c] ?? "")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function Data({ onExpired }) {
  const [msgs, setMsgs] = useState([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [files, setFiles] = useState([]);
  const [note, setNote] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [range, setRange] = useState({ date_from: today(), date_to: today(), name: "" });
  const picker = useRef(null);
  const end = useRef(null);

  const fail = (e) => (e.status === 401 ? onExpired() : setNote({ ok: false, text: e.message }));
  const refresh = () => api.files().then(setFiles).catch(fail);
  useEffect(() => { refresh(); }, []);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  const send = async (text) => {
    const question = (text ?? q).trim();
    if (!question || busy) return;
    const history = msgs.map(({ role, content }) => ({ role, content }));
    setMsgs((m) => [...m, { role: "user", content: question }]);
    setQ("");
    setBusy(true);
    try {
      const r = await api.ask(question, history);
      setMsgs((m) => [...m, { role: "assistant", content: r.answer, rows: r.rows, references: r.references }]);
    } catch (e) {
      if (e.status === 401) return onExpired();
      setMsgs((m) => [...m, { role: "assistant", content: e.message, error: true }]);
    }
    setBusy(false);
  };

  const upload = async () => {
    const list = picker.current.files;
    if (!list.length) return setNote({ ok: false, text: "Choose one or more files first." });
    setUploading(true);
    setNote(null);
    try {
      const res = await api.upload(list);
      const bad = res.filter((r) => r.error);
      setNote(bad.length
        ? { ok: false, text: bad.map((r) => `${r.name}: ${r.error}`).join(" ") }
        : { ok: true, text: `Added ${res.length} file${res.length > 1 ? "s" : ""}. You can ask about them now.` });
      picker.current.value = "";
      refresh();
    } catch (e) { fail(e); }
    setUploading(false);
  };

  const remove = async (name) => {
    if (!confirm(`Delete ${name} and everything indexed from it?`)) return;
    try { await api.deleteFile(name); refresh(); } catch (e) { fail(e); }
  };

  const setR = (k) => (e) => setRange({ ...range, [k]: e.target.value });
  const run = (fn) => fn().catch(fail);

  return (
    <div className="data">
      <section className="panel ask">
        <h2>Ask</h2>
        <p className="muted">Ask about attendance (who, when, hours, place, photos) or about the files you uploaded.</p>
        <div className="chat">
          {msgs.length === 0 && (
            <div className="chips">{SUGGEST.map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}</div>
          )}
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.role} ${m.error ? "bad" : ""}`}>
              <div className="bubble">{m.content}</div>
              <RowsTable rows={m.rows} />
              <References refs={m.references} onDownload={(name) => run(() => api.downloadFile(name))} />
            </div>
          ))}
          {busy && <div className="msg assistant"><div className="bubble muted">Looking it up…</div></div>}
          <div ref={end} />
        </div>
        <div className="row">
          <input className="grow" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. Show Punit's check-in photos this week"
            onKeyDown={(e) => e.key === "Enter" && send()} />
          <button className="primary" style={{ marginTop: 0 }} onClick={() => send()} disabled={busy}>Ask</button>
        </div>
      </section>

      <div className="side">
        <section className="panel">
          <h2>Upload files</h2>
          <p className="muted">PDF, CSV, Excel, TXT or MD. Re-uploading a file replaces it.</p>
          <input ref={picker} type="file" multiple accept=".pdf,.csv,.xlsx,.xls,.txt,.md" />
          <button className="primary" onClick={upload} disabled={uploading}>{uploading ? "Reading files…" : "Upload and index"}</button>
          {note && <p className={note.ok ? "ok" : "error"}>{note.text}</p>}
          {files.length === 0 ? <p className="muted">No files yet.</p> : (
            <ul className="log">
              {files.map((f) => (
                <li key={f.name}>
                  <span><strong>{f.name}</strong><br /><span className="muted">{f.chunks} parts{f.size_kb ? ` · ${f.size_kb} KB` : ""}</span></span>
                  <span>
                    {f.size_kb != null && <button className="ghost" onClick={() => run(() => api.downloadFile(f.name))}>Download</button>}
                    <button className="ghost danger" onClick={() => remove(f.name)}>Delete</button>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="panel">
          <h2>Export attendance</h2>
          <div className="grid">
            <label>From<input type="date" value={range.date_from} onChange={setR("date_from")} /></label>
            <label>To<input type="date" value={range.date_to} onChange={setR("date_to")} /></label>
          </div>
          <label>Person (optional)<input value={range.name} onChange={setR("name")} placeholder="Part of a name" /></label>
          <div className="row" style={{ flexWrap: "wrap" }}>
            <button onClick={() => run(() => api.exportData(range, "csv"))}>CSV</button>
            <button onClick={() => run(() => api.exportData(range, "xlsx"))}>Excel</button>
            <button onClick={() => run(() => api.exportPhotos(range))}>Photos (zip)</button>
          </div>
        </section>
      </div>
    </div>
  );
}
