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
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple, Union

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
    fast_model    local: the first model (default "modernbert")
    speed (local): device ("auto" = every GPU, "cuda:0", "cuda:0,cuda:1", "cpu"), batch_size (pairs per model
                  batch), max_batch_tokens (cap a batch by tokens instead), mode ("auto" | "single" | "thread" |
                  "process": how several GPUs are used), workers_per_device (model copies per device), dtype ("auto",
                  "float16", "bfloat16", "float32"), max_length (tokens per pair, default 512), cpu_threads, models_root
    inflight      batches decide_stream works on at once (default 2): while one batch is in a CPU step (splitting,
                  keyword scan, decisions), another uses the models, so the GPU waits less. Local models then run in
                  mode "thread" (a worker thread owns each model: safe for several batches at once)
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
                 max_batch_tokens: Optional[int] = None, mode: str = "auto", workers_per_device: int = 1,
                 dtype: str = "auto", max_length: int = 512, cpu_threads: Optional[int] = None, inflight: int = 2,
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
        self.narrative = nli_label.build_narrative_matcher(self.policy)
        self.review_as, self.unit, self.timeout = review_as, unit, timeout
        self.use_judge = bool(judge)
        self.uncertain_band = tuple(float(x) for x in uncertain_band)
        self.url = models.rstrip("/") if self.remote else None
        self._labeller = None
        self._scorer = None
        self._owns_scorer = False
        self._pairs0 = (0, 0)
        self._t_start: Optional[float] = None
        self.inflight = max(1, int(inflight))
        self._lock = threading.Lock()
        self.stats: Dict[str, Any] = self._zero_stats()      # since init (last_stats: the last call)
        self.last_stats: Dict[str, Any] = self._zero_stats()
        if not self.remote:
            if isinstance(models, str):
                if models != "local":
                    raise ValueError('models must be "local", an http(s):// address or a scorer object')
                if mode == "auto" and self.inflight > 1:
                    mode = "thread"      # one device would be "single": the model in the calling thread (not for 2+ batches)
                pools = self._local_scorer(fast_model, judge, device, mode, dtype, max_length, models_root,
                                           cpu_threads, workers_per_device, batch_size, max_batch_tokens)
                from nli_filter import CascadeScorer
                scorer = CascadeScorer(pools["fast"], pools["judge"], self.uncertain_band)
                self._owns_scorer = True
            else:
                scorer = models    # a scorer object
            self._scorer = scorer
            self._pairs0 = self._pairs()
            self._labeller = nli_label.Labeller(
                self.policy, self.matcher, self.rules, scorer, self.policy.rewriter(), marker_matcher=self.markers,
                narrative_matcher=self.narrative, review_as=review_as, unit=unit)

    # ---------------------------------------------------------------------------------------------------------------
    def decide(self, text: str) -> Decision:
        """keep / remove / review / flag for one text."""
        return self.decide_many([text])[0]

    def decide_many(self, texts: Sequence[str]) -> List[Decision]:
        """The decisions for several texts, in order. All their (paragraph, hypothesis) pairs are scored together, so
        a large batch (hundreds or thousands of texts) fills the model batches: much faster than one by one."""
        texts = list(texts)
        if not all(isinstance(t, str) for t in texts):
            raise TypeError("texts must be strings")
        if not texts:
            return []
        t0 = time.perf_counter()
        f0, j0 = self._pairs()
        if self.remote:
            rows, cleans, pairs = self._remote(texts)
        else:
            recs = [Record("text", i + 1, {"text": t}, t.encode("utf-8")) for i, t in enumerate(texts)]
            outs = self._labeller.process(recs)
            rows = [o.row for o in outs]
            cleans = [(o.clean or {}).get("text") if o.clean is not None else None for o in outs]
            f1, j1 = self._pairs()
            pairs = (f1 - f0, j1 - j0)
        out = [self._decision(t, r, c) for t, r, c in zip(texts, rows, cleans)]
        with self._lock:
            self._count(texts, rows, out, pairs, t0, time.perf_counter())
        return out

    def needs_model(self, texts: Sequence[str]) -> List[bool]:
        """The keyword / marker scan only (CPU, no model): False = the text has no keyword or marker and decide()
        answers keep without the model. A pipeline can send only the True ones to the GPU stage."""
        out = []
        narr = self.narrative
        for t in texts:
            hits = self.matcher.find(t)
            if self.rules is not None and hits:
                self.rules.apply(t, hits)
            out.append(any(not h.rule for h in hits) or bool(self.markers and self.markers.find(t))
                       or bool(narr and narr.find(t)))
        return out

    def decide_stream(self, items: Iterable[Any], batch: int = 1000, text: Optional[Callable[[Any], str]] = None,
                      prefetch: int = 2, inflight: Optional[int] = None) -> Iterator[Tuple[Any, Decision]]:
        """(item, Decision) for every item, in order, scored `batch` texts at a time. A background thread reads the
        next batches from `items` (e.g. a generator that decompresses files, or a queue), and `inflight` batches
        (default: the TextFilter's, 2) are decided at once, so reading, the CPU steps and the models overlap.
        text(item) gives the text (default: the item is the text)."""
        get = text or (lambda x: x)
        n = max(1, int(inflight or self.inflight))
        q: "queue.Queue[Any]" = queue.Queue(maxsize=max(1, int(prefetch), n))
        done = object()

        def reader():
            try:
                buf = []
                for it in items:
                    buf.append(it)
                    if len(buf) >= batch:
                        q.put(buf)
                        buf = []
                if buf:
                    q.put(buf)
                q.put(done)
            except BaseException as exc:  # noqa: BLE001 - handed to the caller
                q.put(exc)

        th = threading.Thread(target=reader, name="nli_component-reader", daemon=True)
        th.start()
        if n == 1:
            while True:
                got = q.get()
                if got is done:
                    break
                if isinstance(got, BaseException):
                    raise got
                for it, d in zip(got, self.decide_many([get(x) for x in got])):
                    yield it, d
            return
        from collections import deque
        from concurrent.futures import ThreadPoolExecutor
        pending: "deque[Tuple[List[Any], Any]]" = deque()
        with ThreadPoolExecutor(n, thread_name_prefix="nli_component-batch") as ex:
            try:
                while True:
                    got = q.get()
                    if got is done:
                        break
                    if isinstance(got, BaseException):
                        raise got
                    pending.append((got, ex.submit(self.decide_many, [get(x) for x in got])))
                    while len(pending) >= n:
                        its, fut = pending.popleft()
                        for it, d in zip(its, fut.result()):
                            yield it, d
                while pending:
                    its, fut = pending.popleft()
                    for it, d in zip(its, fut.result()):
                        yield it, d
            finally:
                for _, fut in pending:
                    fut.cancel()

    def close(self) -> None:
        """Release the models (their worker threads / processes and GPU memory). Done automatically with `with`."""
        if self._owns_scorer and self._scorer is not None and hasattr(self._scorer, "close"):
            self._scorer.close()
        self._scorer = None
        self._labeller = None

    def __enter__(self) -> "TextFilter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---- speed figures ---------------------------------------------------------------------------------------------
    @staticmethod
    def _zero_stats() -> Dict[str, Any]:
        return {"calls": 0, "texts": 0, "texts_with_keywords": 0, "paragraphs_checked": 0, "pairs": 0,
                "judge_pairs": 0, "seconds": 0.0, "wall_seconds": 0.0, "actions": {a: 0 for a in ACTIONS}}

    def reset_stats(self) -> None:
        """Start the totals (stats) again from zero."""
        with self._lock:
            self.stats = self._zero_stats()
            self._pairs0 = self._pairs()
            self._t_start = None

    def _pairs(self) -> Tuple[int, int]:
        sc = self._scorer
        return (int(getattr(sc, "fast_pairs", 0) or 0), int(getattr(sc, "judge_pairs", 0) or 0)) if sc else (0, 0)

    def _count(self, texts, rows, decisions, pairs, t0, t1) -> None:
        """seconds = the time spent in calls (overlapping calls add up); wall_seconds = from the first call's start
        to the last call's end (texts_per_second / pairs_per_second of the totals use it: the real throughput)."""
        seconds = t1 - t0
        last = self._zero_stats()
        last.update(calls=1, texts=len(texts), texts_with_keywords=sum(1 for r in rows if r.get("gate")),
                    paragraphs_checked=sum(len(r.get("paragraphs") or []) for r in rows),
                    pairs=int(pairs[0]), judge_pairs=int(pairs[1]), seconds=round(seconds, 4))
        for d in decisions:
            last["actions"][d.action] += 1
        last["texts_per_second"] = round(len(texts) / seconds, 1) if seconds > 0 else None
        last["pairs_per_second"] = round(last["pairs"] / seconds, 1) if seconds > 0 else None
        self.last_stats = last
        tot = self.stats
        for k in ("calls", "texts", "texts_with_keywords", "paragraphs_checked", "pairs", "judge_pairs"):
            tot[k] += last[k]
        if not self.remote and self._scorer is not None:
            # with batches in flight a call's own pair count can include another's: the totals come from the
            # scorer's counters (exact); the last call's pairs are then approximate
            f, j = self._pairs()
            tot["pairs"], tot["judge_pairs"] = f - self._pairs0[0], j - self._pairs0[1]
        tot["seconds"] = round(tot["seconds"] + seconds, 4)
        if getattr(self, "_t_start", None) is None or t0 < self._t_start:
            self._t_start = t0
        wall = t1 - self._t_start
        tot["wall_seconds"] = round(max(tot.get("wall_seconds", 0.0), wall), 4)
        for a in ACTIONS:
            tot["actions"][a] += last["actions"][a]
        w = tot["wall_seconds"]
        tot["texts_per_second"] = round(tot["texts"] / w, 1) if w > 0 else None
        tot["pairs_per_second"] = round(tot["pairs"] / w, 1) if w > 0 else None

    @staticmethod
    def _local_scorer(fast_model, judge, device, mode, dtype, max_length, models_root, cpu_threads,
                      workers_per_device, batch_size, max_batch_tokens):
        from nli_models import NLIPool, quiet_transformers
        quiet_transformers()
        common = dict(devices=device, mode=mode, dtype=dtype, max_length=max_length, models_root=models_root,
                      cpu_threads=cpu_threads, workers_per_device=max(1, int(workers_per_device)),
                      batch_size=int(batch_size), max_batch_tokens=max_batch_tokens)
        fast = NLIPool(fast_model, **common)
        jm = (judge if isinstance(judge, str) else "deberta") if judge else None
        return {"fast": fast, "judge": NLIPool(jm, **common) if jm else None}

    def _remote(self, texts: List[str]):
        for t in texts:
            if len(t) > REMOTE_MAX_CHARS:
                raise ValueError(f"a model service takes texts of at most {REMOTE_MAX_CHARS} characters")
        rows: List[Dict[str, Any]] = []
        cleans: List[Optional[str]] = []
        fast = judge = 0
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
            fast += int((res.get("pairs") or {}).get("fast") or 0)
            judge += int((res.get("pairs") or {}).get("judge") or 0)
        return rows, cleans, (fast, judge)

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
