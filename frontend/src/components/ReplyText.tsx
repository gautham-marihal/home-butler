import type { Piece } from "../lib/listdiff";

// The assistant's reply; item names become pills that light up their card

export default function ReplyText({
  pieces,
  lit,
  onPoint,
}: {
  pieces: Piece[];
  lit: string | null;
  onPoint: (item: string | null) => void;
}) {
  return (
    <p className="font-display text-base leading-relaxed whitespace-pre-line sm:text-lg lg:text-xl">
      {pieces.map((piece) =>
        piece.item ? (
          <button
            key={piece.start}
            type="button"
            onMouseEnter={() => onPoint(piece.item ?? null)}
            onMouseLeave={() => onPoint(null)}
            onFocus={() => onPoint(piece.item ?? null)}
            onBlur={() => onPoint(null)}
            className={`rounded-md px-1 py-0.5 transition ${
              lit === piece.item ? "bg-accent text-on-accent" : "bg-tint text-ink"
            }`}
          >
            {piece.text}
          </button>
        ) : (
          <span key={piece.start}>{piece.text}</span>
        ),
      )}
    </p>
  );
}
