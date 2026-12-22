import type { ShoppingList } from "./types";

// What changed in the list after a turn, and which words of a reply name list items.
// Both use the item's name, lower-cased, as its key.

export type Change = "new" | "updated";

export function itemKey(name: string) {
  return name.trim().toLowerCase();
}

function lineState(line: { detail: string | null; quantity: number | null; price_paise: number | null }) {
  return `${line.detail}|${line.quantity}|${line.price_paise}`;
}

// Lines that are new or different since the list before (none for the first list)
export function changesBetween(before: ShoppingList | null, after: ShoppingList) {
  const changes: Record<string, Change> = {};
  if (!before) return changes;

  const old = new Map<string, string>();
  for (const group of before.groups) {
    for (const line of group.lines) old.set(itemKey(line.name), lineState(line));
  }
  for (const group of after.groups) {
    for (const line of group.lines) {
      const was = old.get(itemKey(line.name));
      if (was === undefined) changes[itemKey(line.name)] = "new";
      else if (was !== lineState(line)) changes[itemKey(line.name)] = "updated";
    }
  }
  return changes;
}

export function listNames(list: ShoppingList | null) {
  return (list?.groups ?? []).flatMap((group) => group.lines.map((line) => line.name));
}

// A piece of the reply; `item` is set when the piece is the name of a list item
export type Piece = { text: string; item?: string; start: number };

export function markItems(reply: string, names: string[]): Piece[] {
  const unique = [...new Set(names.map((n) => n.trim()).filter((n) => n.length > 1))];
  if (unique.length === 0) return [{ text: reply, start: 0 }];

  // Longest names first, so "Toned milk" wins over "milk"; whole words only
  unique.sort((a, b) => b.length - a.length);
  const escaped = unique.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  // (No lookbehind: Safari before 16.4, in older iPhones' Telegram, cannot run it.
  // The character before the name is matched instead and skipped.)
  const pattern = new RegExp(`(^|[^\\p{L}\\p{N}])(${escaped.join("|")})(?![\\p{L}\\p{N}])`, "giu");

  const pieces: Piece[] = [];
  let last = 0;
  for (const match of reply.matchAll(pattern)) {
    const start = (match.index ?? 0) + match[1].length;
    const name = match[2];
    if (start > last) pieces.push({ text: reply.slice(last, start), start: last });
    pieces.push({ text: name, item: itemKey(name), start });
    last = start + name.length;
  }
  if (last < reply.length) pieces.push({ text: reply.slice(last), start: last });
  return pieces;
}

// While the reply is spoken: the item named most recently at this point (0..1) of the audio
export function spokenItem(pieces: Piece[], textLength: number, progress: number) {
  const reached = progress * textLength;
  let current: string | null = null;
  for (const piece of pieces) {
    if (piece.start > reached) break;
    if (piece.item) current = piece.item;
  }
  return current;
}
