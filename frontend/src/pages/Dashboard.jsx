import { useEffect, useState } from "react";
import { api } from "../api.js";

const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD
const LABEL = { Green: "Full day", Red: "Short day", Working: "Working", Absent: "Absent" };

export default function Dashboard({ onExpired }) {
  const [date, setDate] = useState(today());
  const [rows, setRows] = useState([]);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    let off = false;
    const load = () =>
      api.summary(date).then((r) => !off && (setRows(r), setErr(""))).catch((e) => (e.status === 401 ? onExpired() : setErr(e.message)));
    load();
    const t = setInterval(load, 30000);
    return () => { off = true; clearInterval(t); };
  }, [date]);

  const count = (s) => rows.filter((r) => r.status === s).length;
  const shown = rows.filter((r) => r.name.toLowerCase().includes(q.toLowerCase()));

  return (
    <div>
      <div className="bar">
        <h2>Attendance</h2>
        <input type="date" value={date} max={today()} onChange={(e) => setDate(e.target.value)} />
        <input placeholder="Search name" value={q} onChange={(e) => setQ(e.target.value)} />
        <button onClick={() => api.exportCsv(date).catch((e) => setErr(e.message))}>Download CSV</button>
      </div>
      {err && <p className="error">{err}</p>}

      <div className="stats">
        <div><b>{rows.length}</b>Registered</div>
        <div><b>{rows.length - count("Absent")}</b>Present</div>
        <div className="g"><b>{count("Green")}</b>Full day (8h+)</div>
        <div className="r"><b>{count("Red")}</b>Short day</div>
        <div><b>{count("Working")}</b>Still working</div>
        <div><b>{count("Absent")}</b>Absent</div>
      </div>

      {rows.length > 0 && (
        <div className="stack" role="img" aria-label="Share of staff by status">
          {["Green", "Red", "Working", "Absent"].map((s) => count(s) > 0 && (
            <span key={s} className={s} style={{ flex: count(s) }} title={`${LABEL[s]}: ${count(s)}`}>{LABEL[s]}</span>
          ))}
        </div>
      )}

      {rows.length === 0 ? (
        <p className="panel muted">No staff registered yet. Open Register staff to add the first person.</p>
      ) : (
        <div className="tablewrap">
          <table>
            <thead>
              <tr><th>Name</th><th>Project</th><th>Check in</th><th>Check out</th><th>Hours</th><th>Status</th><th>Place</th></tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.staff_id}>
                  <td><strong>{r.name}</strong><br /><span className="muted">{r.designation}</span></td>
                  <td>{r.project_name}</td>
                  <td>{r.in_image ? <a href={r.in_image} target="_blank" rel="noreferrer">{r.check_in}</a> : r.check_in || "–"}</td>
                  <td>{r.out_image ? <a href={r.out_image} target="_blank" rel="noreferrer">{r.check_out}</a> : r.check_out || "–"}</td>
                  <td>{r.hours ?? "–"}</td>
                  <td><span className={`chip ${r.status}`}>{LABEL[r.status]}</span></td>
                  <td>{[r.city, r.state].filter(Boolean).join(", ") || "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
