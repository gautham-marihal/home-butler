import { analyserFor, audioContext } from "./audio";

// Records the microphone until stop() is called. Browsers differ in what they can record,
// so the first supported type wins (the backend accepts all of these).

const TYPES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"];

export function pickType(isSupported: (type: string) => boolean) {
  return TYPES.find(isSupported) ?? "";
}

// analyser: the live mic level, for the sound wave (null where the browser has no Web Audio)
export type Recording = { stop: () => Promise<Blob>; analyser: AnalyserNode | null };

export function canRecord() {
  return Boolean(navigator.mediaDevices?.getUserMedia) && typeof MediaRecorder !== "undefined";
}

export async function startRecording(): Promise<Recording> {
  const context = audioContext(); // made during the tap, so it is allowed to run
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const type = pickType((t) => MediaRecorder.isTypeSupported(t));
  const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data);
  };
  recorder.start();

  const source = context ? context.createMediaStreamSource(stream) : null;
  const analyser = context && source ? analyserFor(source, context) : null;

  return {
    analyser,
    stop: () =>
      new Promise((resolve) => {
        recorder.onstop = () => {
          source?.disconnect();
          stream.getTracks().forEach((track) => track.stop()); // the mic light goes off
          resolve(new Blob(chunks, { type: recorder.mimeType || type }));
        };
        recorder.stop();
      }),
  };
}
