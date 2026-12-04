# nli-textfilter: keep / remove / review / flag for a text

A component for other projects: initialise it once with a policy (labels, hypotheses, thresholds), keywords and
settings, then ask it about texts. It runs the same decision as `nli_label.py` (same policy format, keyword matching,
gate, levels and models), so a text gets the same answer as in a labelling run with the same policy.

```python
from nli_component import TextFilter

f = TextFilter(policy="policy/russia_llm_policy_v2.json", models="http://192.168.1.20:8100")
d = f.decide("Text to check ...")
print(d.action)        # keep | remove | review | flag
print(d.reason)        # e.g. "remove_label: hostility_ukrainians"
print(d.clean_text)    # the text without the removed paragraphs (None = the whole text is removed)
```

**Examples** for every way of using it (one text, a batch, a stream from compressed files, the prefilter, your own
policy / keywords / hypotheses, the details of a decision, a pipeline stage, a model service, the speed settings):
`examples\component_examples.py`. Run them all with `python examples\component_examples.py` (real models) or
`--stand-in` (a tiny stand-in for the models, no GPU needed).

## Install

From this repository (a folder or a git address):

```powershell
pip install D:\hkc\nli_filter2                      # the component, with a model service (no torch)
pip install "D:\hkc\nli_filter2[local]"             # + torch / transformers: the models run in your process
pip install "nli-textfilter[local] @ git+https://<host>/<repo>.git@P-11"     # from git
pip install --no-index --find-links pkgs\h200-ubuntu-py312 nli-textfilter   # offline: the ready wheel in pkgs\<machine>
```

It installs the package `nli_component` and the engine modules it runs on (`nli_label`, `nli_filter`, `nli_models`,
`nli_names`, `nli_simple`, `nli_formats`, `nli_storage`, `nli_hypotheses`). Python 3.10 or newer.

## Two ways to run the models (chosen at init)

| `models=` | What happens | Needs |
|---|---|---|
| `"http://host:8100"` | the texts are sent to a running `nli_playground.py` (the model service of this project) | that service; nothing extra in your project |
| `"local"` | the models are loaded in your process on first use (ModernBERT, and DeBERTa as the judge) | `pip install ...[local]`, the model weights (downloaded, or `models_root=`), a GPU or a patient CPU |
| a scorer object | your own scorer: `score(premises, hypotheses) -> [(score, judge, final), ...]` | for tests or other models |

Start the service on the machine with the models: `python nli_playground.py --host 0.0.0.0 --port 8100`.
A service takes at most 20 texts of 20,000 characters per request; `decide_many` splits larger lists for you.

## Init

```python
f = TextFilter(
    policy="my_policy.json",                 # a policy file, or a dict with the same content
    keywords=["my_keywords.txt",             # keyword files and / or keyword lines ...
              "Kharkiv\tB\tcity",            # ... in the keyword file format (TAB-separated columns)
              "hryvnia"],
    hypotheses={"history": "This text describes historical events in Russia or Ukraine."},   # change a label's
    thresholds={"history": 0.85},                                                            # hypothesis / threshold
    models="local",                          # or "http://host:8100", or a scorer object
    judge=True,                              # the second model for uncertain scores (False = only the first)
    review_as="keep",                        # "remove": review paragraphs are cut from clean_text too
    unit="paragraph",                        # "line": the whole text is kept or removed by its strictest paragraph
    base_dir=None,                           # where relative file names are looked up first (default: current folder)
)
```

- **policy**: everything `nli_label.py` reads from a policy file: `labels` (each with `hypothesis`, `threshold`,
  `decision` = gate / remove / review / keep / flag, `level`), `run_if`, `markers`, `exceptions`, `conflict`,
  `no_subject`, `paragraphs`, `keyword_forms` (`cmds\labeling\keyword_forms.md`) ... See `cmds\labeling\russia_llm.md`
  and `policy\russia_llm_policy_v2.json`. The policy is checked at init: a mistake raises `ValueError`.
- **keywords**: added to the policy's own `keywords_file` lists. A keyword sends a paragraph to the models; a
  paragraph without a keyword (or marker) is not checked and is kept. Relative file names are looked up in
  `base_dir` (or the current folder), then next to the policy file and in its parent folder.
