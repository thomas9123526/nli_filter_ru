"""Speed test for nli_component.TextFilter on the other project's own texts and machine.

    python -m nli_component.bench --texts sample.jsonl.zst --policy policy/russia_llm_policy_v2.json
           [--text-field text] [--limit 5000] [--batch 100 1000 5000] [--batch-size 32 64 128] [--inflight 1 2 4]
           [--models local | http://host:8100] [--device auto] [--dtype auto] [--no-judge] [--json out.json]

The texts: .jsonl / .json / .ndjson (also .gz / .zst / .zip / .parquet; the --text-field of each line) or .txt (one
text per line). Models are loaded once per --batch-size; a warm-up call (not counted) comes first. For every
(batch-size, batch) it reports texts/s, pairs/s, the share of texts with a keyword (only those need the models),
paragraphs and pairs per text, how many pairs went to the judge, and the answers; then the fastest settings. The
keyword scan alone (needs_model) is timed too: the CPU part, without the models.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from .core import TextFilter


def read_texts(path: str, field: str = "text", limit: Optional[int] = None) -> List[str]:
    out: List[str] = []
    if path.lower().endswith(".txt"):
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                if line.strip():
                    out.append(line.rstrip("\n"))
                if limit and len(out) >= limit:
                    break
        return out
    from nli_models import JsonlSource
    for rec in JsonlSource(path).records():
        t = rec.get(field) if rec.error is None else None
        if isinstance(t, str):
            out.append(t)
        if limit and len(out) >= limit:
            break
    return out


def measure(tf: TextFilter, texts: Sequence[str], batches: Sequence[int], warmup: int = 20,
            inflights: Sequence[int] = (1,)) -> Dict[str, Any]:
    """Time decide_stream over `texts` for each (batch size, inflight) (one TextFilter, models already loaded)."""
    res: Dict[str, Any] = {"texts": len(texts), "runs": []}
    t0 = time.perf_counter()
    need = tf.needs_model(texts)
    scan = time.perf_counter() - t0
    res["keyword_scan"] = {"seconds": round(scan, 3), "texts_per_second": round(len(texts) / scan, 1) if scan else None,
                           "texts_with_keywords": sum(need), "share": round(sum(need) / len(texts), 4) if texts else 0}
    if warmup and texts:
        tf.decide_many(list(texts[:warmup]))          # loads / warms the models; not counted
    for b in batches:
        for inf in inflights:
            tf.reset_stats()
            for _ in tf.decide_stream(texts, batch=b, inflight=inf):
                pass
            st = dict(tf.stats)
            n = max(1, st["texts"])
            st.update(batch=b, inflight=inf, paragraphs_per_text=round(st["paragraphs_checked"] / n, 3),
                      pairs_per_text=round(st["pairs"] / n, 2),
                      judge_share=round(st["judge_pairs"] / st["pairs"], 4) if st["pairs"] else 0.0)
            res["runs"].append(st)
    return res


def _fmt(run: Dict[str, Any], bs: Any) -> str:
    return (f"  model batch {str(bs):>5} | texts per call {run['batch']:>6} | inflight {run['inflight']} |"
            f" {run['texts_per_second'] or 0:>9.1f} texts/s"
            f" | {run['pairs_per_second'] or 0:>9.1f} pairs/s | {run['wall_seconds']:>8.2f} s | pairs/text {run['pairs_per_text']:>6}"
            f" | judge {100 * run['judge_share']:.0f} % | {run['actions']}")


def main(argv: Optional[Sequence[str]] = None,
         make_filter: Optional[Callable[..., TextFilter]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nli_component.bench", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--texts", required=True, help="the sample: .jsonl[.zst|.gz] / .parquet / .txt")
    ap.add_argument("--text-field", default="text")
    ap.add_argument("--limit", type=int, default=5000, help="texts to use (default 5000)")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--keywords", nargs="*", default=None, help="extra keyword files / lines")
    ap.add_argument("--batch", type=int, nargs="+", default=[100, 1000], help="texts per decide_many call")
    ap.add_argument("--batch-size", type=int, nargs="+", default=[32], help="pairs per model batch (local)")
    ap.add_argument("--inflight", type=int, nargs="+", default=[1, 2], help="batches at once (decide_stream)")
    ap.add_argument("--models", default="local", help='"local" or http://host:port (nli_playground.py)')
    ap.add_argument("--device", default="auto")
    ap.add_argument("--dtype", default="auto")
    ap.add_argument("--mode", default="auto")
    ap.add_argument("--workers-per-device", type=int, default=1)
    ap.add_argument("--no-judge", action="store_true", help="only the first model")
    ap.add_argument("--json", default=None, help="also write the results to this file")
    a = ap.parse_args(argv)
    texts = read_texts(a.texts, a.text_field, a.limit)
    if not texts:
        print(f"no texts in {a.texts} (field {a.text_field})", file=sys.stderr)
        return 2
    chars = sum(len(t) for t in texts)
    print(f"{len(texts)} texts, {chars / len(texts):.0f} characters on average, from {a.texts}")
    sizes = a.batch_size if a.models == "local" else ["service"]
    out: Dict[str, Any] = {"texts": len(texts), "avg_chars": round(chars / len(texts)), "models": a.models,
                           "device": a.device, "dtype": a.dtype, "judge": not a.no_judge, "results": []}
    best = None
    for bs in sizes:
        kw = dict(policy=a.policy, keywords=a.keywords, models=a.models, judge=not a.no_judge, device=a.device,
                  dtype=a.dtype, mode=a.mode, workers_per_device=a.workers_per_device, inflight=max(a.inflight))
        if bs != "service":
            kw["batch_size"] = bs
        t0 = time.perf_counter()
        tf = (make_filter or TextFilter)(**kw)
        load = time.perf_counter() - t0
        try:
            r = measure(tf, texts, a.batch, inflights=a.inflight)
        finally:
            tf.close()
        r.update(model_batch=bs, load_seconds=round(load, 2))
        out["results"].append(r)
        ks = r["keyword_scan"]
        print(f"model batch {bs}: models loaded in {load:.1f} s; keyword scan {ks['texts_per_second']} texts/s, "
              f"{100 * ks['share']:.1f} % of the texts have a keyword (only those need the models)")
        for run in r["runs"]:
            print(_fmt(run, bs))
            # the exact throughput (texts / wall clock), not the rounded texts_per_second: close runs would tie
            speed = run["texts"] / run["wall_seconds"] if run["wall_seconds"] else 0.0
            if best is None or speed > best[2]:
                best = (bs, run, speed)
    if best:
        bs, run, _ = best
        out["best"] = {"model_batch": bs, "texts_per_call": run["batch"], "inflight": run["inflight"],
                       "texts_per_second": run["texts_per_second"]}
        print(f"\nfastest: {run['texts_per_second']} texts/s with {run['batch']} texts per call, inflight {run['inflight']}"
              + (f" and model batch {bs}" if bs != "service" else "")
              + f" ({run['pairs_per_text']} pairs per text on this sample)")
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"written to {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
