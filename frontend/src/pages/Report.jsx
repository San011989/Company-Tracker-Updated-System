import { useEffect, useState } from "react";
import { api } from "../api.js";

const thisMonth = () => new Date().toLocaleDateString("en-CA").slice(0, 7);
const monthName = (m) => new Date(`${m}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
const niceStep = (max, n = 4) => Math.max(1, Math.ceil(max / n));
const PALETTE = ["#14274e", "#f2a31b", "#3b82a6", "#7a5cc2", "#1d7f55", "#b93a34", "#9aa6bf"];

/* 1. Staff present on each day of the month (vertical bars) */
function DailyChart({ month, daily, registered }) {
  const [yr, mo] = month.split("-").map(Number);
  const days = new Date(yr, mo, 0).getDate();
  const byDay = Object.fromEntries(daily.map((d) => [Number(d.date.slice(8)), d.present]));
  const maxVal = Math.max(registered, ...daily.map((d) => d.present), 1);
  const step = niceStep(maxVal);
  const top = Math.ceil(maxVal / step) * step;
  const W = 760, H = 290, L = 56, R = 12, T = 18, B = 62;
  const pw = W - L - R, ph = H - T - B, bw = pw / days;
  const ticks = [];
  for (let v = 0; v <= top; v += step) ticks.push(v);
  const every = days > 16 ? 2 : 1;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Staff present on each day of ${monthName(month)}`}>
      {ticks.map((v) => {
        const gy = T + ph - (ph * v) / top;
        return <g key={v}><line x1={L} x2={W - R} y1={gy} y2={gy} className="grid" /><text x={L - 8} y={gy + 4} textAnchor="end">{v}</text></g>;
      })}
      <line x1={L} x2={L} y1={T} y2={T + ph} className="axis" />
      <line x1={L} x2={W - R} y1={T + ph} y2={T + ph} className="axis" />
      {Array.from({ length: days }, (_, i) => i + 1).map((d) => {
        const v = byDay[d] || 0;
        const h = (ph * v) / top;
        const w = Math.min(bw * 0.62, 40);
        const x = L + (d - 1) * bw + (bw - w) / 2;
        return (
          <g key={d}>
            {v > 0 && <rect x={x} y={T + ph - h} width={w} height={h} rx="3" fill="#14274e"><title>{`${d} ${monthName(month)}: ${v} present`}</title></rect>}
            {v > 0 && <text x={x + w / 2} y={T + ph - h - 5} textAnchor="middle" className="val">{v}</text>}
            {(d - 1) % every === 0 && <text x={L + (d - 1) * bw + bw / 2} y={T + ph + 16} textAnchor="middle">{d}</text>}
          </g>
        );
      })}
      <text x={L + pw / 2} y={H - 10} textAnchor="middle" className="axis-title">Day of month ({monthName(month)})</text>
      <text transform={`translate(14 ${T + ph / 2}) rotate(-90)`} textAnchor="middle" className="axis-title">Staff present (people)</text>
    </svg>
  );
}

/* 2 + 3. Donut with a legend */
function Donut({ slices, unit, label }) {
  const total = slices.reduce((a, s) => a + s.value, 0);
  const R = 70, C = 2 * Math.PI * R;
  let used = 0;
  return (
    <div className="donut">
      <svg viewBox="0 0 200 200" role="img" aria-label={label}>
        <circle cx="100" cy="100" r={R} fill="none" stroke="#eceff5" strokeWidth="28" />
        {total > 0 && slices.filter((s) => s.value > 0).map((s) => {
          const len = (C * s.value) / total;
          const el = (
            <circle key={s.name} cx="100" cy="100" r={R} fill="none" stroke={s.color} strokeWidth="28"
              strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-used} transform="rotate(-90 100 100)">
              <title>{`${s.name}: ${s.value}`}</title>
            </circle>
          );
          used += len;
          return el;
        })}
        <text x="100" y="102" textAnchor="middle" className="big">{total}</text>
        <text x="100" y="122" textAnchor="middle">{unit}</text>
      </svg>
      <ul className="legend">
        {slices.map((s) => (
          <li key={s.name}>
            <i style={{ background: s.color }} />
            <span>{s.name}</span>
            <b>{s.value}{total ? ` (${Math.round((s.value / total) * 100)}%)` : ""}</b>
          </li>
        ))}
      </ul>
    </div>
  );
}

