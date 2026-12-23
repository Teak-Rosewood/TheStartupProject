import { Fragment, type ReactNode } from "react";
import { safeUrl, str } from "./format.js";
import type { Block } from "./types.js";

/** Renders a block the built-in renderer does not know, or returns undefined to fall back. */
export type BlockRenderer = (block: Block, index: number) => ReactNode | undefined;

export interface BlocksProps {
  blocks: Block[];
  /**
   * Called first for every block, so a product can draw its own types (an embed, a poll slot) or
   * restyle a built-in one. Return undefined to use the built-in rendering.
   */
  renderBlock?: BlockRenderer;
}

/**
 * The article body. Built in: `paragraph` and `heading` (as the editor writes them), `quote`
 * (`text`, `cite`), `list` (`items`, `ordered`) and `image` (`src`, `alt`, `caption`; an image marked
 * `ai_image` also shows its `ai_label`). Text is always rendered as text, never as HTML. Unknown block types render nothing.
 */
export function Blocks({ blocks, renderBlock }: BlocksProps) {
  return (
    <>
      {blocks.map((b, i) => {
        const custom = renderBlock?.(b, i);
        return <Fragment key={i}>{custom !== undefined ? custom : builtIn(b)}</Fragment>;
      })}
    </>
  );
}

function builtIn(b: Block): ReactNode {
  switch (b.type) {
    case "paragraph":
      return <p>{str(b.text)}</p>;
    case "heading": {
      const level = b.level === 3 ? 3 : b.level === 4 ? 4 : 2;
      const H = `h${level}` as "h2" | "h3" | "h4";
      return <H>{str(b.text)}</H>;
    }
    case "quote":
      return (
        <blockquote className="tsp-reader-quote">
          <p>{str(b.text)}</p>
          {str(b.cite) && <footer>{str(b.cite)}</footer>}
        </blockquote>
      );
    case "list": {
      const items = Array.isArray(b.items) ? b.items.filter((x): x is string => typeof x === "string") : [];
      const L = b.ordered ? "ol" : "ul";
      return (
        <L>
          {items.map((t, i) => (
            <li key={i}>{t}</li>
          ))}
        </L>
      );
    }
    case "image": {
      const src = safeUrl(b.src);
      if (!src) return null;
      return (
        <figure className="tsp-reader-figure">
          <img src={src} alt={str(b.alt)} loading="lazy" />
          {str(b.caption) && <figcaption>{str(b.caption)}</figcaption>}
          {b.ai_image && str(b.ai_label) ? (
            <figcaption className="tsp-reader-ai-label">{str(b.ai_label)}</figcaption>
          ) : null}
        </figure>
      );
    }
    default:
      return null;
  }
}
