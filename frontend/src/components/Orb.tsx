// The assistant's face: an animated orb (styles in index.css), never a person's photo

export type OrbState = "idle" | "listening" | "thinking" | "speaking";

export default function Orb({ state, className = "" }: { state: OrbState; className?: string }) {
  return (
    <div className={`orb-wrap shrink-0 ${className}`} aria-hidden="true">
      {state === "listening" && (
        <>
          <span className="orb-ring" />
          <span className="orb-ring" />
        </>
      )}
      <div className="orb" data-state={state} />
    </div>
  );
}