/* 4. Total hours worked per person (horizontal bars) */
function HoursChart({ staff }) {
  const rows = [...staff].sort((a, b) => b.total_hours - a.total_hours).slice(0, 15);
  const max = Math.max(...rows.map((r) => r.total_hours), 0);
  if (max === 0) return <p className="muted">Hours appear here once people have checked in and out.</p>;
  const step = niceStep(max, 5);
  const top = Math.ceil(max / step) * step;
  const W = 760, rowH = 30, L = 160, R = 56, T = 10, B = 58;
  const H = T + rowH * rows.length + B;
  const pw = W - L - R;
  const ticks = [];
  for (let v = 0; v <= top; v += step) ticks.push(v);
  const short = (s) => (s.length > 22 ? s.slice(0, 21) + "…" : s);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Total hours worked by each person">
      {ticks.map((v) => {
        const gx = L + (pw * v) / top;
        return <g key={v}><line x1={gx} x2={gx} y1={T} y2={T + rowH * rows.length} className="grid" /><text x={gx} y={T + rowH * rows.length + 16} textAnchor="middle">{v}</text></g>;
      })}
      <line x1={L} x2={L} y1={T} y2={T + rowH * rows.length} className="axis" />
      {rows.map((r, i) => {
        const w = (pw * r.total_hours) / top;
        const cy = T + i * rowH;
        return (
          <g key={r.name}>
            <text x={L - 8} y={cy + rowH / 2 + 4} textAnchor="end" className="name">{short(r.name)}</text>
            <rect x={L} y={cy + 5} width={Math.max(w, 1)} height={rowH - 10} rx="3" fill="#f2a31b"><title>{`${r.name}: ${r.total_hours} h`}</title></rect>
            <text x={L + w + 6} y={cy + rowH / 2 + 4} className="val">{r.total_hours} h</text>
          </g>
        );
      })}
      <text x={L + pw / 2} y={H - 10} textAnchor="middle" className="axis-title">Total hours worked (completed days)</text>
      <text transform={`translate(12 ${T + (rowH * rows.length) / 2}) rotate(-90)`} textAnchor="middle" className="axis-title">Staff</text>
    </svg>
  );
}

export default function Report({ onExpired }) {
  const [month, setMonth] = useState(thisMonth());
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    setErr("");
    api.report(month).then(setData).catch((e) => (e.status === 401 ? onExpired() : setErr(e.message)));
  }, [month]);

  let outcome = [], byProject = [];
  if (data) {
    const sum = (f) => data.staff.reduce((a, s) => a + f(s), 0);
    outcome = [
      { name: "Full day (8h+)", value: sum((s) => s.full_days), color: "#1d7f55" },
      { name: "Short day", value: sum((s) => s.short_days), color: "#b93a34" },
      { name: "No check-out", value: sum((s) => Math.max(0, s.days_present - s.full_days - s.short_days)), color: "#f2a31b" },
    ];
    const proj = {};
    data.staff.forEach((s) => { const k = s.project_name || "No project"; proj[k] = (proj[k] || 0) + s.days_present; });
    byProject = Object.entries(proj).map(([name, value], i) => ({ name, value, color: PALETTE[i % PALETTE.length] }));
  }

  return (
    <div>
      <div className="bar">
        <h2>Monthly report</h2>
        <input type="month" value={month} max={thisMonth()} onChange={(e) => e.target.value && setMonth(e.target.value)} />
        <button onClick={() => api.exportReport(month).catch((e) => setErr(e.message))}>Download CSV</button>
      </div>
      {err && <p className="error">{err}</p>}
      {data && (data.daily.length === 0 ? (
        <p className="panel muted">No attendance recorded in {monthName(month)}.</p>
      ) : (
        <>
          <div className="chart">
            <h3>Staff present per day</h3>
            <DailyChart month={month} daily={data.daily} registered={data.registered} />
          </div>

          <div className="chartgrid">
            <div className="chart">
              <h3>How the days ended</h3>
              <Donut slices={outcome} unit="days present" label="Share of full days, short days and days without check-out" />
            </div>
            <div className="chart">
              <h3>Days present by project</h3>
              <Donut slices={byProject} unit="days present" label="Days present for each project" />
            </div>
          </div>

          <div className="chart">
            <h3>Hours worked per person</h3>
            <HoursChart staff={data.staff} />
          </div>

          <div className="tablewrap">
            <table>
              <thead><tr><th>Name</th><th>Project</th><th>Days present</th><th>Full days (8h+)</th><th>Short days</th><th>Total hours</th><th>Avg hours</th></tr></thead>
              <tbody>
                {data.staff.map((s) => (
                  <tr key={s.name}>
                    <td><strong>{s.name}</strong></td><td>{s.project_name}</td><td>{s.days_present}</td>
                    <td>{s.full_days}</td><td>{s.short_days}</td><td>{s.total_hours}</td><td>{s.avg_hours ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ))}
    </div>
  );
}
