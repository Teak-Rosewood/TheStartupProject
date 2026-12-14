import type { Block } from "./cms";

/**
 * The editor writes a story as plain text: paragraphs separated by a blank line, and a line that
 * starts with "## " is a heading. Blocks of any other type (embeds, polls, images) cannot be edited
 * as text; they are kept as they are and saved after the text blocks.
 */
export function toText(blocks: Block[]): { text: string; kept: Block[] } {
  const parts: string[] = [];
  const kept: Block[] = [];
  for (const b of blocks) {
    const text = typeof b.text === "string" ? b.text : null;
    const plain = text !== null && Object.keys(b).every((k) => k === "type" || k === "text");
    if (plain && b.type === "paragraph") parts.push(text);
    else if (plain && b.type === "heading") parts.push(`## ${text}`);
    else kept.push(b);
  }
  return { text: parts.join("\n\n"), kept };
}

export function fromText(text: string, kept: Block[] = []): Block[] {
  const blocks: Block[] = text
    .replace(/\r\n/g, "\n")
    .split(/\n\s*\n/)
    .map((p) => p.trim())
    .filter(Boolean)
    .map((p) => (p.startsWith("## ") ? { type: "heading", text: p.slice(3).trim() } : { type: "paragraph", text: p }));
  return [...blocks, ...kept];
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
