const BASE = import.meta.env.VITE_API_URL || "";

// Two separate logins: "report" (Dashboard, Monthly report, Data & Ask) and "register" (Register staff)
export const auth = {
  get: (role) => sessionStorage.getItem("token_" + role),
  set: (role, t) => sessionStorage.setItem("token_" + role, t),
  clearAll: () => { sessionStorage.removeItem("token_report"); sessionStorage.removeItem("token_register"); },
};
const roleOf = (path) => (path.startsWith("/api/staff") || path.startsWith("/api/pending") ? "register" : "report");

async function call(path, { method = "GET", body, raw } = {}) {
  const headers = {};
  const token = auth.get(roleOf(path));
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const r = await fetch(BASE + path, { method, headers, body: payload });
  if (!r.ok) {
    let msg = "Something went wrong. Try again.";
    try { msg = (await r.json()).detail || msg; } catch { /* keep default */ }
    const e = new Error(msg);
    e.status = r.status;
    throw e;
  }
  return raw ? r : r.json();
}

async function download(path, filename) {
  const r = await call(path, { raw: true });
  const url = URL.createObjectURL(await r.blob());
  Object.assign(document.createElement("a"), { href: url, download: filename }).click();
  URL.revokeObjectURL(url);
}
const qs = (o) => new URLSearchParams(Object.fromEntries(Object.entries(o).filter(([, v]) => v))).toString();

export const api = {
  login: (username, password, role) => call("/api/login", { method: "POST", body: { username, password, role } }),
  mark: (payload) => call("/api/attendance", { method: "POST", body: payload }),
  // registration
  staff: () => call("/api/staff"),
  addStaff: (payload) => call("/api/staff", { method: "POST", body: payload }),
  deleteStaff: (id) => call(`/api/staff/${id}`, { method: "DELETE" }),
  pending: () => call("/api/pending"),
  importCsv: (csv) => call("/api/pending/import", { method: "POST", body: { csv } }),
  // dashboard + reports
  summary: (date) => call(`/api/summary?date=${date}`),
  exportCsv: (date) => download(`/api/export?date=${date}`, `attendance_${date}.csv`),
  report: (month) => call(`/api/report?month=${month}`),
  exportReport: (month) => download(`/api/report/export?month=${month}`, `monthly_report_${month}.csv`),
  // data & ask
  files: () => call("/api/data/files"),
  upload: (fileList) => {
    const fd = new FormData();
    [...fileList].forEach((f) => fd.append("files", f));
    return call("/api/data/upload", { method: "POST", body: fd });
  },
  deleteFile: (name) => call(`/api/data/file?${qs({ name })}`, { method: "DELETE" }),
  downloadFile: (name) => download(`/api/data/file?${qs({ name })}`, name),
  exportData: (p, format) => download(`/api/data/export?${qs({ ...p, format })}`, `attendance_${p.date_from || "today"}.${format}`),
  exportPhotos: (p) => download(`/api/data/photos?${qs(p)}`, `photos_${p.date_from || "today"}.zip`),
  ask: (question, history) => call("/api/ask", { method: "POST", body: { question, history } }),
};
