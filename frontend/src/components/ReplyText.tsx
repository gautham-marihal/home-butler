import { markItems } from "../lib/listdiff";
import { replyBlocks } from "../lib/replyblocks";

// The assistant's reply, laid out (paragraphs and lists); the names of items on the board
// or the list get a soft marker stroke and light up their card when pointed at

export default function ReplyText({
  text,
  names,
  lit,
  onPoint,
}: {
  text: string;
  names: string[];
  lit: string | null;
  onPoint: (item: string | null) => void;
}) {
  function words(line: string) {
    return markItems(line, names).map((piece) =>
      piece.item ? (
        <button
          key={piece.start}
          type="button"
          onMouseEnter={() => onPoint(piece.item ?? null)}
          onMouseLeave={() => onPoint(null)}
          onFocus={() => onPoint(piece.item ?? null)}
          onBlur={() => onPoint(null)}
          className={`-mx-0.5 rounded-[3px] px-0.5 transition-colors ${
            lit === piece.item ? "bg-accent text-on-accent" : "marked text-ink"
          }`}
        >
          {piece.text}
        </button>
      ) : (
        <span key={piece.start}>{piece.text}</span>
      ),
    );
  }

  return (
    <div className="space-y-2.5 font-display text-lg leading-relaxed sm:text-xl">
      {replyBlocks(text).map((block, index) => {
        if (block.kind === "p") {
          return (
            <p key={index}>
              {block.lines.map((line, i) => (
                <span key={i}>
                  {i > 0 && <br />}
                  {words(line)}
                </span>
              ))}
            </p>
          );
        }
        const List = block.kind === "ol" ? "ol" : "ul";
        return (
          <List
            key={index}
            className={`space-y-0.5 pl-5 ${block.kind === "ol" ? "list-decimal" : "list-disc"}`}
          >
            {block.lines.map((line, i) => (
              <li key={i}>{words(line)}</li>
            ))}
          </List>
        );
      })}
    </div>
  );
}
