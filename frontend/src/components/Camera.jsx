import { useEffect, useRef, useState } from "react";

export default function Camera({ onReady }) {
  const ref = useRef(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let stream;
    let cancelled = false;
    (async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        setErr("The camera needs a secure page. Open this site with https://.");
        return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, facingMode: "user" } });
        if (cancelled) return stream.getTracks().forEach((t) => t.stop());
        ref.current.srcObject = stream;
        await ref.current.play();
        onReady?.(ref.current);
      } catch {
        setErr("Camera is blocked. Allow camera access in the address bar, then reload.");
      }
    })();
    return () => {
      cancelled = true;
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  if (err) return <div className="cam cam-error">{err}</div>;
  return <video ref={ref} className="cam" muted playsInline />;
}
