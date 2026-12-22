// One shared AudioContext for the mic's sound wave and the spoken reply. Browsers let it
// run only after a tap, so it is first made inside the mic button's click.

let shared: AudioContext | null = null;

export function audioContext() {
  if (typeof AudioContext === "undefined") return null;
  if (!shared) shared = new AudioContext();
  if (shared.state === "suspended") void shared.resume();
  return shared;
}

export function analyserFor(source: AudioNode, context: AudioContext) {
  const analyser = context.createAnalyser();
  analyser.fftSize = 256;
  analyser.smoothingTimeConstant = 0.8;
  source.connect(analyser);
  return analyser;
}

export type Playback = { audio: HTMLAudioElement; analyser: AnalyserNode | null };

export function playReply(base64: string): Playback {
  const audio = new Audio(`data:audio/mpeg;base64,${base64}`);
  const context = audioContext();
  let analyser: AnalyserNode | null = null;
  // Only through the context when it runs: a stopped context would make the reply silent
  if (context && context.state === "running") {
    analyser = analyserFor(context.createMediaElementSource(audio), context);
    analyser.connect(context.destination);
  }
  // Blocked autoplay is fine: the "Hear it again" button plays it after a tap
  const started = audio.play() as Promise<void> | undefined;
  started?.catch(() => undefined);
  return { audio, analyser };
}
