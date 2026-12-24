// The assistant's reply as blocks to lay out: paragraphs, bullet lists and numbered lists.
// The model sometimes writes Markdown; bold markers are dropped, lists become real lists.

export type Block = { kind: "p" | "ul" | "ol"; lines: string[] };

const BULLET = /^[-*•]\s+(.*)$/;
const NUMBERED = /^\d+[.)]\s+(.*)$/;

export function replyBlocks(text: string): Block[] {
  const clean = text.replace(/\*\*(.+?)\*\*/g, "$1").replace(/__(.+?)__/g, "$1");
  const blocks: Block[] = [];
  let current: Block | null = null;

  for (const raw of clean.split("\n")) {
    const line = raw.trim();
    if (!line) {
      current = null; // a blank line ends the block
      continue;
    }
    const bullet = BULLET.exec(line);
    const numbered = NUMBERED.exec(line);
    const kind = bullet ? "ul" : numbered ? "ol" : "p";
    const words = bullet ? bullet[1] : numbered ? numbered[1] : line;

    if (current && current.kind === kind) {
      current.lines.push(words);
    } else {
      current = { kind, lines: [words] };
      blocks.push(current);
    }
  }
  return blocks;
}