- **hypotheses / thresholds**: `{label: value}` for labels that are in the policy (an unknown label raises `KeyError`).

## The answer

`decide(text)` returns a `Decision`; `decide_many(texts)` a list of them, in order (faster than one by one).

| Field | Meaning |
|---|---|
| `action` | **remove**: something is removed (a paragraph cut, or the whole text). **review**: nothing removed, a paragraph goes to a person. **flag**: nothing removed or reviewed, but a label with `"decision": "flag"` is positive. **keep**: everything else (kept, gate closed, or no keyword) |
| `reason` | in a few words: `remove_label: culture`, `review_label: history`, `flag_label: …`, `gate_negative`, `no keyword or marker` |
| `document` | `nli_label.py`'s document action: `untouched`, `pass`, `kept`, `review`, `edited` (paragraphs cut), `removed` (whole text) |
| `labels`, `flags` | the positive labels; the positive flag labels |
| `paragraphs` | every checked paragraph: `span`, `text`, `action`, `reason`, `labels` |
| `clean_text` | the text without the removed paragraphs; `None` when the whole text is removed |
| `row` | `nli_label.py`'s full labels row (scores per label, keyword hits, levels …) |

`d.to_dict()` gives the main fields as a dict (for JSON).

## Speed: the component as one stage of a pipeline

### What costs time

The models score **(paragraph, hypothesis) pairs**, not texts:

1. the keyword / marker scan (CPU, very cheap): a text without one is answered `keep` at once, without the models;
2. the gate: 1 pair per paragraph with a keyword;
3. level 1 (about 5 pairs) where the gate opened; level 2 (about 10) where the policy's `run_if` allows;
4. the judge (the second model) re-scores only the pairs whose first score is uncertain (0.6–0.95).

So the speed depends mostly on the data: the share of texts with a keyword, the paragraphs per text and their length.
Measure it on your own texts (below), not ours.

### The recommended setup: one stage owns the GPU

```
 readers (N processes)              the TextFilter stage (1 process per GPU machine)       next steps
 decompress, parse, split  --->  queue  --->  decide_stream(batch=2000)  --->  queue  --->  ...
                                                (models loaded once)
```

- **One process holds the models.** Do not create `TextFilter(models="local")` in every worker: each would load its
  own copy of the models (GPU memory runs out, the copies fight over the GPU).
- **Large batches.** All pairs of the texts in one `decide_many` call are scored together, so hundreds to thousands
  of texts per call fill the model batches; one text per call leaves the GPU mostly idle.
- **Reading and scoring overlap.** `decide_stream` reads the next batches from your iterator (or queue) in a
  background thread, and works on `inflight` batches at once (default 2): while one batch is in a CPU step
  (splitting, keyword scan, building the answers), another one uses the models, so the GPU waits less. This is what
  `nli_label.py run` does with `--inflight`.
- **Optional: filter before the stage.** `needs_model(texts)` is the keyword scan only (CPU): texts with `False`
  are `keep` without the models, so the readers can pass only the others to the GPU stage.

```python
import multiprocessing as mp
from nli_component import TextFilter

def gpu_stage(inbox: mp.Queue, outbox: mp.Queue):
    """The one process that owns the models. inbox: (doc_id, text) items, None = the end."""
    def items():
        while (item := inbox.get()) is not None:
            yield item
    with TextFilter(policy="policy/russia_llm_policy_v2.json", models="local",
                    device="cuda:0", dtype="float16", batch_size=64) as f:
        for (doc_id, text), d in f.decide_stream(items(), batch=2000, text=lambda x: x[1], inflight=2):
            outbox.put((doc_id, d.action, d.clean_text))
        print(f.stats)            # texts, texts_with_keywords, pairs, seconds, texts_per_second ...
    outbox.put(None)
```

The readers put `(doc_id, text)` on `inbox` (one `None` at the end); the next step reads `outbox`. With several
GPUs: one `gpu_stage` per GPU (`device="cuda:0"`, `"cuda:1"`, …), the readers spread over their inboxes, or one stage
with `device="cuda:0,cuda:1"` and `mode="thread"` (`"process"` for many GPUs).

### Speed settings

