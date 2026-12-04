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

## Install

From this repository (a folder or a git address):

```powershell
pip install D:\hkc\nli_filter2                      # the component, with a model service (no torch)
pip install "D:\hkc\nli_filter2[local]"             # + torch / transformers: the models run in your process
pip install "nli-textfilter[local] @ git+https://<host>/<repo>.git@P-11"     # from git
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

## Notes

- **Place names**: with `models="local"` the policy's place-name rewriting is applied to `clean_text` when its files
  are found; with a model service it is switched off (`f.warnings` says so).
- **Same answer as a run**: the component uses `nli_label.py`'s own code, so a change there (a new rule, keyword
  forms) changes the component the same way. Pin a version (a git tag or commit) in the other project to keep answers
  stable.
- **Speed**: a text without keywords costs nothing (no model call). With models, `decide_many` on batches is much
  faster than single `decide` calls.
- Tests: `tests\test_component.py` (local with a stand-in scorer, and through a real `nli_playground.py` service).
