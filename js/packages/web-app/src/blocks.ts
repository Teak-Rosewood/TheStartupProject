import type { Block } from "./cms";

/**
 * The editor writes a story as plain text, one block per paragraph (paragraphs are separated by a
 * blank line):
 *
 * - `## ` starts a heading, `### ` and `#### ` a smaller one (`level` 3 or 4);
 * - lines that all start with `> ` are a quote, and a last line `> — Name` is its source (`cite`);
 * - lines that all start with `- ` (or `* `) are a list, and lines `1. `, `2. ` a numbered one;
 * - anything else is a paragraph.
 *
 * These are the shapes the reader components draw. A block the text cannot hold (a poll, an
 * image, a block with extra fields) is kept as it is and shown as a marker line such as
 * `[[block 2: poll]]` in its place; moving the line moves the block. A kept block whose marker
 * was removed is saved at the end, so editing the text never loses one.
 */
const MARKER = /^\[\[block (\d+)(?::[^\]]*)?\]\]$/;
const CITE = /^(?:—|--)\s*/;
const ORDERED = /^\d+[.)]\s+/;

export const marker = (n: number, b: Block) => `[[block ${n}: ${String(b.type ?? "block")}]]`;

function asText(b: Block): string | null {
  const keys = Object.keys(b);
  const only = (...allowed: string[]) => keys.every((k) => allowed.includes(k));
  const str = (v: unknown): v is string => typeof v === "string" && v.trim() !== "" && v === v.trim();
  switch (b.type) {
    case "paragraph":
      return only("type", "text") && str(b.text) ? b.text : null;
    case "heading": {
      if (!only("type", "text", "level") || !str(b.text) || b.text.includes("\n")) return null;
      const level = b.level === undefined ? 2 : b.level;
      return level === 2 && b.level === undefined ? `## ${b.text}` : level === 3 || level === 4 ? `${"#".repeat(level)} ${b.text}` : null;
    }
    case "quote": {
      if (!only("type", "text", "cite") || !str(b.text)) return null;
      if (b.cite !== undefined && (!str(b.cite) || b.cite.includes("\n"))) return null;
      const lines = b.text.split("\n").map((l) => `> ${l}`);
      if (b.cite !== undefined) lines.push(`> — ${b.cite}`);
      return lines.join("\n");
    }
    case "list": {
      if (!only("type", "items", "ordered") || !Array.isArray(b.items) || b.items.length === 0) return null;
      if (b.ordered !== undefined && typeof b.ordered !== "boolean") return null;
      const items = b.items as unknown[];
      if (!items.every((t) => str(t) && !t.includes("\n"))) return null;
      return (items as string[]).map((t, i) => (b.ordered ? `${i + 1}. ${t}` : `- ${t}`)).join("\n");
    }
    default:
      return null;
  }
}

function parse(p: string): Block {
  const lines = p.split("\n").map((l) => l.trim());
  const heading = /^(#{2,4}) (.+)$/s.exec(p);
  if (heading && lines.length === 1) {
    const level = heading[1].length;
    return level === 2 ? { type: "heading", text: heading[2].trim() } : { type: "heading", level, text: heading[2].trim() };
  }
  if (lines.every((l) => l.startsWith(">"))) {
    const body = lines.map((l) => l.replace(/^>\s?/, ""));
    const last = body[body.length - 1];
    if (body.length > 1 && CITE.test(last)) {
      const cite = last.replace(CITE, "").trim();
      const text = body.slice(0, -1).join("\n").trim();
      if (cite && text) return { type: "quote", text, cite };
    }
    const text = body.join("\n").trim();
    if (text) return { type: "quote", text };
  }
  if (lines.every((l) => /^[-*]\s+\S/.test(l))) return { type: "list", items: lines.map((l) => l.replace(/^[-*]\s+/, "")) };
  if (lines.every((l) => ORDERED.test(l) && l.replace(ORDERED, "") !== ""))
    return { type: "list", ordered: true, items: lines.map((l) => l.replace(ORDERED, "")) };
  return { type: "paragraph", text: p };
}

/** JSON with object keys sorted: Postgres stores blocks as `jsonb`, which reorders their keys. */
const canonical = (v: unknown): unknown =>
  Array.isArray(v)
    ? v.map(canonical)
    : v && typeof v === "object"
      ? Object.fromEntries(
          Object.keys(v)
            .sort()
            .map((k) => [k, canonical((v as Record<string, unknown>)[k])]),
        )
      : v;
const same = (a: unknown, b: unknown) => JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));

export function toText(blocks: Block[]): { text: string; kept: Block[] } {
  const parts: string[] = [];
  const kept: Block[] = [];
  for (const b of blocks) {
    const t = asText(b);
    // Only blocks that come back unchanged from their text are edited as text.
    const back = t === null ? [] : fromText(t);
    if (t !== null && back.length === 1 && same(back[0], b)) parts.push(t);
    else {
      kept.push(b);
      parts.push(marker(kept.length, b));
    }
  }
  return { text: parts.join("\n\n"), kept };
}

export function fromText(text: string, kept: Block[] = []): Block[] {
  const used = new Set<number>();
  const blocks: Block[] = [];
  for (const p of text.replace(/\r\n/g, "\n").split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean)) {
    const m = MARKER.exec(p);
    if (m) {
      const i = Number(m[1]) - 1;
      if (i >= 0 && i < kept.length && !used.has(i)) {
        used.add(i);
        blocks.push(kept[i]);
      }
      continue; // a marker for no block (or one already placed) is dropped
    }
    blocks.push(parse(p));
  }
  return [...blocks, ...kept.filter((_, i) => !used.has(i))];
}

/** A URL slug the API accepts (lower-case letters, digits and hyphens, at most 200 characters). */
export function slugify(title: string): string {
  return title
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 200)
    .replace(/-+$/, "");
}
