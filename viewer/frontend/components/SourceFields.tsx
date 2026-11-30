"use client";
// The other fields of a corpus line (everything in its JSON except the text): shown under the text on the run page
// (▸), the document page and a simple run's line. Strings as text, numbers / true / false as values, lists and
// objects as indented JSON (paragraph lists etc. scroll); "JSON" shows the line's fields as one JSON object.
import { useEffect, useState } from "react";

const OPEN_KEY = "nli.sourceFields.open";

function Value({ v }: { v: unknown }) {
  if (v === null) return <span className="faint mono">null</span>;
  if (typeof v === "string") return v ? <span className="sf-str">{v}</span> : <span className="faint">(empty)</span>;
  if (typeof v === "number" || typeof v === "boolean") return <span className="mono">{String(v)}</span>;
  if (Array.isArray(v) && v.every((x) => typeof x === "string" || typeof x === "number") && v.length <= 20) {
    return v.length ? <>{v.map((x, i) => <span key={i} className="chip">{String(x)}</span>)}</> : <span className="faint mono">[]</span>;
  }
  return <pre className="sf-json">{JSON.stringify(v, null, 2)}</pre>;
}

export function SourceFields({ fields, textField, testid }: {
  fields?: Record<string, unknown> | null; textField?: string; testid?: string;
}) {
  const [open, setOpen] = useState(true);
  const [raw, setRaw] = useState(false);
  useEffect(() => { try { setOpen(localStorage.getItem(OPEN_KEY) !== "0"); } catch { /* no storage */ } }, []);
  const keys = Object.keys(fields || {});
  if (!fields || !keys.length) return null;
  const toggle = () => setOpen((o) => {
    try { localStorage.setItem(OPEN_KEY, o ? "0" : "1"); } catch { /* no storage */ }
    return !o;
  });
  return (
    <div className="source-fields" data-testid={testid || "source-fields"}>
      <div className="row">
        <button className="linklike" onClick={toggle} aria-expanded={open} data-testid="source-fields-toggle">
          <strong>{open ? "▾" : "▸"} Other fields</strong></button>
        <span className="faint" style={{ fontSize: 12 }}>{keys.length} field{keys.length === 1 ? "" : "s"} of this line in the corpus
          {textField ? <> (besides <code>{textField}</code>)</> : null}</span>
        <span className="spacer" />
        {open ? <span className="seg">
          <button className={raw ? "" : "on"} onClick={() => setRaw(false)}>Table</button>
          <button className={raw ? "on" : ""} onClick={() => setRaw(true)} data-testid="source-fields-json">JSON</button></span> : null}
      </div>
      {open ? (raw
        ? <pre className="sf-json sf-raw">{JSON.stringify(fields, null, 2)}</pre>
        : <div className="table-wrap sf-table"><table>
            <tbody>{keys.map((k) => (
              <tr key={k} data-field={k}><th className="mono">{k}</th><td><Value v={fields[k]} /></td></tr>))}</tbody>
          </table></div>) : null}
    </div>);
}
