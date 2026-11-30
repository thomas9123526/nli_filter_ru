"use client";
// "Expected vs result" of a run (detail or simple mode): n / ok under a profile of labels/expected_rules.json (strict,
// quick ...), and the lines that do not match. The profile switch changes the counts at once.
import Link from "next/link";
import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { href } from "@/lib/format";
import { ErrorBox } from "./ui";
import { actionClass } from "./LabelRunView";
import { LabLink } from "./LabLink";

/** Filters on Expected and Got ("" = any). */
export type EgFilter = { exp: string; got: string };
/** The Experiment page's Prev / Next criterion for an Expected / Got filter (none when both are "any"). */
export const egCrit = (f: EgFilter) => (f.exp || f.got ? `eg:${f.exp}:${f.got}` : undefined);

function tally(xs: string[]): [string, number][] {
  const m = new Map<string, number>();
  xs.forEach((x) => m.set(x, (m.get(x) || 0) + 1));
  return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

export function ExpectedPanel({ run, profile, setProfile, onFile, onOpen, filter, setFilter }: {
  run: string; profile: string; setProfile: (p: string) => void;
  onFile: (file: string, line?: number) => void;
  /** simple runs: open the line on this page; detail runs: undefined = link to the document page */
  onOpen?: (file: string, line: number) => void;
  /** the Expected / Got filter of the not-as-expected list (kept in the page URL); without it, kept in this panel */
  filter?: EgFilter; setFilter?: (f: EgFilter) => void;
}) {
  const exp = useApi(`labelexp:${run}:${profile}`, (s) => api.labelExpected(run, s, profile || undefined));
  const [own, setOwn] = useState<EgFilter>({ exp: "", got: "" });
  const fl = filter ?? own, setFl = setFilter ?? setOwn;
  const ex = exp.data?.expected;
  if (exp.error) return <ErrorBox error={exp.error} onRetry={exp.reload} />;
  if (!ex) return null;
  const prof = ex.profile || profile;
  return (
    <div className="panel flush" style={{ marginBottom: 16 }} data-testid="expected-panel">
      <div className="panel-head" style={{ flexWrap: "wrap" }}><h2>Expected vs result</h2>
        <span className={`badge ${ex.ok === ex.n ? "keep" : "warn"}`} data-testid="expected-count">{ex.ok} / {ex.n} as expected ({ex.n ? Math.round(100 * ex.ok / ex.n) : 0} %)</span>
        {ex.profiles && ex.profiles.length ? (
          <span className="seg" data-testid="expected-profile" title="labels/expected_rules.json: which actions count as the same">
            {ex.profiles.map((p) => (
              <button key={p} className={p === prof ? "on" : ""} title={ex.notes?.[p] || ""}
                onClick={() => setProfile(p === ex.default ? "" : p)}>{p}</button>))}
          </span>) : null}
        <span className="faint" style={{ fontSize: 12 }}>
          {ex.notes?.[prof || ""] || "from the expected actions in the corpus"}{ex.simple ? ` · simple run, line level (${ex.unit} unit)` : ""}{" · "}
          <Link href={href("/label/expected-rules", { run })}>rules →</Link></span>
      </div>
      {ex.by_clarity && Object.keys(ex.by_clarity).length ? <ClarityScores by={ex.by_clarity} /> : null}
      {ex.paragraphs ? <div className="panel-body faint" style={{ fontSize: 13, paddingTop: 0 }} data-testid="expected-paragraphs"
        title="documents with an expected action per paragraph (e.g. long_docs, mixed_docs): such a document is as expected only when its strictest action and every paragraph match">
        <strong>paragraphs</strong> {ex.paragraphs.ok} / {ex.paragraphs.n} as expected ({ex.paragraphs.n ? Math.round(100 * ex.paragraphs.ok / ex.paragraphs.n) : 0} %)
        in {ex.paragraphs.lines} document{ex.paragraphs.lines === 1 ? "" : "s"}</div> : null}
      {ex.rules_problem ? <div className="alert">{ex.rules_problem}</div> : null}
      {ex.problem ? <div className="alert">{ex.problem}</div> : null}
      {ex.note ? <div className="panel-body faint" style={{ fontSize: 12 }}>{ex.note}</div> : null}
      {ex.wrong.length ? (() => {
        const expVals = tally(ex.wrong.map((w) => w.expected));
        const gotVals = tally(ex.wrong.filter((w) => !fl.exp || w.expected === fl.exp).map((w) => w.got));
        const allGot = tally(ex.wrong.map((w) => w.got)).map(([g]) => g);
        const cell = (e: string, g: string) => ex.wrong.filter((w) => w.expected === e && w.got === g).length;
        const shown = ex.wrong.filter((w) => (!fl.exp || w.expected === fl.exp) && (!fl.got || w.got === fl.got));
        const pick = (e: string, g: string) => setFl(fl.exp === e && fl.got === g ? { exp: "", got: "" } : { exp: e, got: g });
        return (<>
        <div className="panel-body" style={{ paddingTop: 0 }}>
          <div className="eg-matrix-wrap"><table className="eg-matrix" data-testid="eg-matrix"
            title="the lines not as expected, by expected (rows) and got (columns); click a number to list only those">
            <thead><tr><th className="faint">expected ↓ · got →</th>{allGot.map((g) => <th key={g}><span className={`badge ${actionClass(g)}`}>{g}</span></th>)}<th className="faint">all</th></tr></thead>
            <tbody>{expVals.map(([e, n]) => (
              <tr key={e}><th><span className={`badge ${actionClass(e)}`}>{e}</span></th>
                {allGot.map((g) => {
                  const c = cell(e, g);
                  return <td key={g} className={fl.exp === e && fl.got === g ? "on" : ""}>{c ? (
                    <button className="linklike" data-testid={`eg-cell-${e}-${g}`} onClick={() => pick(e, g)}
                      title={`expected ${e}, got ${g}: ${c} line${c > 1 ? "s" : ""}`}>{c}</button>) : <span className="faint">·</span>}</td>;
                })}
                <td className={fl.exp === e && !fl.got ? "on" : ""}><button className="linklike" onClick={() => pick(e, "")}>{n}</button></td></tr>))}</tbody>
          </table></div>
          <div className="row" style={{ flexWrap: "wrap", marginTop: 6, fontSize: 13 }} data-testid="eg-filter">
            <label>Expected&nbsp;<select value={fl.exp} onChange={(e) => setFl({ exp: e.target.value, got: fl.got })} data-testid="eg-exp">
              <option value="">any ({ex.wrong.length})</option>
              {expVals.map(([v, n]) => <option key={v} value={v}>{v} ({n})</option>)}
              {fl.exp && !expVals.some(([v]) => v === fl.exp) ? <option value={fl.exp}>{fl.exp} (0)</option> : null}</select></label>
            <label>Got&nbsp;<select value={fl.got} onChange={(e) => setFl({ exp: fl.exp, got: e.target.value })} data-testid="eg-got">
              <option value="">any</option>
              {gotVals.map(([v, n]) => <option key={v} value={v}>{v} ({n})</option>)}
              {fl.got && !gotVals.some(([v]) => v === fl.got) ? <option value={fl.got}>{fl.got} (0)</option> : null}</select></label>
            <span className="faint" data-testid="eg-shown">showing {shown.length} of {ex.wrong.length}</span>
            {fl.exp || fl.got ? <button className="btn small ghost" onClick={() => setFl({ exp: "", got: "" })} data-testid="eg-clear">clear</button> : null}
          </div>
        </div>
        <div className="table-wrap" style={{ maxHeight: 420, overflow: "auto" }}><table data-testid="expected-wrong">
          <thead><tr><th>File</th><th>Line</th><th>Expected</th><th>Got</th>{ex.by_clarity ? <th>Clarity</th> : null}<th>Note</th><th></th></tr></thead>
          <tbody>{shown.map((w) => (
            <tr key={`${w.file}:${w.line}`}>
              <td><button className="linklike" data-testid="expected-file" title="show this line in the table below (this file, the lines not as expected)"
                onClick={() => (onOpen ? onOpen(w.file, w.line) : onFile(w.file, w.line))}>{w.file}</button></td>
              <td>{onOpen ? <button className="linklike" data-testid="expected-open" onClick={() => onOpen(w.file, w.line)}>{w.line}</button>
                : <Link href={href("/label/doc", { run, file: w.file, line: w.line })}>{w.line}</Link>}</td>
              <td><button className="linklike" title={`only the lines expected ${w.expected}`} data-testid="eg-row-exp"
                onClick={() => setFl({ exp: fl.exp === w.expected ? "" : w.expected, got: fl.got })}><span className={`badge ${actionClass(w.expected)}`}>{w.expected}</span></button>
                {w.acceptable.length ? <span className="faint"> (also {w.acceptable.join(", ")})</span> : null}</td>
              <td><button className="linklike" title={`only the lines that got ${w.got}`} data-testid="eg-row-got"
                onClick={() => setFl({ exp: fl.exp, got: fl.got === w.got ? "" : w.got })}><span className={`badge ${actionClass(w.got)}`}>{w.got}</span></button>
                {w.no_row ? <span className="faint"> (no row)</span> : null}
                {w.paragraphs_wrong ? <span className="faint"> · {w.paragraphs_wrong} paragraph{w.paragraphs_wrong > 1 ? "s" : ""} not as expected</span> : null}</td>
              {ex.by_clarity ? <td><ClarityBadge c={w.clarity} reason={w.clarity_reason} gate={w.gate_expected} /></td> : null}
              <td className="faint" style={{ fontSize: 12 }}>{w.note}</td>
              <td><LabLink className="btn small" testid="expected-lab" title="open this line on the Experiment page"
                params={{ run, file: w.file, line: w.line, crit: egCrit(fl) }} line={w.line}>Experiment</LabLink></td>
            </tr>))}</tbody>
        </table></div></>);
      })() : ex.n ? <div className="panel-body faint">Every line matches its expected result.</div> : null}
    </div>);
}

const CLARITY_ORDER = ["clear", "hard", "ambiguous"];
const CLARITY_CLASS: Record<string, string> = { clear: "keep", hard: "warn", ambiguous: "accent" };

/** The benchmark's clarity tag of a line (clear / hard / ambiguous), its reason on hover; nothing for untagged lines. */
export function ClarityBadge({ c, reason, gate }: { c?: string | null; reason?: string | null; gate?: boolean | null }) {
  if (!c && gate !== false) return null;
  return (<>
    {c ? <span className={`badge ${CLARITY_CLASS[c] || "neutral"}`} title={reason || ""} data-testid="clarity-badge">{c}</span> : null}
    {gate === false ? <span className="badge neutral" style={{ marginLeft: 4 }} title="a negative control: the gate should not open">gate: no</span> : null}
  </>);
}

/** The audit's three scores: accuracy on clear lines, on hard lines, and how many ambiguous lines went to review. */
export function ClarityScores({ by }: { by: Record<string, { n: number; ok: number; review: number }> }) {
  const keys = [...CLARITY_ORDER.filter((k) => by[k]), ...Object.keys(by).filter((k) => !CLARITY_ORDER.includes(k)).sort()];
  const pct = (a: number, b: number) => (b ? Math.round((100 * a) / b) : 0);
  return (
    <div className="panel-body row" style={{ flexWrap: "wrap", gap: 14, fontSize: 13 }} data-testid="clarity-scores">
      <span className="faint">by the benchmark's clarity tag:</span>
      {keys.map((k) => {
        const s = by[k];
        return k === "ambiguous" ? (
          <span key={k} title="ambiguous lines: did the filter send them to a person? (and how many match their expected action)">
            <span className={`badge ${CLARITY_CLASS[k]}`}>{k}</span> → review <strong>{s.review} / {s.n}</strong> ({pct(s.review, s.n)} %)
            <span className="faint"> · as expected {s.ok}</span></span>
        ) : (
          <span key={k}><span className={`badge ${CLARITY_CLASS[k] || "neutral"}`}>{k}</span> <strong>{s.ok} / {s.n}</strong> ({pct(s.ok, s.n)} %)</span>);
      })}
    </div>);
}

/** ✓ / ✗ expected got, with the rule that made it a match ("keep ≈ pass (quick)"). */
export function ExpectBadge({ v }: { v: { ok: boolean; expected: string; got: string; kind?: string; note?: string; rule?: string } }) {
  return (<>
    <span className={v.ok ? "badge keep" : "badge filter"} title={v.note || ""}>{v.ok ? "✓" : "✗"}</span>{" "}
    <span className={`badge ${actionClass(v.expected)}`}>{v.expected}</span>
    {v.kind !== "document" ? <span className="faint"> got {v.got}</span> : null}
    {v.rule ? <span className="faint" style={{ fontSize: 11 }}> · {v.rule}</span> : null}
  </>);
}
