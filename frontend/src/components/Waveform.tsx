import { useEffect, useRef } from "react";

// The sound wave along the bottom of the page: a soft range of hills. With an analyser
// (mic or spoken reply) it follows the real sound; while thinking it drifts; otherwise
// it rests.

const POINTS = 48;
const WIDTH = 960;
const HEIGHT = 64;

function wavePath(heights: number[]) {
  // A smooth line through the points (curves through the midpoints), filled to the bottom
  const step = WIDTH / (heights.length - 1);
  const ys = heights.map((h) => HEIGHT - h);
  let d = `M0 ${HEIGHT}L0 ${ys[0].toFixed(1)}`;
  for (let i = 0; i < ys.length - 1; i++) {
    const x = i * step;
    const midX = x + step / 2;
    const midY = (ys[i] + ys[i + 1]) / 2;
    d += `Q${x.toFixed(1)} ${ys[i].toFixed(1)} ${midX.toFixed(1)} ${midY.toFixed(1)}`;
  }
  return `${d}L${WIDTH} ${ys[ys.length - 1].toFixed(1)}L${WIDTH} ${HEIGHT}Z`;
}

function restingHeights(time: number) {
  return Array.from({ length: POINTS }, (_, i) => {
    const hills = Math.sin(i * 0.55 + time) * 0.6 + Math.sin(i * 0.23 - time * 0.7) * 0.4;
    const peaks = Math.max(0, Math.sin(i * 1.7 + time * 1.3)) ** 6; // a few sharp tips
    return 6 + (hills + 1) * 6 + peaks * 14;
  });
}

function liveHeights(analyser: AnalyserNode, data: Uint8Array<ArrayBuffer>) {
  analyser.getByteFrequencyData(data);
  const half = (POINTS - 1) / 2;
  return Array.from({ length: POINTS }, (_, i) => {
    // Low frequencies (most of a voice) in the middle, higher ones towards the edges
    const bin = Math.floor((Math.abs(i - half) / half) * 56);
    return 6 + (data[bin] / 255) * (HEIGHT - 10);
  });
}

export default function Waveform({
  analyser,
  moving,
}: {
  analyser: AnalyserNode | null;
  moving: boolean;
}) {
  const pathRef = useRef<SVGPathElement>(null);

  useEffect(() => {
    const path = pathRef.current;
    if (!path) return;
    if (!analyser && !moving) {
      path.setAttribute("d", wavePath(restingHeights(0)));
      return;
    }
    const data = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    let frame = 0;
    const draw = (now: number) => {
      const heights = analyser && data ? liveHeights(analyser, data) : restingHeights(now / 500);
      path.setAttribute("d", wavePath(heights));
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [analyser, moving]);

  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      preserveAspectRatio="none"
      className="pointer-events-none absolute inset-x-0 bottom-0 h-14 w-full"
      aria-hidden="true"
    >
      <path
        ref={pathRef}
        className={`fill-accent transition-opacity duration-500 ${analyser || moving ? "opacity-30" : "opacity-[0.12]"}`}
      />
    </svg>
  );
}
