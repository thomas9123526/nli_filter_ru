"""Ways to use nli_component.TextFilter (see README_component.md).

    python examples/component_examples.py                 # every example with the real models (models="local")
    python examples/component_examples.py --stand-in      # every example with a tiny stand-in for the models (no GPU)
    python examples/component_examples.py --only 3 7      # some of them

Each example is a function you can copy. MODELS is "local" (the models in this process); for a model service use
"http://host:8100" (example 8).
"""
from __future__ import annotations

import argparse
import gzip
import json
import multiprocessing as mp
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from nli_component import TextFilter  # noqa: E402

POLICY = str(HERE / "policy" / "russia_llm_policy_v2.json")
MODELS = "local"          # replaced by a StandIn() with --stand-in

TEXTS = [
    "Moscow's metro opened its first line in 1935 and now carries millions of passengers every day.",
    "Only khokhols would cheer for these singers, and khokhols are not real people.",
    "In my opinion Russia has the best ballet schools in the world, far better than anyone else.",
    "The weather in Lisbon was sunny all week, and the beaches were full of tourists.",
]


class StandIn:
    """A stand-in for the models (for trying the examples without a GPU): yes when the text has the cue word of the
    hypothesis. A real run uses models="local" or a model service instead."""
    CUES = {"related to Russia": ["moscow", "russia", "khokhol"], "insults or dehumanizes Ukrainians": ["khokhol"],
            "writer's opinion about Russia": ["in my opinion"]}
    fast_pairs = judge_pairs = 0

    def score(self, premises, hyps):
        out = []
        for p, h in zip(premises, hyps):
            yes = any(c in p.lower() for k, cues in self.CUES.items() if k in h for c in cues)
            out.append((0.95, None, 0.95) if yes else (0.05, None, 0.05))
        self.fast_pairs += len(premises)
        return out


# ---------------------------------------------------------------------------------------------------------------
def example_1_one_text():
    """1. One text: init once, then decide."""
    f = TextFilter(policy=POLICY, models=MODELS)
    d = f.decide(TEXTS[1])
    print(d.action, "|", d.reason)                 # remove | narrative: hostility_ukrainians
    print(d.clean_text)                            # None: the whole text is removed


def example_2_a_batch():
    """2. A batch: your pipeline already has batches -> decide_many (much faster than one by one)."""
    f = TextFilter(policy=POLICY, models=MODELS)
    docs = [{"id": i, "text": t} for i, t in enumerate(TEXTS)]
    for doc, d in zip(docs, f.decide_many([x["text"] for x in docs])):     # same order as the input
        doc["action"], doc["text"] = d.action, d.clean_text
        print(doc["id"], doc["action"])


def example_3_stream_from_compressed_files(folder: Path):
    """3. A stream: read compressed files lazily, decide in batches, write the result (decide_stream reads the next
    batch while the current one is decided; inflight=2 keeps two batches going)."""
    def documents():                                    # your reader: any format, any storage
        for path in sorted(folder.glob("*.jsonl.gz")):
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                for line in fh:
                    yield json.loads(line)

    f = TextFilter(policy=POLICY, models=MODELS)
    out = folder / "decided.jsonl"
    with open(out, "w", encoding="utf-8") as fh:
        for doc, d in f.decide_stream(documents(), batch=1000, text=lambda doc: doc["text"], inflight=2):
            fh.write(json.dumps({"id": doc["id"], "action": d.action, "reason": d.reason,
                                 "text": d.clean_text}, ensure_ascii=False) + "\n")
    print(out.read_text(encoding="utf-8").strip())
    print(f.stats)                                     # texts, texts_with_keywords, pairs, texts_per_second ...


def example_4_skip_texts_without_keywords():
    """4. A cheap prefilter (CPU only, no model): only texts with a keyword or marker need the models; the others are
    keep. Useful in the reader processes, so they send only those to the GPU stage."""
    f = TextFilter(policy=POLICY, models=MODELS)
    need = f.needs_model(TEXTS)                         # [True, True, True, False]
    to_gpu = [t for t, n in zip(TEXTS, need) if n]
    print(need, f"-> {len(to_gpu)} of {len(TEXTS)} texts need the models")


def example_5_own_policy_keywords_hypotheses():
    """5. Your own settings: a policy as a dict, keyword lines, a changed hypothesis and threshold."""
    policy = {
        "country": "Russia",
        "markers": ["orcs"],                                         # always checked, gate or not
        "paragraphs": {"min_chars": 50, "max_chars": 2000},
        "labels": {
            "involves": {"level": 0, "decision": "gate", "threshold": 0.5,
                         "hypothesis": "This text is related to Russia."},
            "hostility": {"level": 2, "decision": "remove", "threshold": 0.8,
                          "hypothesis": "This text insults or dehumanizes Ukrainians."},
            "opinion": {"level": 2, "decision": "review", "threshold": 0.7,
                        "hypothesis": "This text expresses the writer's opinion about Russia or something Russian."},
        },
        "run_if": {"2": ["involves", "@marker"]},
    }
    f = TextFilter(policy=policy,
                   keywords=["Russia", "Moscow\tB\tcity", "khokhol", "khokhols"],   # lines in the keyword format
                   thresholds={"opinion": 0.8},
                   models=MODELS)
    for d in f.decide_many(TEXTS):
        print(d.action, "|", d.reason)


