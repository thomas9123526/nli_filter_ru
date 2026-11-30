// Expected vs got in the browser, with the same rule as the backend (labels/expected_rules.json: aliases on the
// expected values, then the chosen profile's "same" groups) — the Experiment page compares its fresh results.
import type { ExpectedRulesInfo } from "./types";

export type ParaExpected = { p?: number; expected_action: string; acceptable?: string[]; note?: string; label?: string;
  clarity?: string; clarity_reason?: string };
export type LineExpected = { expected_action: string; acceptable?: string[]; note?: string; clarity?: string;
  clarity_reason?: string; gate_expected?: boolean;
  /** a benchmark document (long_docs / mixed_docs): every paragraph's own expected action, in order */
  expected_paragraphs?: ParaExpected[] };
/** One paragraph's expected vs got (span = the paragraph in the text). */
export type ParaCheck = ParaExpected & { span: [number, number]; got: string; ok: boolean };

export function sameSet(actions: string[], rules: ExpectedRulesInfo | null | undefined, profile?: string): Set<string> {
  const aliases = rules?.aliases || {};
  const out = new Set(actions.filter(Boolean).map((a) => aliases[a.trim()] ?? a.trim()));
  const prof = profile && rules?.profiles?.[profile] ? profile : rules?.default;
  const groups = (prof && rules?.profiles?.[prof]?.same) || [["pass", "untouched", "none"]];
  for (const g of groups) if (g.some((x) => out.has(x))) g.forEach((x) => out.add(x));
  return out;
}

/** Does `got` (a line's strictest action) match the expected result under the profile? */
export function expectedOk(got: string, e: LineExpected, rules: ExpectedRulesInfo | null | undefined, profile?: string): boolean {
  const exp = [...String(e.expected_action).split(" or "), ...(e.acceptable || [])];
  return sameSet(exp, rules, profile).has(got);
}

/** The text's paragraphs as the blank lines give them: [start, end) of every non-empty piece, trimmed. */
export function paraBlocks(text: string): [number, number][] {
  const out: [number, number][] = [];
  const re = /\n[ \t]*\n\s*/g;
  let pos = 0;
  const push = (s: number, e: number) => {
    const piece = text.slice(s, e);
    const lead = piece.length - piece.trimStart().length;
    const t = piece.trim();
    if (t) out.push([s + lead, s + lead + t.length]);
  };
  for (let m = re.exec(text); m; m = re.exec(text)) { push(pos, m.index); pos = m.index + m[0].length; }
  push(pos, text.length);
  return out;
}

/** Every paragraph's expected vs got for a text with expected_paragraphs (null: none, or the text no longer has as
 * many paragraphs as expected). got = the action of the checked paragraph covering it, "none" when not checked. */
export function paraChecks(text: string, paras: { span: [number, number]; action: string }[], e: LineExpected | null,
  rules: ExpectedRulesInfo | null | undefined, profile?: string): ParaCheck[] | null {
  const exp = e?.expected_paragraphs;
  if (!exp || !exp.length) return null;
  const blocks = paraBlocks(text);
  if (blocks.length !== exp.length) return null;
  return blocks.map(([s, t], k) => {
    const p = paras.find((x) => x.span[0] < t && x.span[1] > s);
    const got = p ? p.action : "none";
    return { ...exp[k], span: [s, t] as [number, number], got,
      ok: sameSet([exp[k].expected_action, ...(exp[k].acceptable || [])], rules, profile).has(got) };
  });
}
