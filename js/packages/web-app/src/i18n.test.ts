import { beforeAll, describe, expect, it } from "vitest";
import ts from "typescript";
import { en as english } from "./i18n/en";
import { createI18n, LANGS, LANGUAGE_NAMES, loadLanguage, pickLang, pickLocale } from "./i18n/translate";

const en: Record<string, string> = english;
const others = LANGS.filter((lang) => lang !== "en");
const holes = (message: string) => [...new Set(message.match(/\{\w+\}/g) ?? [])].sort();

describe.each(others)("the %s catalogue", (lang) => {
  let other: Record<string, string>;
  beforeAll(async () => {
    other = await loadLanguage(lang);
  });

  it("has every English key and no other", () => {
    expect(Object.keys(en).filter((key) => !other[key]?.trim())).toEqual([]);
    expect(Object.keys(other).filter((key) => !(key in en))).toEqual([]);
  });

  it("keeps each message's placeholders", () => {
    const changed = Object.keys(en).filter((key) => String(holes(other[key] ?? "")) !== String(holes(en[key])));
    expect(changed).toEqual([]);
  });

  it("has a name to be picked by", () => {
    expect(LANGUAGE_NAMES[lang]).toBeTruthy();
  });
});

it("gives every plural both forms", () => {
  expect(Object.keys(en).filter((key) => key.endsWith(".one") && !(key.replace(/one$/, "other") in en))).toEqual([]);
});

it("uses the saved language, then the browser's, then English", () => {
  expect(pickLang("hi", ["en-GB"])).toBe("hi");
  expect(pickLang(null, ["fr-FR", "hi-IN"])).toBe("hi");
  expect(pickLang("fr", ["de"])).toBe("en");
  expect(pickLocale("en", ["hi-IN", "en-GB"])).toBe("en-GB");
  expect(pickLocale("hi", ["en-GB"])).toBe("hi-IN");
});

it("fills placeholders and picks the plural form in Hindi", async () => {
  await loadLanguage("hi");
  const { t, label } = createI18n("hi", "hi-IN");
  expect(t("settings.referred", { count: 1 })).toBe("इससे 1 व्यक्ति जुड़ा है।");
  expect(t("settings.referred", { count: 3 })).toBe("इससे 3 लोग जुड़े हैं।");
  expect(label("state", "draft")).toBe("मसौदा");
});

/**
 * Text typed straight into a screen would never be translated. This finds words in JSX, in the
 * attributes people read, and in messages passed to `confirm` or to a `set…` state function.
 * Add a name here only if it is the same in every language.
 */
const SAME_EVERYWHERE = new Set<string>([
  // Protocol and header names, and example values in empty boxes.
  "SAML",
  "OpenID Connect",
  "Webhook-Signature",
  "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
  "https://",
  "example.com",
  "/docs/*",
  "/blog/tag/*",
]);

const sources = import.meta.glob(["./**/*.tsx", "./**/*.ts", "!./**/*.test.*", "!./i18n/**"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const READ_ALOUD = new Set(["aria-label", "placeholder", "title", "alt"]);
const words = /\p{L}{2,}/u;

/** The string literals an expression can turn into, through `a ? b : c`, `a && b`, `a ?? b` and `a + b`. */
function literals(node: ts.Expression): string[] {
  if (ts.isStringLiteralLike(node)) return [node.text];
  if (ts.isTemplateExpression(node)) return [[node.head.text, ...node.templateSpans.map((s) => s.literal.text)].join(" ")];
  if (ts.isParenthesizedExpression(node)) return literals(node.expression);
  if (ts.isConditionalExpression(node)) return [...literals(node.whenTrue), ...literals(node.whenFalse)];
  if (ts.isBinaryExpression(node)) {
    const op = node.operatorToken.kind;
    if (op === ts.SyntaxKind.AmpersandAmpersandToken) return literals(node.right);
    const joins = [ts.SyntaxKind.PlusToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken];
    if (joins.includes(op)) return [...literals(node.left), ...literals(node.right)];
  }
  return [];
}

function typedText(file: string, source: string): string[] {
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  const report = (texts: string[], wanted: (text: string) => boolean = (text) => words.test(text)) => {
    for (const text of texts) if (wanted(text) && !SAME_EVERYWHERE.has(text.trim())) found.push(`${file}: ${text.trim()}`);
  };
  const visit = (node: ts.Node) => {
    if (ts.isJsxText(node)) report([node.text]);
    if (ts.isJsxExpression(node) && node.expression && !ts.isJsxAttribute(node.parent)) report(literals(node.expression));
    if (ts.isJsxAttribute(node) && READ_ALOUD.has(node.name.getText()) && node.initializer) {
      const value = node.initializer;
      if (ts.isStringLiteral(value)) report([value.text]);
      else if (ts.isJsxExpression(value) && value.expression) report(literals(value.expression));
    }
    if (ts.isCallExpression(node)) {
      const callee = node.expression.getText();
      if (/(^|\.)(confirm|alert|prompt)$|^set[A-Z]/.test(callee))
        report(node.arguments.flatMap(literals), (text) => /\p{L}{2,}\s+\p{L}/u.test(text));
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return found;
}

it("notices text typed straight into a screen", () => {
  const screen = `<div title="Old name">Hello {busy ? "Saving now" : t("common.close")}</div>`;
  expect(typedText("x.tsx", screen)).toEqual(["x.tsx: Old name", "x.tsx: Hello", "x.tsx: Saving now"]);
  expect(typedText("x.tsx", `if (confirm("Delete this story?")) setNotice("All done now");`)).toHaveLength(2);
});

it("has no text typed straight into a screen", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(30);
  expect(Object.entries(sources).flatMap(([file, source]) => typedText(file, source))).toEqual([]);
});