| Setting | Default | What it does |
|---|---|---|
| texts per call (`decide_many` list, `decide_stream(batch=)`) | – | the biggest lever: 500–5000 on a GPU |
| `batch_size` | 32 | pairs per model batch; 64–256 on a large GPU (watch GPU memory) |
| `max_batch_tokens` | none | caps a batch by tokens instead (steadier memory with mixed lengths) |
| `device` | `"auto"` | `"auto"` = every GPU (else the CPU), `"cuda:0"`, `"cuda:0,cuda:1"`, `"cpu"` |
| `inflight` | 2 | batches `decide_stream` works on at once; try 1, 2, 4 with the speed test. Above 1 the local models run in mode `"thread"` (a worker thread owns each model, safe for several batches at once) |
| `mode`, `workers_per_device` | `"auto"`, 1 | several GPUs: `"thread"` (one model copy per GPU, 1–4 GPUs) or `"process"` (8 GPUs, CPU workers); `workers_per_device` 2+ = more model copies on one GPU |
| `dtype` | `"auto"` | `"float16"` / `"bfloat16"` on a GPU: often about twice as fast (measure it) |
| `judge`, `uncertain_band` | on, (0.6, 0.95) | `judge=False` = only the first model (faster, a little less accurate); a narrower band = fewer judge pairs |
| `max_length` | 512 | tokens per pair; lower = faster, long paragraphs are cut |
| `cpu_threads` | torch's | threads for CPU scoring |
| keywords | the policy's | fewer, more precise keywords = fewer texts reach the models |

### Speed figures on every call

`f.last_stats` (the last call) and `f.stats` (since init or `f.reset_stats()`): `texts`, `texts_with_keywords`,
`paragraphs_checked`, `pairs`, `judge_pairs`, `seconds` (time inside calls; overlapping calls add up),
`wall_seconds` (from the first call's start to the last call's end), `texts_per_second` and `pairs_per_second` (of
the totals: on the wall clock, the real throughput), `actions`. Log them to see where the time goes. With
`inflight` above 1 the totals are exact; a single call's `pairs` can then include another batch's.

### Measure on your machine and data

```powershell
python -m nli_component.bench --texts sample.jsonl.zst --policy policy\russia_llm_policy_v2.json `
       --limit 5000 --batch 100 1000 5000 --batch-size 32 64 128 --inflight 1 2 4 --json bench.json
```

It loads the models once per `--batch-size`, warms them up, and reports for each setting (texts per call, inflight):
texts/s, pairs/s, the share
of texts with a keyword, pairs per text, the judge share and the answers, then the fastest setting. The sample: a few
thousand **representative** texts from your pipeline (`.jsonl`, `.jsonl.zst`, `.gz`, `.parquet`, or `.txt` with one
text per line; `--text-field` names the field). Add `--no-judge` to see the first model alone, `--models http://…` to
measure a model service.

### What we need to know from your project

1. **Hardware for this step**: GPUs (how many, memory), CPU cores; is the GPU shared with your other models?
2. **How the pipeline runs**: processes / threads / async, or a framework (Spark, Ray …); your batch size; can this
   step be its own stage with a queue?
3. **Target speed**: documents per second or GB per hour; how long may a batch wait?
4. **A sample** of a few thousand representative texts (for the speed test and the keyword share).
5. **What you need back**: only `action`, or also `clean_text` / paragraphs; is `judge=False` acceptable?
6. **One machine or several**: with several machines or a shared GPU, a model service per GPU machine
   (`models="http://…"`) can be the better setup; tell us, it needs more work on the service side.

## Notes

- **Place names**: with `models="local"` the policy's place-name rewriting is applied to `clean_text` when its files
  are found; with a model service it is switched off (`f.warnings` says so).
- **Same answer as a run**: the component uses `nli_label.py`'s own code, so a change there (a new rule, keyword
  forms) changes the component the same way. Pin a version (a git tag or commit) in the other project to keep answers
  stable.
- **Speed**: a text without keywords costs nothing (no model call). With models, `decide_many` on batches is much
  faster than single `decide` calls.
- Tests: `tests\test_component.py` (local with a stand-in scorer, and through a real `nli_playground.py` service).
