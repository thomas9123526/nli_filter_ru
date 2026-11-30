"use client";
// "Keywords now" on the document page: the line scanned again with today's keyword files (no model, instant) next to
// what the run checked. A paragraph the run did not check but would check now ("new") can be tried on the
// Experiment page, and the run's file can be run again (Start a run, filled in).
import { useState } from "react";
import { useRouter } from "next/navigation";
import { getJSON } from "@/lib/api";
import { href } from "@/lib/format";
import { backHere } from "@/lib/urlState";
import { actionClass } from "./LabelRunView";

type KwPara = { n: number; span: [number, number]; checked_then: boolean; action_then: string | null; checked_now: boolean;
  keywords: string[]; markers: string[]; narrative: string[]; excluded: string[]; preview: string };
type KwNow = { available: boolean; problem: string | null; paragraphs: KwPara[]; keywords_files?: string[]; policy?: string;
  new?: number[]; lost?: number[] };

export function KeywordsNow({ run, file, line, rerunHref }: { run: string; file: string; line: number; rerunHref?: string }) {
  const router = useRouter();
  const [res, setRes] = useState<KwNow | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const scan = async () => {
    setBusy(true); setErr(null);
    try { setRes(await getJSON<KwNow>(`/api/labels/${encodeURIComponent(run)}/keywords-now`, { file, line })); }
    catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  };
  const lab = (p: KwPara) => router.push(href("/label/lab", { run, file, line, span: `${p.span[0]}-${p.span[1]}`, back: backHere(line) }));
  return (
    <div className="kw-now" data-testid="kw-now">
      <div className="row" style={{ flexWrap: "wrap" }}>
        <button className="btn small" onClick={scan} disabled={busy} data-testid="kw-now-scan"
          title="scan this line again with the keyword files as they are now (no model): which paragraphs would be checked today">
          {busy ? "Scanning…" : res ? "Scan again" : "Keywords now"}</button>
        {res?.available ? (
          <span style={{ fontSize: 13 }} data-testid="kw-now-summary">
            {res.new?.length ? <span className="badge warn">would now also check ¶{res.new.join(", ¶")}</span> : null}
            {res.lost?.length ? <span className="badge neutral" style={{ marginLeft: 4 }}>no longer checks ¶{res.lost.join(", ¶")}</span> : null}
            {!res.new?.length && !res.lost?.length ? <span className="faint">the same paragraphs as the run</span> : null}
            <span className="faint" style={{ fontSize: 12 }}> · {res.keywords_files?.join(", ")} as they are now</span>
          </span>) : null}
        {res?.new?.length && rerunHref ? <a className="btn small primary" href={rerunHref} data-testid="kw-now-rerun"
          title="the run is older than the keyword list: label this file again into a new folder (Start a run, filled in)">Run this file again →</a> : null}
      </div>
      {err ? <div className="alert error">{err}</div> : null}
      {res && !res.available ? <div className="alert">{res.problem}</div> : null}
      {res?.available ? (
        <div className="table-wrap" style={{ marginTop: 6 }}><table data-testid="kw-now-table">
          <thead><tr><th>¶</th><th>The run</th><th>Now</th><th>Keywords / markers now</th><th>Text</th><th></th></tr></thead>
          <tbody>{res.paragraphs.map((p) => {
            const isNew = p.checked_now && !p.checked_then, lost = p.checked_then && !p.checked_now;
            return (
              <tr key={p.n} className={isNew ? "kw-new" : lost ? "kw-lost" : ""} data-para={p.n}>
                <td>¶{p.n}</td>
                <td>{p.checked_then ? <span className={`badge ${actionClass(p.action_then || "")}`}>{p.action_then}</span> : <span className="faint">not checked</span>}</td>
                <td>{p.checked_now ? (isNew ? <span className="badge warn">would be checked</span> : "checked") : <span className="faint">not checked</span>}</td>
                <td style={{ fontSize: 12.5 }}>{[...p.keywords, ...p.markers.map((m) => `marker: ${m}`), ...p.narrative.map((m) => `narrative: ${m}`)].map((k) => <span key={k} className="chip">{k}</span>)}
                  {p.excluded.length ? <span className="faint" title="hits the rules exclude (e.g. a company name)"> excluded: {p.excluded.join(", ")}</span> : null}</td>
                <td className="faint" style={{ fontSize: 12 }}>{p.preview}{p.preview.length >= 140 ? "…" : ""}</td>
                <td><button className="btn small" onClick={() => lab(p)} data-testid={`kw-now-lab-${p.n}`}
                  title="open this paragraph on the Experiment page (run draft and base uses the keyword files as they are now)">Experiment</button></td>
              </tr>);
          })}</tbody>
        </table></div>) : null}
    </div>);
}

/** "Run this file again": the Start-a-run form on /label/, filled in from the run (this file, its policy and options),
 * into a new folder (no --overwrite). */
export function rerunHref(run: string, file: string, o: { input?: string | null; policy?: string | null; clean?: boolean;
  settings?: Record<string, unknown> }): string | undefined {
  if (!o.input) return undefined;
  const st = o.settings || {};
  return href("/label/", {
    start_corpus: o.input.replace(/\\/g, "/"),
    start_policy: (o.policy || "").replace(/\\/g, "/") || undefined,
    start_out: `dataset/${run}_${file}_again`,
    start_clean: o.clean ? "1" : "0",
    start_review_as: st.review_as === "remove" ? "remove" : undefined,
    start_max_share: typeof st.max_removed_share === "number" ? String(st.max_removed_share) : undefined,
    start_first_cut: st.drop_if_first_cut ? "1" : undefined,
    start_judge: st.judge_model === "none" || st.judge_model === null ? "0" : undefined,
  }) + "#start";
}
