import { useEffect, useState } from "react";
import Camera from "../components/Camera.jsx";
import { loadModels, detect } from "../face.js";
import { api } from "../api.js";

const EMPTY = { name: "", project_name: "", designation: "", gender: "", email: "", contact: "", employee_since: "", state: "", district: "" };
const SAMPLES = 5;

export default function Register({ onExpired }) {
  const [form, setForm] = useState(EMPTY);
  const [video, setVideo] = useState(null);
  const [samples, setSamples] = useState([]);
  const [capturing, setCapturing] = useState(false);
  const [ready, setReady] = useState(false);
  const [msg, setMsg] = useState(null);
  const [staff, setStaff] = useState([]);
  const [pending, setPending] = useState([]);
  const [pid, setPid] = useState("");

  const fail = (e) => (e.status === 401 ? onExpired() : setMsg({ ok: false, text: e.message }));
  const refresh = () => {
    api.staff().then(setStaff).catch(fail);
    api.pending().then(setPending).catch(fail);
  };
  useEffect(() => {
    refresh();
    loadModels().then(() => setReady(true)).catch(fail);
  }, []);

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const importFile = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    try {
      const r = await api.importCsv(await f.text());
      setMsg({ ok: true, text: `Imported ${r.added} people${r.skipped ? `, skipped ${r.skipped} already listed` : ""}. Enroll each face below.` });
      refresh();
    } catch (ex) { fail(ex); }
  };

  const enroll = (p) => {
    const { pending_id, ...fields } = p;
    setForm({ ...EMPTY, ...fields });
    setPid(pending_id);
    setSamples([]);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const capture = async () => {
    if (!video) return;
    setCapturing(true);
    setMsg(null);
    setSamples([]);
    try {
      await loadModels();
    } catch (e) {
      setCapturing(false);
      return setMsg({ ok: false, text: e.message });
    }
    const got = [];
    let lastError = "";
    for (let tries = 0; got.length < SAMPLES && tries < 40; tries++) {
      try {
        const d = await detect(video);
        if (d) {
          got.push(Array.from(d.descriptor));
          setSamples([...got]);
        }
      } catch (e) {
        lastError = e?.message || String(e);
      }
      await new Promise((r) => setTimeout(r, 350));
    }
    setCapturing(false);
    if (got.length < SAMPLES) {
      setMsg({
        ok: false,
        text: lastError
          ? `Face detection failed: ${lastError}`
          : "Could not see a face clearly. Face the camera, move closer to the light and try again.",
      });
    }
  };

  const save = async (e) => {
    e.preventDefault();
    if (samples.length < SAMPLES) return setMsg({ ok: false, text: `Capture ${SAMPLES} face samples first.` });
    try {
      await api.addStaff({ ...form, descriptors: samples, pending_id: pid });
      setMsg({ ok: true, text: `${form.name} is registered.` });
      setForm(EMPTY);
      setPid("");
      setSamples([]);
      refresh();
    } catch (ex) { fail(ex); }
  };

  const remove = async (s) => {
    if (!confirm(`Remove ${s.name}? Their past attendance is kept.`)) return;
    try { await api.deleteStaff(s.staff_id); refresh(); } catch (ex) { fail(ex); }
  };

  return (
    <div className="register">
      <form className="panel" onSubmit={save}>
        <h2>Register staff</h2>
        <div className="grid">
          <label>Full name<input value={form.name} onChange={set("name")} required /></label>
          <label>Project<input value={form.project_name} onChange={set("project_name")} /></label>
          <label>Designation<input value={form.designation} onChange={set("designation")} /></label>
          <label>Gender
            <select value={form.gender} onChange={set("gender")}>
              <option value="">Select</option><option>Male</option><option>Female</option><option>Other</option>
            </select>
          </label>
          <label>Email<input type="email" value={form.email} onChange={set("email")} /></label>
          <label>Contact no.<input value={form.contact} onChange={set("contact")} /></label>
          <label>Employee since<input type="date" value={form.employee_since} onChange={set("employee_since")} /></label>
          <label>State<input value={form.state} onChange={set("state")} /></label>
          <label>District<input value={form.district} onChange={set("district")} /></label>
        </div>

        <div className="stage small"><Camera onReady={setVideo} /><div className="frame" /></div>
        <div className="row">
          <button type="button" onClick={capture} disabled={capturing || !video || !ready}>
            {!ready ? "Loading face models…" : capturing ? "Hold still…" : samples.length ? "Capture again" : "Capture face"}
          </button>
          <span className="muted">{samples.length}/{SAMPLES} samples</span>
        </div>
        {msg && <p className={msg.ok ? "ok" : "error"}>{msg.text}</p>}
        <button className="primary">Save staff</button>
      </form>

      <section className="panel">
        <div className="row">
          <h2 style={{ margin: 0, marginRight: "auto" }}>Waiting for a face ({pending.length})</h2>
          <label className="filebtn">Import CSV<input type="file" accept=".csv" onChange={importFile} hidden /></label>
        </div>
        {pending.length === 0 ? <p className="muted">Import registered_staff_full.csv to bring over your existing staff details.</p> : (
          <ul className="log">
            {pending.map((p) => (
              <li key={p.pending_id}>
                <span><strong>{p.name}</strong> <span className="muted">{p.designation}</span></span>
                <button type="button" onClick={() => enroll(p)}>Add face</button>
              </li>
            ))}
          </ul>
        )}
        <h2 style={{ marginTop: 24 }}>Registered staff ({staff.length})</h2>
        {staff.length === 0 ? <p className="muted">No one yet. Fill the form and capture a face to add the first person.</p> : (
          <ul className="log">
            {staff.map((s) => (
              <li key={s.staff_id}>
                <span><strong>{s.name}</strong> <span className="muted">{s.designation}</span></span>
                <button className="ghost danger" onClick={() => remove(s)}>Remove</button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