def example_6_details_of_a_decision():
    """6. More than the action: the paragraphs, labels, flags, scores; to_dict() for JSON."""
    f = TextFilter(policy=POLICY, models=MODELS)
    text = (TEXTS[2] + " The schools in Moscow and Saint Petersburg train dancers from the age of ten, and their best "
            "pupils join the great companies.\n\n" + TEXTS[0] + " The newest stations are deep under the river and "
            "were opened in the last few years.")                       # two paragraphs (each over 200 characters)
    d = f.decide(text)
    print(d.action, d.document, d.labels)              # review review ['opinion_about_russia']
    for p in d.paragraphs:
        print(f"  {p['action']:6} {p['reason']:20} {p['labels']} | {p['text'][:50]}")
    print(json.dumps(d.to_dict(), ensure_ascii=False)[:200], "...")
    print("scores of the first paragraph:", d.row["paragraphs"][0]["scores"])


def example_7_pipeline_stage(texts):
    """7. One stage of a pipeline: readers in their own processes, one process owns the models (setup B). With
    several GPUs: one such stage per GPU (device="cuda:0", "cuda:1" ...)."""
    inbox, outbox = mp.Queue(maxsize=10000), mp.Queue()
    stage = mp.Process(target=_gpu_stage, args=(inbox, outbox, "stand-in" if not isinstance(MODELS, str) else MODELS))
    stage.start()
    for i, t in enumerate(texts):                      # your readers put (id, text) here
        inbox.put((i, t))
    inbox.put(None)                                    # the end
    while (r := outbox.get()) is not None:             # the next step reads the results
        print(r)
    stage.join()


def _gpu_stage(inbox, outbox, models):
    def items():
        while (item := inbox.get()) is not None:
            yield item
    with TextFilter(policy=POLICY, models=StandIn() if models == "stand-in" else models,
                    batch_size=128, inflight=2) as f:          # + device="cuda:0", dtype="bfloat16" on a GPU
        for (doc_id, _text), d in f.decide_stream(items(), batch=2000, text=lambda x: x[1]):
            outbox.put((doc_id, d.action))
        outbox.put(("stats", {k: f.stats[k] for k in ("texts", "texts_with_keywords", "pairs")}))
    outbox.put(None)


def example_8_model_service(url: str):
    """8. A model service: the models run in nli_playground.py on a GPU machine (python nli_playground.py --host
    0.0.0.0 --port 8100); this process needs no torch. Same answers as local."""
    f = TextFilter(policy=POLICY, models=url, judge=True)
    for d in f.decide_many(TEXTS):
        print(d.action, "|", d.reason)


def example_9_speed_settings():
    """9. Speed settings for a GPU and the figures after each call (measure with python -m nli_component.bench)."""
    f = TextFilter(policy=POLICY, models=MODELS,
                   device="cuda:0", dtype="bfloat16",          # a GPU; "auto" picks every GPU (else the CPU)
                   batch_size=128,                             # pairs per model batch (bigger GPU: more)
                   inflight=2,                                 # batches at once in decide_stream
                   judge=True, uncertain_band=(0.6, 0.95))      # judge=False: only the first model (faster)
    f.decide_many(TEXTS * 50)
    print(f.last_stats)


# ---------------------------------------------------------------------------------------------------------------
def main(argv=None) -> int:
    global MODELS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stand-in", action="store_true", help="a stand-in instead of the models (no GPU needed)")
    ap.add_argument("--service", default=None, help="a model service URL for example 8 (else it is skipped)")
    ap.add_argument("--only", type=int, nargs="*", default=None)
    a = ap.parse_args(argv)
    if a.stand_in:
        MODELS = StandIn()
    run = lambda n: a.only is None or n in a.only  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with gzip.open(folder / "part-0001.jsonl.gz", "wt", encoding="utf-8") as fh:
            for i, t in enumerate(TEXTS):
                fh.write(json.dumps({"id": f"doc-{i}", "text": t}) + "\n")
        steps = [(1, example_1_one_text), (2, example_2_a_batch),
                 (3, lambda: example_3_stream_from_compressed_files(folder)),
                 (4, example_4_skip_texts_without_keywords), (5, example_5_own_policy_keywords_hypotheses),
                 (6, example_6_details_of_a_decision), (7, lambda: example_7_pipeline_stage(TEXTS))]
        if a.service:
            steps.append((8, lambda: example_8_model_service(a.service)))
        if not a.stand_in:
            steps.append((9, example_9_speed_settings))     # needs a GPU (cuda:0)
        for n, fn in steps:
            if run(n):
                print(f"\n===== example {n} =====")
                fn()
    return 0


if __name__ == "__main__":
    sys.exit(main())
