"""
labels.py - the viewer's Labels pages: nli_label.py runs (policy labels per paragraph).

A label run is a folder with summary.json (written by nli_label.py run / redecide, it has a "policy" key) and
<name>.labels.jsonl per input file, or a progress.json while the run is going. Folders are found in the project
folder (one level deep). Nothing here imports torch: the source text is read with nli_models.JsonlSource.
"""
from __future__ import annotations

import collections
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

__all__ = ["LabelRuns"]

ACTIONS = ("untouched", "pass", "kept", "review", "edited", "removed", "error")


def _read_json(p: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class LabelRuns:
    def __init__(self, project: Path, stale_seconds: float = 300.0):
        self.project = Path(project)
        self.stale = stale_seconds
        self.extra: Dict[str, Path] = {}  # runs outside the project folder, named after their dataset
        self._exp_cache: Dict[tuple, Dict[int, Dict[str, Any]]] = {}  # (corpus file, mtime) -> expected per line
        self._nav_cache: Dict[str, tuple] = {}  # run folder -> (stamp, line index for Prev / Next)
        from .expected_rules import Rules
        self.rules = Rules(self.project)  # labels/expected_rules.json: what counts as "same as expected"
        if str(self.project) not in sys.path:
            sys.path.insert(0, str(self.project))

    # ---- finding runs ------------------------------------------------------------------------------
    def _is_run(self, d: Path) -> bool:
        s = d / "summary.json"
        if s.is_file():
            data = _read_json(s) or {}
            return "policy" in data
        p = self._progress_files(d)
        return bool(p) and str(_read_json(p[0]) and _read_json(p[0]).get("command", "")).startswith("nli_label.py")

    @staticmethod
    def _progress_files(d: Path) -> List[Path]:
        """progress.json, or progress.shardKofN.json of a run split with --shard."""
        one = d / "progress.json"
        return [one] if one.is_file() else sorted(d.glob("progress.shard*.json"))

    def roots(self) -> List[Path]:
        """Where runs are looked for: the project folder, then its dataset/ folder (runs moved there)."""
        return [self.project, self.project / "dataset"]

    def is_run_folder(self, d: Path) -> bool:
        try:
            return d.is_dir() and self._is_run(d)
        except OSError:
            return False

    def register(self, dataset: str, d: Path) -> Optional[str]:
        """A dataset's local output folder that is an nli_label.py run -> the run's name on the Labels pages (the
        folder name inside the project folder or its dataset/ folder, else the dataset name); None when it is not a
        label run."""
        d = Path(d)
        if not self.is_run_folder(d):
            return None
        try:
            if any(d.resolve().parent == r.resolve() for r in self.roots()):
                return d.name
        except OSError:
            pass
        self.extra[dataset] = d
        return dataset

    def folder(self, name: str) -> Path:
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise ValueError(f"bad run name '{name}'")
        if name in self.extra:
            return self.extra[name]
        for root in self.roots():  # the project folder first, then dataset/
            d = root / name
            if self.is_run_folder(d):
                return d
        raise KeyError(f"no nli_label.py run '{name}' in {self.project} or its dataset folder")

    def progress(self, d: Path) -> Optional[Dict[str, Any]]:
        parts = []
        for f in self._progress_files(d):
            p = _read_json(f)
            if not p:
                continue
            if p.get("state") == "running":
                try:
                    age = time.time() - f.stat().st_mtime
                except OSError:
                    age = 0
                if age > self.stale:
                    p["state"] = "stale"
                    p["note"] = f"no update for {int(age)} s: the run was probably stopped"
            parts.append(p)
        if not parts:
            return None
        if len(parts) == 1:
            return parts[0]
        # shards: one combined view (running while any shard runs)
        states = [p.get("state") for p in parts]
        state = next((s for s in ("running", "stale", "failed") if s in states), "done")
        return {"state": state, "command": parts[0].get("command"), "shards": len(parts),
                "started": min(p.get("started") or "" for p in parts),
                "updated": max(p.get("updated") or "" for p in parts),
                "files_total": sum(p.get("files_total") or 0 for p in parts),
                "files_done": sum(p.get("files_done") or 0 for p in parts),
                "lines_done": sum(p.get("lines_done") or 0 for p in parts),
                "seconds": max(p.get("seconds") or 0 for p in parts),
                "note": f"{len(parts)} shards: " + ", ".join(f"{p.get('shard')} {p.get('state')}" for p in parts)}

    def list(self) -> Dict[str, Any]:
        runs = []
        seen = set()
        dirs = []
        for root in self.roots():
            try:
                dirs += sorted(root.iterdir())
            except OSError:  # no dataset/ folder
                continue
        for d in dirs:
            if not d.is_dir() or d.name.startswith(".") or d.name in ("viewer", "models", "pkgs", "node_modules",
                                                                       "dataset") or d.name in seen:
                continue
            try:
                if not self._is_run(d):
                    continue
            except OSError:
                continue
            seen.add(d.name)  # the same name in both: the project folder's run is shown
            s = _read_json(d / "summary.json") or {}
            st = s.get("stats") or {}
            runs.append({"name": d.name, "finished": s.get("finished"), "command": s.get("command"),
                         "policy": (s.get("policy") or {}).get("path"), "lines": st.get("lines"),
                         "tokens": st.get("tokens"), "tokens_removed": st.get("tokens_removed"),
                         "docs": st.get("docs") or {}, "redecided": bool(s.get("redecide")),
                         "mode": (s.get("settings") or {}).get("output_mode") or "detail",
                         "unit": (s.get("settings") or {}).get("decision_unit") or "paragraph",
                         "progress": self.progress(d), "folder": str(d.relative_to(self.project))})
        for name, d in self.extra.items():  # dataset outputs outside the project folder
            if any(r["name"] == name for r in runs) or not self.is_run_folder(d):
                continue
            s = _read_json(d / "summary.json") or {}
            st = s.get("stats") or {}
            runs.append({"name": name, "finished": s.get("finished"), "command": s.get("command"),
                         "policy": (s.get("policy") or {}).get("path"), "lines": st.get("lines"),
                         "tokens": st.get("tokens"), "tokens_removed": st.get("tokens_removed"),
                         "docs": st.get("docs") or {}, "redecided": bool(s.get("redecide")),
                         "progress": self.progress(d), "folder": str(d)})
        runs.sort(key=lambda r: (r["progress"] or {}).get("updated") or r["finished"] or "", reverse=True)
        return {"project": str(self.project), "runs": runs}

    # ---- one run -----------------------------------------------------------------------------------
    def run(self, name: str) -> Dict[str, Any]:
        d = self.folder(name)
        s = _read_json(d / "summary.json") or {}
        files = []
        for sp in sorted(d.glob("*.summary.json")):
            fs = _read_json(sp) or {}
            files.append({"name": fs.get("name") or sp.name[:-len(".summary.json")], "input": fs.get("input"),
                          "lines": (fs.get("stats") or {}).get("lines"), "docs": (fs.get("stats") or {}).get("docs"),
                          "seconds": fs.get("seconds")})
        return {"name": name, "summary": s, "files": files, "progress": self.progress(d)}

    def _rows(self, d: Path, file: str) -> Iterator[Dict[str, Any]]:
        found = [q for q in (d / f"{file}.labels.jsonl", d / f"{file}.labels.jsonl.zst") if q.is_file()]
        if not found:
            raise KeyError(f"no labels file for '{file}'")
        p = max(found, key=lambda q: q.stat().st_mtime)  # .jsonl or .jsonl.zst (nli_label.py --compress zst)
        from nli_models import open_text
        with open_text(p) as fh:
            for raw in fh:
                if raw.strip():
                    yield json.loads(raw)

    # ---- comparing two runs of the same corpus (e.g. a run and its redecide with another policy) ---------------
    def label_files(self, d: Path) -> List[str]:
        names = set()
        for q in list(d.glob("*.labels.jsonl")) + list(d.glob("*.labels.jsonl.zst")):
            names.add(q.name.split(".labels.jsonl")[0])
        return sorted(names)

    def compare(self, a: str, b: str, change: Optional[str] = None, offset: int = 0, limit: int = 100) -> Dict[str, Any]:
        """Run a vs run b, line by line and paragraph by paragraph (paragraphs matched by their span). change =
        "old>new" (e.g. "keep>review") keeps only paragraphs with that change; "doc:old>new" the same for documents."""
        da, db = self.folder(a), self.folder(b)
        fa, fb = self.label_files(da), self.label_files(db)
        files = [f for f in fa if f in set(fb)]
        sa, sb = _read_json(da / "summary.json") or {}, _read_json(db / "summary.json") or {}

        def inputs(s: Dict[str, Any]) -> List[str]:
            return sorted(str(x.get("input") or "").replace("\\", "/") for x in (s.get("files") or []))

        notes = []
        if inputs(sa) and inputs(sb) and inputs(sa) != inputs(sb):
            notes.append("the two runs did not read the same input files: only the files with the same name are compared")
        only_a, only_b = [f for f in fa if f not in set(fb)], [f for f in fb if f not in set(fa)]
        tot = {"a": {"docs": collections.Counter(), "paragraphs": collections.Counter()},
               "b": {"docs": collections.Counter(), "paragraphs": collections.Counter()}}
        para_moves: collections.Counter = collections.Counter()
        doc_moves: collections.Counter = collections.Counter()
        items: List[Dict[str, Any]] = []
        lines = changed_lines = 0

        def para(p: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
            if p is None:
                return None
            return {"action": p.get("action"), "reason": p.get("reason"), "labels": p.get("labels") or [],
                    **({"exception": p["exception"]} if p.get("exception") else {})}

        for f in files:
            rows_b = {r.get("line"): r for r in self._rows(db, f)}
            for ra in self._rows(da, f):
                ln = ra.get("line")
                rb = rows_b.get(ln)
                if rb is None:
                    continue
                lines += 1
                tot["a"]["docs"][ra.get("action")] += 1
                tot["b"]["docs"][rb.get("action")] += 1
                pa = {tuple(p["span"]): p for p in ra.get("paragraphs") or []}
                pb = {tuple(p["span"]): p for p in rb.get("paragraphs") or []}
                for p in pa.values():
                    tot["a"]["paragraphs"][p.get("action")] += 1
                for p in pb.values():
                    tot["b"]["paragraphs"][p.get("action")] += 1
                diffs = []
                for span in sorted(set(pa) | set(pb)):
                    x, y = pa.get(span), pb.get(span)
                    ax = x.get("action") if x else "none"
                    ay = y.get("action") if y else "none"
                    if ax != ay:
                        para_moves[f"{ax}>{ay}"] += 1
                        diffs.append({"span": list(span), "a": para(x), "b": para(y), "move": f"{ax}>{ay}"})
                dm = f"{ra.get('action')}>{rb.get('action')}"
                if ra.get("action") != rb.get("action"):
                    doc_moves[dm] += 1
                if not diffs and ra.get("action") == rb.get("action"):
                    continue
                changed_lines += 1
                if change:
                    if change.startswith("doc:"):
                        if dm != change[4:]:
                            continue
                    elif not any(x["move"] == change for x in diffs):
                        continue
                items.append({"file": f, "line": ln, "id": ra.get("id"), "doc": {"a": ra.get("action"), "b": rb.get("action")},
                              "paragraphs": diffs})
        return {"a": a, "b": b, "files": len(files), "only_a": only_a, "only_b": only_b, "notes": notes,
                "policy": {"a": (sa.get("policy") or {}).get("path"), "b": (sb.get("policy") or {}).get("path")},
                "redecide": {"a": sa.get("redecide"), "b": sb.get("redecide")},
                "lines": lines, "changed_lines": changed_lines,
                "totals": {k: {"docs": dict(v["docs"]), "paragraphs": dict(v["paragraphs"])} for k, v in tot.items()},
                "paragraph_moves": dict(para_moves.most_common()), "doc_moves": dict(doc_moves.most_common()),
                "total": len(items), "offset": offset, "items": items[offset:offset + limit]}

    # ---- expected results (test corpora: expected_action / expected_doc_action / expected_paragraphs) ----------
    def _local_source(self, d: Path, file: str) -> Optional[Path]:
        src = (_read_json(d / f"{file}.summary.json") or {}).get("input")
        if not src or "://" in str(src):
            return None
        p = Path(src) if Path(src).is_absolute() else self.project / src
        return p if p.is_file() else None

    def expected(self, d: Path, file: str) -> Dict[int, Dict[str, Any]]:
        """{line: expected fields} from the run's input file; {} for a corpus without expected results. Shortcut for big
        real corpora: a file whose first 3 lines have no expected_action / expected_doc_action counts as having none
        (expected results only on later lines are not seen)."""
        src = self._local_source(d, file)
        if src is None:
            return {}
        try:
            key = (str(src), src.stat().st_mtime)
        except OSError:
            return {}
        if key in self._exp_cache:
            return self._exp_cache[key]
        from nli_models import JsonlSource
        out: Dict[int, Dict[str, Any]] = {}
        try:
            for rec in JsonlSource(str(src)).records():
                data = rec.data if isinstance(rec.data, dict) else {}
                if "expected_action" in data or "expected_doc_action" in data:
                    e = {k: data[k] for k in ("expected_action", "acceptable", "expected_doc_action",
                                              "expected_paragraphs", "note", "case", "clarity", "clarity_reason",
                                              "gate_expected") if k in data}
                    if "expected_paragraphs" in data:
                        e["_text"] = data.get("text") or ""
                    out[rec.line] = e
                elif rec.line >= 3 and not out:
                    break  # no expected results in this corpus
        except Exception:  # noqa: BLE001 - an unreadable corpus simply has no expected results here
            out = {}
        self._exp_cache[key] = out
        return out

    def _same(self, actions, profile: Optional[str] = None) -> set:
        """Every action that counts as one of `actions` (labels/expected_rules.json: aliases, then the profile's
        "same" groups; without the file pass = untouched = none)."""
        return self.rules.same(actions, profile)

    def text_verdict(self, got: str, e: Dict[str, Any], profile: Optional[str] = None) -> Dict[str, Any]:
        """Expected vs got for a case text, got = the line's strictest action."""
        exp = [*str(e["expected_action"]).split(" or "), *(e.get("acceptable") or [])]
        ok = got in self._same(exp, profile)
        why = self.rules.why(got, exp, profile) if ok else ""
        return {"kind": "text", "expected": e["expected_action"], "acceptable": e.get("acceptable") or [],
                "got": got, "ok": ok, "note": e.get("note") or "", **({"rule": why} if why else {}), **self.tags(e)}

    @staticmethod
    def tags(e: Dict[str, Any]) -> Dict[str, Any]:
        """The benchmark's own tags of a line (clarity, clarity_reason, gate_expected), only those it has."""
        return {k: e[k] for k in ("clarity", "clarity_reason", "gate_expected") if e.get(k) is not None}

    @staticmethod
    def clarity_add(stats: Dict[str, Dict[str, int]], v: Dict[str, Any]) -> None:
        """Count a verdict into the per-clarity scores: n / ok, and for every tag how many went to review (the
        audit's measure for ambiguous lines: did the filter send them to a person?)."""
        c = v.get("clarity")
        if not c:
            return
        st = stats.setdefault(str(c), {"n": 0, "ok": 0, "review": 0})
        st["n"] += 1
        st["ok"] += bool(v["ok"])
        st["review"] += v.get("got") == "review"

    def verdict(self, row: Dict[str, Any], e: Dict[str, Any], para_cfg: Dict[str, Any],
                profile: Optional[str] = None) -> Dict[str, Any]:
        """Expected vs got for one line: a case text (strictest paragraph action) or a test document (its document
        action and every paragraph's action)."""
        paras = row.get("paragraphs") or []
        if "expected_action" in e:
            got = row.get("action", "untouched")
            for a in ("remove", "review", "keep", "pass"):
                if any(p.get("action") == a for p in paras):
                    got = a
                    break
            res = self.text_verdict(got, e, profile)
            if e.get("expected_paragraphs"):
                # a benchmark document (long_docs / mixed_docs): the strictest action and every paragraph must match
                res["paragraphs"] = self._para_verdicts(paras, e, para_cfg, profile)
                res["ok"] = res["ok"] and all(p["ok"] for p in res["paragraphs"])
            return res
        got_doc = row.get("action")
        exp_doc = e.get("expected_doc_action")
        res = {"kind": "document", "expected": exp_doc, "acceptable": [],
               "got": got_doc, "ok": got_doc in self._same([exp_doc], profile), "note": "",
               "paragraphs": self._para_verdicts(paras, e, para_cfg, profile), **self.tags(e)}
        res["ok"] = res["ok"] and all(p["ok"] for p in res["paragraphs"])
        return res

    def _para_verdicts(self, paras: List[Dict[str, Any]], e: Dict[str, Any], para_cfg: Dict[str, Any],
                       profile: Optional[str] = None) -> List[Dict[str, Any]]:
        """Expected vs got for every paragraph of a line with expected_paragraphs; [] when the line's text does not
        split into as many paragraphs as expected (then only the line is checked). A paragraph without a row (no
        keyword or marker) got "none"."""
        exp_paras = e.get("expected_paragraphs") or []
        if not exp_paras or not e.get("_text"):
            return []
        from nli_label import split_paragraphs
        spans = split_paragraphs(e["_text"], int(para_cfg.get("min_chars", 200)), int(para_cfg.get("max_chars", 2000)))
        if len(spans) != len(exp_paras):
            return []
        by_span = {tuple(p["span"]): p for p in paras}
        out = []
        for (s0, s1), x in zip(spans, exp_paras):
            p = by_span.get((s0, s1))
            got = p["action"] if p else "none"
            ok = got in self._same([x.get("expected_action"), *(x.get("acceptable") or [])], profile)
            out.append({"span": [s0, s1], "expected": x.get("expected_action"), "acceptable": x.get("acceptable") or [],
                        "note": x.get("note") or "", "got": got, "ok": ok,
                        **{k: x[k] for k in ("label", "clarity", "clarity_reason") if x.get(k) is not None}})
        return out

    def _para_cfg(self, d: Path) -> Dict[str, Any]:
        return ((_read_json(d / "summary.json") or {}).get("policy") or {}).get("paragraphs") or {}

    def _files(self, d: Path) -> List[str]:
        return [sp.name[:-len(".summary.json")] for sp in sorted(d.glob("*.summary.json"))
                if not sp.name.startswith("summary.")]

    def is_simple(self, d: Path) -> bool:
        return ((_read_json(d / "summary.json") or {}).get("settings") or {}).get("output_mode") == "simple"

    def _profile_info(self, profile: Optional[str]) -> Dict[str, Any]:
        info = self.rules.info()
        return {"profile": self.rules.pick(profile), "profiles": list(info["profiles"]), "default": info["default"],
                "notes": {k: v["note"] for k, v in info["profiles"].items()}, "rules_problem": info["problem"]}

    def expected_summary(self, name: str, profile: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Over all files of a run: how many lines match their expected result, and the ones that do not. None when no
        file of the run has expected results (every file is checked, not only the first)."""
        d = self.folder(name)
        files = self._files(d)
        if not any(self.expected(d, f) for f in files):
            return None
        if self.is_simple(d):
            return self.simple_expected(name, profile)
        cfg = self._para_cfg(d)
        n = ok = 0
        wrong = []
        by_clarity: Dict[str, Dict[str, int]] = {}
        para = {"n": 0, "ok": 0, "lines": 0}
        for f in files:
            exp = self.expected(d, f)
            if not exp:
                continue
            for r in self._rows(d, f):
                e = exp.get(r.get("line"))
                if e is None:
                    continue
                v = self.verdict(r, e, cfg, profile)
                n += 1
                ok += bool(v["ok"])
                self.clarity_add(by_clarity, v)
                if v.get("paragraphs"):
                    para["lines"] += 1
                    para["n"] += len(v["paragraphs"])
                    para["ok"] += sum(1 for p in v["paragraphs"] if p["ok"])
                if not v["ok"]:
                    wrong.append({"file": f, "line": r.get("line"), "id": r.get("id"), "expected": v["expected"],
                                  "acceptable": v["acceptable"], "got": v["got"], "note": v["note"] or e.get("note", ""),
                                  "paragraphs_wrong": sum(1 for p in v.get("paragraphs", []) if not p["ok"]),
                                  **self.tags(e)})
        return {"n": n, "ok": ok, "wrong": wrong, **self._profile_info(profile),
                **({"by_clarity": by_clarity} if by_clarity else {}),
                **({"paragraphs": para} if para["lines"] else {})}

    def expected_profiles(self, name: str) -> Optional[Dict[str, Any]]:
        """n / ok of a run under every profile (the preview on the rules editor)."""
        out = {}
        for prof in self.rules.profiles():
            s = self.expected_summary(name, prof)
            if s is None:
                return None
            out[prof] = {"n": s["n"], "ok": s["ok"]}
        return {"run": name, "profiles": out, "default": self.rules.default()}

    # ---- expected results of a simple-mode run (line level, from the decisions file) ----------------------------
    def _simple_got_fn(self, d: Path):
        """A function decisions row -> the line's strictest action (remove / review / keep / pass / untouched / error).
        Read from the row's paragraphs field (strictest paragraph action), else its level field, else its decision
        field (line unit: the line's decision; paragraph unit: the document action mapped like
        nli_simple.ACTION_LEVEL)."""
        import nli_simple
        s = _read_json(d / "summary.json") or {}
        nm = self._schema_names(s)
        f_par, f_lvl, f_dec = nm.get("paragraphs"), nm.get("level"), nm.get("decision")

        def got(r: Dict[str, Any]) -> str:
            if f_par and isinstance(r.get(f_par), list) and r.get(f_par):
                acts = {p[2] for p in r[f_par] if isinstance(p, list) and len(p) > 2}
                for a in ("remove", "review", "keep", "pass"):
                    if a in acts:
                        return a
            if f_lvl and r.get(f_lvl):
                return str(r[f_lvl])
            if f_dec and r.get(f_dec):
                v = str(r[f_dec])
                return nli_simple.ACTION_LEVEL.get(v, v)
            return "?"
        return got

    def _absent(self, s: Dict[str, Any]):
        """(what a line without a row counts as, the include values left out)."""
        include = set(((s.get("schema") or {}).get("include")) or ["remove", "review", "keep", "pass", "untouched",
                                                                     "error"])
        missing = [a for a in ("remove", "review", "keep", "pass", "untouched", "error") if a not in include]
        absent = "untouched" if "untouched" in missing else (missing[0] if len(missing) == 1 else "not in output")
        return absent, missing

    def simple_expected(self, name: str, profile: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Expected vs result of a simple-mode run, at line level: each corpus line with expected_action against its
        row's strictest action (lines without a row: see _absent)."""
        d = self.folder(name)
        s = _read_json(d / "summary.json") or {}
        st = s.get("settings") or {}
        nm = self._schema_names(s)
        info = dict(self._profile_info(profile), simple=True, unit=st.get("decision_unit") or "paragraph")
        if not nm.get("line"):
            return {"n": 0, "ok": 0, "wrong": [], **info,
                    "problem": "the run's schema has no line field (from: line), so its rows cannot be matched to the "
                               "corpus lines: add {\"name\": \"ln\", \"from\": \"line\"} to the schema"}
        if not (nm.get("level") or nm.get("decision") or nm.get("paragraphs")):
            return {"n": 0, "ok": 0, "wrong": [], **info,
                    "problem": "the run's schema has no decision / level field: nothing to compare"}
        absent, missing = self._absent(s)
        got_of = self._simple_got_fn(d)
        n = ok = 0
        wrong = []
        by_clarity: Dict[str, Dict[str, int]] = {}
        for f in self._files(d):
            exp = self.expected(d, f)
            if not exp:
                continue
            seen: Dict[int, Dict[str, Any]] = {}
            p = self._simple_file(d, f, st.get("decisions_file") or "decisions")
            if p is not None:
                for r in self._jsonl(p):
                    if r.get(nm["line"]) in exp:
                        seen[r[nm["line"]]] = r
            for line, e in sorted(exp.items()):
                if "expected_action" not in e:
                    continue  # test documents: simple runs are checked at line level only
                r = seen.get(line)
                got = got_of(r) if r is not None else absent
                v = self.text_verdict(got, e, profile)
                n += 1
                ok += bool(v["ok"])
                self.clarity_add(by_clarity, v)
                if not v["ok"]:
                    wrong.append({"file": f, "line": line, "id": (r or {}).get(nm.get("id") or "id"),
                                  "expected": v["expected"], "acceptable": v["acceptable"], "got": got,
                                  "note": v["note"], "paragraphs_wrong": 0, **({"no_row": True} if r is None else {}),
                                  **self.tags(e)})
        return {"n": n, "ok": ok, "wrong": wrong, **info, **({"by_clarity": by_clarity} if by_clarity else {}),
                **({"note": f"lines without a row (the schema's include leaves out {', '.join(missing)}) count as "
                            f"'{absent}'"} if missing else {})}

    def docs(self, name: str, file: str, action: Optional[str] = None, label: Optional[str] = None,
             para_action: Optional[str] = None, gated: bool = True, offset: int = 0, limit: int = 50,
             expect: Optional[str] = None, profile: Optional[str] = None,
             clarity: Optional[str] = None, exp_is: Optional[str] = None,
             got_is: Optional[str] = None) -> Dict[str, Any]:
        """exp_is / got_is: only the lines whose expected action / got (the action the expected check compares) is
        this; "pairs" counts the file's lines per expected -> got (with how many are as expected), for the filters."""
        d = self.folder(name)
        counts: Dict[str, int] = {}
        clarities: Dict[str, int] = {}
        pairs: Dict[str, Dict[str, Any]] = {}
        out, total = [], 0
        exp = self.expected(d, file)
        cfg = self._para_cfg(d) if exp else {}
        exp_n = exp_ok = 0
        for r in self._rows(d, file):
            v = self.verdict(r, exp[r.get("line")], cfg, profile) if r.get("line") in exp else None
            if v is not None:
                exp_n += 1
                exp_ok += bool(v["ok"])
                if v.get("clarity"):
                    clarities[v["clarity"]] = clarities.get(v["clarity"], 0) + 1
                if not clarity or v.get("clarity") == clarity:
                    pk = f"{v['expected']}\u2192{v['got']}"
                    pr = pairs.setdefault(pk, {"expected": v["expected"], "got": v["got"], "n": 0, "ok": 0})
                    pr["n"] += 1
                    pr["ok"] += bool(v["ok"])
            if clarity and (v is None or v.get("clarity") != clarity):
                continue
            if exp_is and (v is None or str(v["expected"]) != exp_is):
                continue
            if got_is and (v is None or str(v["got"]) != got_is):
                continue
            if expect in ("wrong", "right"):
                if v is None or v["ok"] != (expect == "right"):
                    continue
            elif gated and not r.get("gate") and v is None:
                continue
            counts[r.get("action", "?")] = counts.get(r.get("action", "?"), 0) + 1
            if action and r.get("action") != action:
                continue
            paras = r.get("paragraphs") or []
            if label and label not in (r.get("labels") or []):
                continue
            if para_action and not any(p.get("action") == para_action for p in paras):
                continue
            total += 1
            if offset <= total - 1 < offset + limit:
                pa: Dict[str, int] = {}
                for p in paras:
                    pa[p["action"]] = pa.get(p["action"], 0) + 1
                out.append({"line": r.get("line"), "id": r.get("id"), "action": r.get("action"),
                            "labels": r.get("labels") or [], "flags": r.get("flags") or [],
                            "tokens": r.get("tokens"), "tokens_removed": r.get("tokens_removed"),
                            "paragraphs": pa, "rewrites": r.get("rewrites", 0),
                            "keywords": sorted({h["kw"] for h in r.get("hits") or [] if not h.get("rule")})[:8],
                            **({"expect": v} if v is not None else {})})
        return {"rows": out, "total": total, "counts": counts, "offset": offset, "limit": limit,
                **({"expected": {"n": exp_n, "ok": exp_ok}} if exp else {}),
                **({"clarities": clarities} if clarities else {}),
                **({"pairs": sorted(pairs.values(), key=lambda x: (-x["n"], str(x["expected"]), str(x["got"])))}
                   if pairs else {})}

    def clean_view(self, d: Path, file: str, row: Dict[str, Any], text_field: str,
                   settings: Dict[str, Any]) -> Dict[str, Any]:
        """The document as it is in <file>.clean.jsonl[.zst]: its text, the place names rewritten in it (positions in
        that text), or "dropped". The clean file has no line numbers: a document's place in it is its line number minus
        the documents before it that were dropped (removed / error), checked against the id when there is one."""
        found = [q for q in (d / f"{file}.clean.jsonl", d / f"{file}.clean.jsonl.zst") if q.is_file()]
        out: Dict[str, Any] = {"available": bool(found), "review_as": settings.get("review_as") or "keep"}
        if not found:
            return out
        line = row.get("line")
        if row.get("action") in ("removed", "error"):
            return dict(out, dropped=True)
        index = 0
        for r in self._rows(d, file):
            if r.get("line") == line:
                break
            if r.get("action") not in ("removed", "error"):
                index += 1
        from nli_models import JsonlSource
        clean_path = max(found, key=lambda q: q.stat().st_mtime)
        rec = None
        for k, rr in enumerate(JsonlSource(str(clean_path)).records()):
            if k == index:
                rec = rr
                break
        if rec is None:
            return dict(out, problem="the clean copy has fewer documents than expected")
        if row.get("id") is not None and rec.get("id") is not None and rec.get("id") != row.get("id"):
            return dict(out, problem=f"the clean copy's document {index + 1} has id {rec.get('id')}, not {row.get('id')}")
        t = rec.get(text_field)
        changes = []
        rw = [q for q in (d / f"{file}.rewrites.jsonl", d / f"{file}.rewrites.jsonl.zst") if q.is_file()]
        if rw and row.get("rewrites"):
            from nli_models import open_text
            with open_text(max(rw, key=lambda q: q.stat().st_mtime)) as fh:
                for raw in fh:
                    c = json.loads(raw) if raw.strip() else {}
                    if c.get("line") == line:
                        changes.append(c)
        spans, shift = [], 0
        for c in sorted(changes, key=lambda c: c["start"]):  # "start" is before the renaming: shift onto the result
            s0 = c["start"] + shift
            spans.append({"start": s0, "end": s0 + len(c["new"]), "old": c["old"], "new": c["new"]})
            shift += len(c["new"]) - len(c["old"])
        return dict(out, dropped=False, text=t if isinstance(t, str) else None, rewrites=spans)

    def keywords_now(self, name: str, file: str, line: int) -> Dict[str, Any]:
        """A line scanned again with today's keyword files (no model): which paragraphs nli_label.py would check now
        (a keyword hit not excluded by the rules, a marker or a narrative keyword) next to the ones the run checked.
        The run's recorded policy is used (its keywords_file names the lists, read as they are now)."""
        import nli_label
        d = self.folder(name)
        s = _read_json(d / "summary.json") or {}
        row = next((r for r in self._rows(d, file) if r.get("line") == line), None)
        if row is None:
            raise KeyError(f"no line {line} in {file}")
        text, problem, _ = self.source_text(d, file, line)
        if not isinstance(text, str):
            return {"available": False, "problem": problem or "the source text is not available", "paragraphs": []}
        pol_path = (s.get("policy") or {}).get("path")
        if s.get("policy_data"):
            pol = nli_label.Policy(s["policy_data"], pol_path)
        elif pol_path:
            p = Path(pol_path) if Path(pol_path).is_absolute() else self.project / pol_path
            pol = nli_label.Policy.load(str(p))
        else:
            raise ValueError("the run recorded no policy")
        matcher, rules, markers = nli_label.build_matchers(pol)
        narr = nli_label.build_narrative_matcher(pol)
        hits = matcher.find(text)
        if rules is not None and hits and (s.get("settings") or {}).get("rules", True):
            rules.apply(text, hits)
        open_hits = [h for h in hits if not h.rule]
        marks = markers.find(text) if markers is not None else []
        nks = narr.find(text) if narr is not None else []
        then = {tuple(p["span"]): p for p in row.get("paragraphs") or []}
        paras = []
        for k, (a, b) in enumerate(nli_label.split_paragraphs(text, pol.min_chars, pol.max_chars)):
            fo = getattr(matcher, "form_of", {})
            kws = sorted({(f"{matcher.keywords[h.kw]} (form of {fo[h.kw]})" if h.kw in fo else matcher.keywords[h.kw])
                          if h.kw is not None else text[h.start:h.end] for h in open_hits if a <= h.start < b})
            excluded = sorted({f"{text[h.start:h.end]} ({h.rule})" for h in hits if h.rule and a <= h.start < b})
            mk = sorted({text[m.start:m.end] for m in marks if a <= m.start < b})
            nk = sorted({text[m.start:m.end] for m in nks if a <= m.start < b})
            old = then.get((a, b))
            now = bool(kws or mk or nk)
            paras.append({"n": k + 1, "span": [a, b], "checked_then": old is not None,
                          "action_then": old.get("action") if old else None, "checked_now": now,
                          "keywords": kws, "markers": mk, "narrative": nk, "excluded": excluded,
                          "preview": text[a:b][:140]})
        files = [str(f).replace("\\", "/") for f in pol.keywords_files]
        return {"available": True, "problem": problem, "paragraphs": paras, "keywords_files": files,
                "policy": pol_path, "new": [p["n"] for p in paras if p["checked_now"] and not p["checked_then"]],
                "lost": [p["n"] for p in paras if p["checked_then"] and not p["checked_now"]],
                "spans_match": all(tuple(p["span"]) in {tuple(x["span"]) for x in paras} for p in then.values())}

    @staticmethod
    def other_fields(data: Any, text_field: str) -> Dict[str, Any]:
        """Every field of a corpus line except its text, in the line's order (shown under the text)."""
        return {k: v for k, v in data.items() if k != text_field} if isinstance(data, dict) else {}

    def source_text(self, d: Path, file: str, line: int, fields_out: Optional[Dict[str, Any]] = None) -> tuple:
        """(text, problem, input as stored) of one line of a run's input file; fields_out (a dict) gets the line's other
        fields."""
        s = _read_json(d / "summary.json") or {}
        fs = _read_json(d / f"{file}.summary.json") or {}
        text, problem = None, None
        src = fs.get("input")
        tf = (s.get("settings") or {}).get("text_field") or "text"
        is_url = bool(src) and "://" in str(src)
        if is_url and not fs.get("reopen"):
            return None, ("the input is on a server and was given with a literal password, which is never stored: run "
                          "with the password in an environment variable to see the text here"), src
        if src:
            try:
                from nli_models import JsonlSource, expand_inputs
                source = expand_inputs([fs["reopen"]])[0] if is_url else \
                    str(Path(src) if Path(src).is_absolute() else self.project / src)
                for rec in JsonlSource(source).records():
                    if rec.line == line:
                        t = rec.get(tf)
                        text = t if isinstance(t, str) else None
                        if fields_out is not None:
                            fields_out.update(self.other_fields(rec.data, tf))
                        break
            except Exception as exc:  # noqa: BLE001 - shown on the page
                from nli_storage import mask_uri
                problem = mask_uri(f"cannot read {src}: {exc}")
        return text, problem, src

    # ---- simple-mode runs (--output-mode simple): the decisions file, one row per line, shaped by the schema -----
    def _schema_names(self, s: Dict[str, Any]) -> Dict[str, str]:
        """source -> the field name the run's schema gave it (line, decision, level, reason_text, keyword_counts ...)."""
        out: Dict[str, str] = {}
        for f in (s.get("schema") or {}).get("fields") or []:
            out.setdefault(str(f.get("from")), str(f.get("name")))
        return out

    def _simple_file(self, d: Path, file: str, kind: str) -> Optional[Path]:
        found = [q for q in (d / f"{file}.{kind}.jsonl", d / f"{file}.{kind}.jsonl.zst") if q.is_file()]
        return max(found, key=lambda q: q.stat().st_mtime) if found else None

    def _jsonl(self, p: Path) -> Iterator[Dict[str, Any]]:
        from nli_models import open_text
        with open_text(p) as fh:
            for raw in fh:
                if raw.strip():
                    yield json.loads(raw)

    def simple_rows(self, name: str, file: str, decision: Optional[str] = None, reason: Optional[str] = None,
                    keyword: Optional[str] = None, offset: int = 0, limit: int = 50,
                    expect: Optional[str] = None, profile: Optional[str] = None) -> Dict[str, Any]:
        d = self.folder(name)
        s = _read_json(d / "summary.json") or {}
        st = s.get("settings") or {}
        if st.get("output_mode") != "simple":
            raise ValueError(f"{name} is not a simple-mode run")
        kind = st.get("decisions_file") or "decisions"
        p = self._simple_file(d, file, kind)
        if p is None:
            raise KeyError(f"no {kind} file for '{file}'")
        nm = self._schema_names(s)
        f_dec, f_rsn, f_kw = nm.get("decision"), nm.get("reason_text") or nm.get("reason"), nm.get("keyword_counts")
        f_ln, f_lvl = nm.get("line"), nm.get("level")
        decisions: collections.Counter = collections.Counter()
        reasons: collections.Counter = collections.Counter()
        keywords: collections.Counter = collections.Counter()
        out, total = [], 0
        exp = self.expected(d, file) if f_ln else {}
        got_of = self._simple_got_fn(d) if exp else None
        exp_n = exp_ok = 0
        for r in self._jsonl(p):
            v = None
            e = exp.get(r.get(f_ln)) if exp else None
            if e is not None and "expected_action" in e:
                v = self.text_verdict(got_of(r), e, profile)
                exp_n += 1
                exp_ok += bool(v["ok"])
            if expect in ("wrong", "right") and (v is None or v["ok"] != (expect == "right")):
                continue
            dv = r.get(f_lvl) if f_lvl and r.get(f_lvl) is not None else r.get(f_dec) if f_dec else None
            rv = r.get(f_rsn) if f_rsn else None
            kv = r.get(f_kw) if f_kw else None
            decisions[str(dv)] += 1
            reasons[str(rv)] += 1
            if isinstance(kv, dict):
                keywords.update({k: 1 for k in kv})
            if decision and str(dv) != decision:
                continue
            if reason and str(rv) != reason:
                continue
            if keyword and not (isinstance(kv, dict) and keyword in kv):
                continue
            total += 1
            if offset <= total - 1 < offset + limit:
                out.append({"row": r, "line": r.get(f_ln) if f_ln else None, "decision": dv, "reason": rv,
                            "keywords": kv if isinstance(kv, dict) else {}, **({"expect": v} if v is not None else {})})
        return {"file": file, "rows": out, "total": total, "offset": offset, "limit": limit,
                "counts": {"decision": dict(decisions.most_common()), "reason": dict(reasons.most_common()),
                           "keyword": dict(keywords.most_common(60))},
                "fields": nm, "evidence": st.get("evidence") or "none",
                "can_open": bool(f_ln), "unit": st.get("decision_unit") or "paragraph",
                **({"expected": {"n": exp_n, "ok": exp_ok, "rows_only": True}} if exp else {})}

    def simple_line(self, name: str, file: str, line: int, profile: Optional[str] = None) -> Dict[str, Any]:
        d = self.folder(name)
        s = _read_json(d / "summary.json") or {}
        st = s.get("settings") or {}
        nm = self._schema_names(s)
        row = None
        p = self._simple_file(d, file, st.get("decisions_file") or "decisions")
        if p is not None and nm.get("line"):
            row = next((r for r in self._jsonl(p) if r.get(nm["line"]) == line), None)
        ev = None
        evp = self._simple_file(d, file, "evidence")
        if evp is not None:
            ev = next((r for r in self._jsonl(evp) if r.get("line") == line), None)
        source_fields: Dict[str, Any] = {}
        text, problem, src = self.source_text(d, file, line, source_fields)
        e = self.expected(d, file).get(line)
        expect = None
        if e is not None and "expected_action" in e:
            got = self._simple_got_fn(d)(row) if row is not None else self._absent(s)[0]
            expect = self.text_verdict(got, e, profile)
        hits: List[Dict[str, Any]] = []
        if text and s.get("policy_data"):
            try:
                import nli_label
                pol = nli_label.Policy(s["policy_data"], (s.get("policy") or {}).get("path"))
                matcher, _, markers = nli_label.build_matchers(pol)
                hits = [{"start": h.start, "end": h.end, "kw": matcher.keywords[h.kw] if h.kw is not None else None}
                        for h in matcher.find(text)]
                if markers is not None:
                    hits += [{"start": h.start, "end": h.end, "kw": markers.keywords[h.kw] if h.kw is not None else None,
                              "marker": True} for h in markers.find(text)]
            except Exception as exc:  # noqa: BLE001 - only the highlighting is missing
                problem = problem or f"keywords not highlighted: {exc}"
        return {"name": name, "file": file, "line": line, "input": src, "row": row, "evidence": ev, "text": text,
                "source_fields": source_fields, "text_field": st.get("text_field") or "text",
                **({"expect": expect} if expect is not None else {}),
                "problem": problem, "hits": sorted(hits, key=lambda h: h["start"]),
                "policy": {"labels": (s.get("policy") or {}).get("labels") or {}, "run_if": (s.get("policy") or {}).get("run_if") or {},
                           "conflict": (s.get("policy") or {}).get("conflict")},
                "policy_data": s.get("policy_data"), "policy_path": (s.get("policy") or {}).get("path"),
                "settings": st}

    def schema_preview(self, name: str, schema_data: Dict[str, Any], file: Optional[str], limit: int) -> Dict[str, Any]:
        """Rows an (edited) schema would give, from a detail run's labels rows. keyword_hint here counts the hits the
        labels row keeps (at most 50 per line); a real run counts every hit."""
        import nli_simple
        sc = nli_simple.Schema(schema_data, "preview")
        d = self.folder(name)
        s = _read_json(d / "summary.json") or {}
        files = self.label_files(d)
        if not files:
            raise ValueError(f"{name} has no labels files (a simple-mode run cannot be previewed: pick a detail run)")
        f = file if file in files else files[0]
        info = {k: {"level": v.get("level"), "decision": v.get("decision")}
                for k, v in ((s.get("policy") or {}).get("labels") or {}).items()}
        rows, read, included = [], 0, 0
        evidence = 0
        for r in self._rows(d, f):
            read += 1
            counts: Dict[str, int] = collections.Counter(str(h.get("kw") or "").lower() for h in r.get("hits") or [])
            for m in r.get("markers") or []:
                counts[str(m).lower()] += 1
            out = nli_simple.build_row(sc, r, f, info, dict(counts))
            if out is not None:
                included += 1
                if len(rows) < limit:
                    rows.append(out)
            if nli_simple.evidence_row(sc, r) is not None:
                evidence += 1
            if read >= 5000:
                break
        return {"run": name, "file": f, "files": files, "rows": rows, "read": read, "included": included,
                "evidence_rows": evidence, "unit": (s.get("settings") or {}).get("decision_unit") or "paragraph"}

    # ---- stepping through a run's lines (the Experiment page's Prev / Next) ----------------------------------
    NAV_ACTIONS = ("remove", "review", "keep", "pass")

    def nav_index(self, name: str) -> Dict[str, Any]:
        """Every line of a run, per file in order: [line, the line's strictest action, {profile: as expected?} or None].
        Detail runs: the labels rows; simple runs: the decisions rows and the expected lines (no row = see _absent).
        Cached until a file of the run or the expected rules change."""
        d = self.folder(name)
        files = self._files(d) or self.label_files(d)
        stamp = []
        for q in sorted(d.glob("*")):
            try:
                stamp.append((q.name, q.stat().st_mtime_ns))
            except OSError:
                pass
        profiles = self.rules.profiles()
        key = (str(d), tuple(stamp), json.dumps(self.rules.load(), sort_keys=True, default=str))
        hit = self._nav_cache.get(str(d))
        if hit and hit[0] == key:
            return hit[1]
        out_files = []
        simple = self.is_simple(d)
        for f in files:
            exp = self.expected(d, f)
            rows: List[list] = []

            def verdicts(got: str, e: Optional[Dict[str, Any]], r: Optional[Dict[str, Any]], cfg: Dict[str, Any]):
                if e is None:
                    return None
                if simple or "expected_action" in e:
                    if "expected_action" not in e:
                        return None
                    return {p: bool(self.text_verdict(got, e, p)["ok"]) for p in profiles}
                return {p: bool(self.verdict(r or {}, e, cfg, p)["ok"]) for p in profiles}

            if simple:
                s_ = _read_json(d / "summary.json") or {}
                nm = self._schema_names(s_)
                if not nm.get("line"):
                    continue
                got_of = self._simple_got_fn(d)
                absent, _ = self._absent(s_)
                seen: Dict[int, Dict[str, Any]] = {}
                p = self._simple_file(d, f, (s_.get("settings") or {}).get("decisions_file") or "decisions")
                if p is not None:
                    for r in self._jsonl(p):
                        ln = r.get(nm["line"])
                        if isinstance(ln, int):
                            seen[ln] = r
                for ln in sorted(set(seen) | set(exp)):
                    r = seen.get(ln)
                    got = got_of(r) if r is not None else absent
                    rows.append([ln, got, verdicts(got, exp.get(ln), r, {}), (exp.get(ln) or {}).get("clarity"),
                                 self._exp_action(exp.get(ln))])
            else:
                cfg = self._para_cfg(d) if exp else {}
                try:
                    it = list(self._rows(d, f))
                except KeyError:
                    continue
                for r in it:
                    ln = r.get("line")
                    if not isinstance(ln, int):
                        continue
                    paras = r.get("paragraphs") or []
                    got = r.get("action", "untouched")
                    for a in self.NAV_ACTIONS:
                        if any(p.get("action") == a for p in paras):
                            got = a
                            break
                    rows.append([ln, got, verdicts(got, exp.get(ln), r, cfg), (exp.get(ln) or {}).get("clarity"),
                                 self._exp_action(exp.get(ln))])
                rows.sort(key=lambda x: x[0])
            out_files.append({"file": f, "rows": rows, "expected": bool(exp)})
        idx = {"run": name, "files": out_files, "profiles": profiles, "simple": simple,
               "clarities": sorted({r[3] for f in out_files for r in f["rows"] if len(r) > 3 and r[3]})}
        self._nav_cache[str(d)] = (key, idx)
        return idx

    @staticmethod
    def _exp_action(e: Optional[Dict[str, Any]]) -> Optional[str]:
        if not e:
            return None
        v = e.get("expected_action", e.get("expected_doc_action"))
        return str(v) if v is not None else None

    @staticmethod
    def _nav_match(row: list, crit: List[str]) -> bool:
        if not crit or "all" in crit:
            return True
        line, act, ver = row[0], row[1], row[2]
        tag = row[3] if len(row) > 3 else None
        exp_act = row[4] if len(row) > 4 else None
        for c in crit:
            if c == act:
                return True
            if c.startswith("clarity:") and tag and tag == c[8:]:
                return True
            if c.startswith("eg:"):   # eg:<expected>:<got>, an empty part = any (the run page's Expected / Got filters)
                want_e, _, want_g = c[3:].partition(":")
                if exp_act is not None and (not want_e or exp_act == want_e) and (not want_g or act == want_g):
                    return True
            if c.startswith("wrong:") and ver is not None and ver.get(c[6:]) is False:
                return True
        return False

    def nav(self, name: str, file: str, line: int, crit: List[str], direction: str = "none") -> Dict[str, Any]:
        """Where `file` / `line` is in the run, and (direction next / prev) the next / previous line matching any of
        `crit` (all, remove, review, keep, pass, wrong:<profile>, clarity:<tag>, eg:<expected>:<got>), going on into
        the next / previous file."""
        idx = self.nav_index(name)
        files = idx["files"]
        names = [f["file"] for f in files]
        if file not in names:
            raise KeyError(f"no file '{file}' in run {name}")
        fi = names.index(file)
        flat = [(i, j) for i, f in enumerate(files) for j, row in enumerate(f["rows"])]
        lines = [r[0] for r in files[fi]["rows"]]
        # the current position: the row of this line, else where it would be
        cj = next((j for j, ln in enumerate(lines) if ln >= line), len(lines))
        exact = cj < len(lines) and lines[cj] == line
        target = None
        if direction in ("next", "prev"):
            pos = sum(len(f["rows"]) for f in files[:fi]) + cj
            seq = range(pos + (1 if exact else 0), len(flat)) if direction == "next" else range(pos - 1, -1, -1)
            for k in seq:
                i, j = flat[k]
                if self._nav_match(files[i]["rows"][j], crit):
                    target = {"file": names[i], "line": files[i]["rows"][j][0]}
                    break
        # the position report (of the target when there is one, else of the current line)
        tf, tl = (target["file"], target["line"]) if target else (file, line)
        ti = names.index(tf)
        trows = files[ti]["rows"]
        tj = next((j for j, r in enumerate(trows) if r[0] == tl), None)
        m_file = [r[0] for r in trows if self._nav_match(r, crit)]
        m_total = sum(1 for f in files for r in f["rows"] if self._nav_match(r, crit))
        cur = trows[tj] if tj is not None else None
        return {"target": target, "direction": direction,
                "pos": {"file": tf, "line": tl, "file_index": ti + 1, "files": len(files),
                        "line_index": (tj + 1) if tj is not None else None, "lines_in_file": len(trows),
                        "lines_total": len(flat), "match_index": (m_file.index(tl) + 1) if tl in m_file else None,
                        "matches_in_file": len(m_file), "matches_total": m_total,
                        "action": cur[1] if cur else None, "expected": cur[2] if cur else None,
                        "clarity": cur[3] if cur and len(cur) > 3 else None},
                "profiles": idx["profiles"], "has_expected": any(f["expected"] for f in files),
                "clarities": idx.get("clarities", []),
                "crit": crit}

    def doc(self, name: str, file: str, line: int, profile: Optional[str] = None) -> Dict[str, Any]:
        d = self.folder(name)
        row = next((r for r in self._rows(d, file) if r.get("line") == line), None)
        if row is None:
            raise KeyError(f"line {line} not in {file}")
        s = _read_json(d / "summary.json") or {}
        fs = _read_json(d / f"{file}.summary.json") or {}
        text, problem = None, None
        source_fields: Dict[str, Any] = {}
        src = fs.get("input")
        tf = (s.get("settings") or {}).get("text_field") or "text"
        is_url = bool(src) and "://" in str(src)
        if is_url and not fs.get("reopen"):
            problem = ("the input is on a server and was given with a literal password, which is never stored: run "
                       "with the password in an environment variable (sftp://user:${NLI_CORPUS_PASSWORD}@host/...) "
                       "to see the text here")
            src = None
        if src:
            try:
                from nli_models import JsonlSource, expand_inputs  # project module; no torch at import
                if is_url:  # the ${VAR} form: the viewer's environment must have the variable
                    source = expand_inputs([fs["reopen"]])[0]
                else:
                    source = str(Path(src) if Path(src).is_absolute() else self.project / src)
                for rec in JsonlSource(source).records():
                    if rec.line == line:
                        t = rec.get(tf)
                        text = t if isinstance(t, str) else None
                        source_fields = self.other_fields(rec.data, tf)
                        break
            except Exception as exc:  # noqa: BLE001 - shown on the page
                from nli_storage import mask_uri
                problem = mask_uri(f"cannot read {src}: {exc}")
        if text == "" and row.get("paragraphs"):
            problem = "the source document is empty now (removed after the run, e.g. by content screening)"
            text = None
        elif text is not None and row.get("paragraphs"):
            s_end = max(p["span"][1] for p in row["paragraphs"])
            if s_end > len(text):
                problem = "the source text changed since the run (spans do not fit): the text is not shown"
                text = None
        pol = s.get("policy") or {}
        clean = self.clean_view(d, file, row, tf, s.get("settings") or {})
        e = self.expected(d, file).get(line)
        expect = self.verdict(row, e, pol.get("paragraphs") or {}, profile) if e is not None else None
        return {"name": name, "file": file, "input": src, "row": row, "text": text, "problem": problem,
                "source_fields": source_fields, "text_field": tf,
                **({"expect": expect} if expect is not None else {}),
                "clean": clean,
                "policy": {"labels": pol.get("labels") or {}, "run_if": pol.get("run_if") or {},
                           "conflict": pol.get("conflict")},
                "policy_path": pol.get("path"),
                "settings": s.get("settings") or {}}
