import { useState } from "react";
import Kiosk from "./pages/Kiosk.jsx";
import Register from "./pages/Register.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Report from "./pages/Report.jsx";
import Data from "./pages/Data.jsx";
import Login from "./pages/Login.jsx";
import { auth } from "./api.js";

const TABS = [
  { id: "kiosk", label: "Check in / out" },
  { id: "register", label: "Register staff", role: "register" },
  { id: "dashboard", label: "Dashboard", role: "report" },
  { id: "report", label: "Monthly report", role: "report" },
  { id: "data", label: "Data & Ask", role: "report" },
];

export default function App() {
  const [tab, setTab] = useState("kiosk");
  const [authed, setAuthed] = useState({ report: !!auth.get("report"), register: !!auth.get("register") });
  const current = TABS.find((t) => t.id === tab);
  const expire = (role) => {
    sessionStorage.removeItem("token_" + role);
    setAuthed((a) => ({ ...a, [role]: false }));
  };
  const signOut = () => { auth.clearAll(); setAuthed({ report: false, register: false }); };

  let page;
  if (current.role && !authed[current.role]) {
    page = <Login key={current.role} role={current.role} onDone={() => setAuthed((a) => ({ ...a, [current.role]: true }))} />;
  } else if (tab === "kiosk") page = <Kiosk />;
  else if (tab === "register") page = <Register onExpired={() => expire("register")} />;
  else if (tab === "dashboard") page = <Dashboard onExpired={() => expire("report")} />;
  else if (tab === "report") page = <Report onExpired={() => expire("report")} />;
  else page = <Data onExpired={() => expire("report")} />;

  return (
    <>
      <header className="top">
        <div className="brand">
          <img src="/logo.png" alt="" />
          <div>
            <strong>Labronics</strong>
            <span>Attendance</span>
          </div>
        </div>
        <nav>
          {TABS.map((t) => (
            <button key={t.id} className={t.id === tab ? "on" : ""} onClick={() => setTab(t.id)}>
              {t.label}
            </button>
          ))}
          {(authed.report || authed.register) && <button className="ghost" onClick={signOut}>Sign out</button>}
        </nav>
      </header>
      <main>{page}</main>
    </>
  );
}
