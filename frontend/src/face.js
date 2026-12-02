const MODEL_URL = "https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.13/model";
let ready;

export function loadModels() {
  const f = window.faceapi;
  if (!f) return Promise.reject(new Error("Face library failed to load. Check your internet connection."));
  if (!ready) {
    ready = Promise.all([
      f.nets.tinyFaceDetector.loadFromUri(MODEL_URL),
      f.nets.faceLandmark68Net.loadFromUri(MODEL_URL),
      f.nets.faceRecognitionNet.loadFromUri(MODEL_URL),
    ]).catch((e) => {
      ready = undefined; // allow a retry
      throw new Error("Could not download the face models from cdn.jsdelivr.net. Check your internet or ad-blocker, then reload. (" + (e?.message || e) + ")");
    });
  }
  return ready;
}

// One face (the largest) with its 128-number descriptor, or undefined
export async function detect(video) {
  const f = window.faceapi;
  if (!video?.videoWidth) return undefined; // camera not producing frames yet
  return f
    .detectSingleFace(video, new f.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.4 }))
    .withFaceLandmarks()
    .withFaceDescriptor();
}

export function snapshot(video) {
  const c = document.createElement("canvas");
  c.width = 640;
  c.height = Math.round((640 * video.videoHeight) / video.videoWidth) || 480;
  c.getContext("2d").drawImage(video, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.85);
}
