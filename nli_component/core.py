"""TextFilter: init once with a policy (+ keywords, hypotheses, settings), then decide texts.

The answer for a text (Decision.action), from nli_label.py's document action:
    remove   something is removed: a paragraph is cut ("edited") or the whole text is dropped ("removed")
    review   nothing removed, a paragraph goes to human review
    flag     nothing removed or reviewed, but a label with "decision": "flag" is positive
    keep     everything else: kept, passed (gate closed) or untouched (no keyword / marker)
Two ways to run the models, chosen at init: models="local" loads them in this process (needs torch + transformers
and the model weights); models="http://host:8100" sends the texts to a running nli_playground.py (no torch here).
A scorer object (score(premises, hypotheses) -> [(score, ...)]) can be given instead, e.g. for tests.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

# the engine modules sit next to this package (repository) or are installed with it (pip)
_HERE = Path(__file__).resolve().parent.parent
if str(_HERE) not in sys.path and (_HERE / "nli_label.py").is_file():
    sys.path.insert(0, str(_HERE))

import nli_label  # noqa: E402
from nli_models import Record  # noqa: E402

ACTIONS = ("keep", "remove", "review", "flag")
_FILE_KEYS = ("place_names_file", "place_name_exceptions_file", "company_names_file", "non_english_file")
REMOTE_MAX_TEXTS = 20          # nli_playground.py's limits per request
REMOTE_MAX_CHARS = 20000


@dataclass
class Decision:
    """The answer for one text."""
    action: str                                  # keep | remove | review | flag
    reason: str                                  # why, in a few words (e.g. "remove_label: hostility_ukrainians")
    document: str                                # nli_label.py's document action: untouched pass kept review edited removed
    labels: List[str] = field(default_factory=list)       # positive labels (all paragraphs)
    flags: List[str] = field(default_factory=list)        # positive "flag" labels
    paragraphs: List[Dict[str, Any]] = field(default_factory=list)  # checked paragraphs: span, text, action, reason, labels
    clean_text: Optional[str] = None             # the text without the removed paragraphs (None: dropped as a whole)
    row: Dict[str, Any] = field(default_factory=dict)     # nli_label.py's full labels row (scores, hits, levels ...)

    def to_dict(self) -> Dict[str, Any]:
        return {"action": self.action, "reason": self.reason, "document": self.document, "labels": self.labels,
                "flags": self.flags, "paragraphs": self.paragraphs, "clean_text": self.clean_text}


def action_of(row: Dict[str, Any]) -> str:
    """keep / remove / review / flag from a labels row (see the module doc)."""
    doc = row.get("action", "untouched")
    if doc in ("removed", "edited"):
        return "remove"
    if doc == "review":
        return "review"
    if row.get("flags"):
        return "flag"
    return "keep"


def _reason(row: Dict[str, Any]) -> str:
    doc = row.get("action", "untouched")
    if doc == "untouched":
        return "no keyword or marker"
    if action_of(row) == "flag":
        return f"flag_label: {', '.join(row.get('flags') or [])}"
    paras = row.get("paragraphs") or []
    order = {"remove": 4, "review": 3, "keep": 2, "pass": 1}
    best = max(paras, key=lambda p: order.get(p.get("action"), 0), default=None)
    if doc == "removed" and row.get("removed_by"):
        return f"removed as a whole ({row['removed_by']})"
    if best is None:
        return doc
    why = best.get("reason") or best.get("action")
    labs = [x for x in best.get("labels") or []]
    return f"{why}: {', '.join(labs)}" if labs and why not in labs else str(why)


def _resolve(path: str, bases: Sequence[Path]) -> str:
    p = Path(path)
    if p.is_absolute():
        return str(p)
    for b in bases:
        if (b / p).is_file():
            return str((b / p).resolve())
    raise FileNotFoundError(f"{path} not found (looked in {', '.join(str(b) for b in bases)})")


def _keyword_lines(items: Optional[Iterable[str]], bases: Sequence[Path]) -> List[str]:
    """Keyword files (read) and keyword lines (kept) -> keyword lines."""
    out: List[str] = []
    for it in items or []:
        it = str(it)
        looks_like_file = it.lower().endswith((".txt", ".tsv")) and "\t" not in it
        if looks_like_file:
            with open(_resolve(it, bases), encoding="utf-8-sig") as fh:
                out += fh.read().splitlines()
        else:
            out.append(it)
    return out


class TextFilter:
    """Decide keep / remove / review / flag for texts with an nli_label.py policy.

    policy        a policy file (.json) or a dict (as in policy/*.json): labels with hypotheses, thresholds,
                  decisions, levels, gates, markers, run_if, exceptions, keyword_forms ...
    keywords      keyword files and / or keyword lines (keyword[TAB]level[TAB]type ...), added to the policy's own
                  keywords_file lists; None = only the policy's
    hypotheses    {label: hypothesis}: replaces those labels' hypotheses
    thresholds    {label: threshold}: replaces those labels' thresholds
    models        "local" (in this process), "http(s)://host:port" (a running nli_playground.py), or a scorer object
    judge         use the second (judge) model for uncertain scores (local: its name, e.g. "deberta"; False = none)
    fast_model    local: the first model (default "modernbert"); device, models_root, batch_size: local settings
    review_as     "keep" (default) or "remove": whether review paragraphs are cut from clean_text
    unit          "paragraph" (default: only the problem paragraphs are cut) or "line" (the whole text is kept or
                  dropped by its strictest paragraph)
    base_dir      where relative file names are looked up first (default: the current folder; then the policy
                  file's folder and its parent)
    """

    def __init__(self, policy: Union[str, os.PathLike, Dict[str, Any]], keywords: Optional[Iterable[str]] = None,
                 hypotheses: Optional[Dict[str, str]] = None, thresholds: Optional[Dict[str, float]] = None,
                 models: Any = "local", judge: Union[bool, str] = True, fast_model: str = "modernbert",
                 device: str = "auto", models_root: Optional[str] = None, batch_size: int = 32,
                 uncertain_band: Sequence[float] = (0.6, 0.95), review_as: str = "keep", unit: str = "paragraph",
                 base_dir: Optional[Union[str, os.PathLike]] = None, timeout: float = 300.0):
        bases: List[Path] = [Path(base_dir).resolve() if base_dir else Path.cwd()]
        if isinstance(policy, dict):
            data = copy.deepcopy(policy)
            self.policy_path = None
        else:
            pp = Path(_resolve(str(policy), bases + [_HERE]))
            data = json.loads(pp.read_text(encoding="utf-8-sig"))
            self.policy_path = str(pp)
            bases += [pp.parent, pp.parent.parent]
        bases.append(_HERE)
        self.remote = isinstance(models, str) and models.startswith(("http://", "https://"))
        # keywords: the policy's files + the given ones, sent as lines in the policy (works locally and remotely)
        kf = data.pop("keywords_file", None)
        files = [kf] if isinstance(kf, str) else list(kf or [])
        lines = _keyword_lines(files, bases) + _keyword_lines(keywords, bases)
        inline = data.get("keywords")
        lines = ([inline] if isinstance(inline, str) else list(inline or [])) + lines
        data["keywords"] = lines
        data["keywords_file"] = []
        for k, h in (hypotheses or {}).items():
            if k not in data.get("labels", {}):
                raise KeyError(f"hypotheses: no label '{k}' in the policy")
            data["labels"][k]["hypothesis"] = h
        for k, t in (thresholds or {}).items():
            if k not in data.get("labels", {}):
                raise KeyError(f"thresholds: no label '{k}' in the policy")
            data["labels"][k]["threshold"] = float(t)
        self.warnings: List[str] = []
        if self.remote:
            data["rewrite_place_names"] = False   # the service's files are not ours: no place-name rewriting there
            for k in _FILE_KEYS:
                if data.get(k):
                    self.warnings.append(f"{k} is not used with a model service")
                    data[k] = None
        else:
            for k in _FILE_KEYS:
                if data.get(k):
                    try:
                        data[k] = _resolve(str(data[k]), bases)
                    except FileNotFoundError:
                        if k in ("place_names_file", "place_name_exceptions_file"):
                            self.warnings.append(f"{k} {data[k]} not found: place names are not rewritten")
                            data["rewrite_place_names"] = False
                            data[k] = None
                        else:
                            raise
            if data.get("rewrite_place_names", True) and not data.get("place_names_file"):
                default = _HERE / "policy" / "place_names.csv"
                if not default.is_file():
                    data["rewrite_place_names"] = False
        self.policy_data = data
        self.policy = nli_label.Policy(data, self.policy_path or "policy_data")   # checks it (ValueError)
        self.matcher, self.rules, self.markers = nli_label.build_matchers(self.policy)
        self.review_as, self.unit, self.timeout = review_as, unit, timeout
        self.use_judge = bool(judge)
        self.uncertain_band = tuple(float(x) for x in uncertain_band)
        self.url = models.rstrip("/") if self.remote else None
        self._labeller = None
        if not self.remote:
            if isinstance(models, str):
                if models != "local":
                    raise ValueError('models must be "local", an http(s):// address or a scorer object')
                args = SimpleNamespace(device=device, mode="auto", dtype="auto", max_length=512, models_root=models_root,
                                       cpu_threads=None, workers_per_device=1, fast_model=fast_model,
                                       batch_size=batch_size, uncertain_band=list(self.uncertain_band),
                                       judge_model=(judge if isinstance(judge, str) else "deberta") if judge else "none")
                scorer = nli_label.build_scorer(args)[0]
            else:
                scorer = models    # a scorer object
            self._labeller = nli_label.Labeller(
                self.policy, self.matcher, self.rules, scorer, self.policy.rewriter(), marker_matcher=self.markers,
                narrative_matcher=nli_label.build_narrative_matcher(self.policy), review_as=review_as, unit=unit)

    # ---------------------------------------------------------------------------------------------------------------
    def decide(self, text: str) -> Decision:
        """keep / remove / review / flag for one text."""
        return self.decide_many([text])[0]

    def decide_many(self, texts: Sequence[str]) -> List[Decision]:
        """The decisions for several texts, in order (scored together: faster than one by one)."""
        texts = list(texts)
        if not all(isinstance(t, str) for t in texts):
            raise TypeError("texts must be strings")
        if not texts:
            return []
        if self.remote:
            rows, cleans = self._remote(texts)
        else:
            recs = [Record("text", i + 1, {"text": t}, t.encode("utf-8")) for i, t in enumerate(texts)]
            outs = self._labeller.process(recs)
            rows = [o.row for o in outs]
            cleans = [(o.clean or {}).get("text") if o.clean is not None else None for o in outs]
        return [self._decision(t, r, c) for t, r, c in zip(texts, rows, cleans)]

    def _remote(self, texts: List[str]):
        for t in texts:
            if len(t) > REMOTE_MAX_CHARS:
                raise ValueError(f"a model service takes texts of at most {REMOTE_MAX_CHARS} characters")
        rows: List[Dict[str, Any]] = []
        cleans: List[Optional[str]] = []
        for i in range(0, len(texts), REMOTE_MAX_TEXTS):
            body = {"texts": texts[i:i + REMOTE_MAX_TEXTS], "policy_data": self.policy_data, "all_labels": False,
                    "use_judge": self.use_judge, "review_as": self.review_as, "decision_unit": self.unit,
                    "uncertain_band": list(self.uncertain_band)}
            req = urllib.request.Request(f"{self.url}/label", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    res = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:500]
                raise RuntimeError(f"model service {self.url}: HTTP {exc.code}: {detail}") from None
            except urllib.error.URLError as exc:
                raise RuntimeError(f"model service {self.url} not reachable: {exc.reason}") from None
            rows += res["rows"]
            cleans += res.get("clean") or [None] * len(res["rows"])
        return rows, cleans

    def _decision(self, text: str, row: Dict[str, Any], clean: Optional[str]) -> Decision:
        if row.get("error"):
            raise ValueError(f"the text could not be labelled: {row['error']}")
        doc = row.get("action", "untouched")
        paras = [{"span": p["span"], "text": text[p["span"][0]:p["span"][1]], "action": p.get("action"),
                  "reason": p.get("reason"), "labels": p.get("labels") or []} for p in row.get("paragraphs") or []]
        if doc in ("untouched", "pass", "kept", "review") and clean is None:
            clean = text
        if doc == "removed":
            clean = None
        return Decision(action=action_of(row), reason=_reason(row), document=doc, labels=row.get("labels") or [],
                        flags=row.get("flags") or [], paragraphs=paras, clean_text=clean, row=row)
