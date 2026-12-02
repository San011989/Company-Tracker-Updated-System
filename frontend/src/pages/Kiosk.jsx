import { useEffect, useRef, useState } from "react";
import Camera from "../components/Camera.jsx";
import { loadModels, detect, snapshot } from "../face.js";
import { api } from "../api.js";

const metres = (a, b) => Math.hypot((a.lat - b.lat) * 111000, (a.lon - b.lon) * 111000 * Math.cos((a.lat * Math.PI) / 180));

export default function Kiosk() {
  const [video, setVideo] = useState(null);
  const [mode, setMode] = useState("login");
  const [loc, setLoc] = useState({ lat: 0, lon: 0, city: "", state: "", accuracy: 0 });
  const [locNote, setLocNote] = useState("Finding your location…");
  const [models, setModels] = useState(false);
  const [modelErr, setModelErr] = useState("");
  const [seeing, setSeeing] = useState(false);
  const [result, setResult] = useState(null);
  const [log, setLog] = useState([]);
  const modeRef = useRef(mode);
  const locRef = useRef(loc);
  const mapEl = useRef(null);
  const map = useRef(null);
  const pin = useRef(null);
  modeRef.current = mode;
  locRef.current = loc;

  useEffect(() => {
    loadModels().then(() => setModels(true)).catch((e) => setModelErr(e.message));
  }, []);

  // Live location: follows the device, place name from OpenStreetMap when you move 50 m+
  useEffect(() => {
    if (!navigator.geolocation) return setLocNote("Location is not available on this device.");
    let last = null;
    const id = navigator.geolocation.watchPosition(
      async ({ coords }) => {
        const { latitude: lat, longitude: lon, accuracy } = coords;
        setLoc((l) => ({ ...l, lat, lon, accuracy: Math.round(accuracy) }));
        if (last && metres(last, { lat, lon }) < 50) return;
        last = { lat, lon };
        let city = "", state = "";
        try {
          const r = await fetch(`https://nominatim.openstreetmap.org/reverse?format=json&zoom=10&lat=${lat}&lon=${lon}`);
          const a = (await r.json()).address || {};
          city = a.city || a.town || a.village || a.county || a.state_district || "";
          state = a.state || "";
        } catch { /* coordinates alone are fine */ }
        setLoc((l) => ({ ...l, city, state }));
        setLocNote(city || state ? [city, state].filter(Boolean).join(", ") : `${lat.toFixed(4)}, ${lon.toFixed(4)}`);
      },
      () => setLocNote("Location is blocked. Allow location access to save a map with your photo."),
      { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 }
    );
    return () => navigator.geolocation.clearWatch(id);
  }, []);

  // Live map (Leaflet + OpenStreetMap)
  useEffect(() => {
    const L = window.L;
    if (!L || !mapEl.current || !loc.lat) return;
    if (!map.current) {
      map.current = L.map(mapEl.current).setView([loc.lat, loc.lon], 17);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(map.current);
      pin.current = L.circleMarker([loc.lat, loc.lon], { radius: 9, color: "#fff", weight: 3, fillColor: "#dc2626", fillOpacity: 1 }).addTo(map.current);
    } else {
      pin.current.setLatLng([loc.lat, loc.lon]);
      map.current.panTo([loc.lat, loc.lon]);
    }
  }, [loc.lat, loc.lon]);
  useEffect(() => () => map.current?.remove(), []);

  // Scan loop: look for a face every 0.6 s, mark attendance, then pause 4 s
  useEffect(() => {
    if (!video || !models) return;
    let stop = false;
    let busy = false;
    const tick = async () => {
      if (stop) return;
      if (!busy) {
        try {
          const d = await detect(video);
          setSeeing(!!d);
          if (d) {
            busy = true;
            try {
              const { accuracy, ...where } = locRef.current;
              const r = await api.mark({ descriptor: Array.from(d.descriptor), kind: modeRef.current, ...where, snapshot: snapshot(video) });
              setResult({ ok: true, ...r });
              setLog((l) => [r, ...l].slice(0, 6));
            } catch (e) {
              setResult({ ok: false, msg: e.message });
            }
            setTimeout(() => { busy = false; }, 4000);
          }
        } catch { /* skip this frame */ }
      }
      setTimeout(tick, 600);
    };
    tick();
    return () => { stop = true; };
  }, [video, models]);

  const hint = modelErr || (!models ? "Loading face models…" : seeing ? "Face found. Checking…" : "Look at the camera");

  return (
    <div className="kiosk">
      <section>
        <div className={`stage ${seeing ? "seen" : ""}`}>
          <Camera onReady={setVideo} />
          <div className="frame" />
          <div className="hint">{hint}</div>
        </div>
        <div className="livemap-wrap">
          <div ref={mapEl} className="livemap" aria-label="Live map of your location" />
          {!loc.lat && <div className="map-wait">{locNote}</div>}
        </div>
        <p className="muted">📍 {locNote}{loc.accuracy ? ` · accurate to about ${loc.accuracy} m` : ""}</p>
      </section>

      <aside className="panel">
        <div className="seg">
          <button className={mode === "login" ? "on" : ""} onClick={() => setMode("login")}>Check in</button>
          <button className={mode === "logout" ? "on" : ""} onClick={() => setMode("logout")}>Check out</button>
        </div>

        {result ? (
          <div className={`result ${result.ok ? "good" : "bad"}`} role="status">
            {result.ok ? (
              <>
                <strong>{result.name}</strong>
                <span>{result.kind === "login" ? "Checked in" : "Checked out"} at {result.time}</span>
                {result.image && <img className="stamp" src={result.image} alt="Saved photo with time and map" />}
              </>
            ) : (
              <span>{result.msg}</span>
            )}
          </div>
        ) : (
          <p className="muted">Stand in front of the camera. Your attendance is marked automatically, with a photo showing the map, date and time.</p>
        )}

        {log.length > 0 && (
          <>
            <h3>This session</h3>
            <ul className="log">
              {log.map((r, i) => (
                <li key={i}><span>{r.name}</span><span>{r.kind === "login" ? "In" : "Out"} {r.time}</span></li>
              ))}
            </ul>
          </>
        )}
      </aside>
    </div>
  );
}
