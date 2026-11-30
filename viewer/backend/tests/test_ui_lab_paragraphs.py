"""The Experiment page's paragraph check for benchmark documents (a line with expected_paragraphs, e.g. long_docs /
mixed_docs): after "Run draft and base" every paragraph shows its expected action and ✓ / ✗ in the Whole line step,
the row says "¶ base 2/3, draft 2/3", and the line is ✓ only when the strictest action and every paragraph match.
Runs the real page in a headless browser against a stand-in model service."""
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from nli_viewer.api import create_app
from nli_viewer.config import ViewerConfig
from test_ui import pytestmark  # noqa: F401 - same skip rule (built frontend + a browser)
from test_ui_11_25 import _browser

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

POLICY = {
    "country": "Russia", "keywords_file": None, "markers": ["special military operation"],
    "paragraphs": {"min_chars": 20, "max_chars": 400}, "conflict": "review",
    "labels": {
        "involves": {"level": 0, "decision": "gate", "threshold": 0.5, "hypothesis": "This text is about Russia's size."},
        "culture": {"level": 1, "decision": "remove", "threshold": 0.8, "hypothesis": "This text is about a crisis."},
    },
    "run_if": {"1": ["involves", "@marker"]},
}
PARAS = ["Russia is the largest country and its crisis is long, long enough here.",
         "A second paragraph about Russian weather only, long enough to count here.",
         "Russia is the largest country by area, with a very long border here."]
# expected: ¶1 remove, ¶2 keep, ¶3 keep; the stand-in model cuts ¶1 and ¶3 -> ¶3 wrong, the line (remove) right
EXPECTED = ["remove", "keep", "keep"]


class StandIn:
    def __init__(self, name):
        self.name, self.devices, self.mode = name, ["cpu"], "single"

    def score(self, premises, hypotheses):
        return [0.97 if ("largest" in p.lower() or "crisis" in p.lower()) else 0.1 for p in premises]

    def close(self):
        pass


class Fake:
    def __init__(self):
        self.fast_pairs = self.judge_pairs = 0

    def score(self, premises, hyps):
        return [(0.97, None, 0.97) if ("largest" in p.lower() or "crisis" in p.lower()) else (0.1, None, 0.1)
                for p in premises]


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    import uvicorn
    import nli_label
    import nli_playground
    proj = tmp_path_factory.mktemp("plabp")
    for d in ("policy", "labels", "dataset/corpus"):
        (proj / d).mkdir(parents=True)
    (proj / "policy" / "p.json").write_text(json.dumps(POLICY), encoding="utf-8")
    (proj / "labels" / "expected_rules.json").write_text(json.dumps(
        {"default": "quick", "profiles": {"strict": {"same": [["pass", "untouched", "none"]]},
                                          "quick": {"same": [["keep", "pass", "untouched", "none"]]}}}), encoding="utf-8")
    inp = proj / "dataset" / "corpus" / "docs.jsonl"
    inp.write_text(json.dumps({"id": "docs#D1", "text": "\n\n".join(PARAS), "expected_action": "remove", "clarity": "hard",
                               "expected_paragraphs": [{"p": k, "expected_action": e, "label": f"label {k}", "note": f"label {k}"}
                                                       for k, e in enumerate(EXPECTED, 1)]}) + "\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nli_label, "build_scorer", lambda args: (Fake(), None, None))
        assert nli_label.main(["run", "--compress", "none", str(inp), "--output-dir", str(proj / "dataset" / "out_d"),
                               "--policy", str(proj / "policy" / "p.json")]) == 0
    pg = nli_playground.serve(nli_playground.Playground(StandIn("fast"), None), "127.0.0.1", 0)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = ViewerConfig(datasets=[], cache_dir=str(tmp_path_factory.mktemp("cl")), project_dir=str(proj),
                       playground_url=f"http://127.0.0.1:{pg.server_address[1]}", base_dir=str(proj))
    server = uvicorn.Server(uvicorn.Config(create_app(cfg), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(timeout=10)
    pg.shutdown()


def test_lab_base_has_the_paragraph_expectations(srv):
    import urllib.request
    from urllib.parse import urlencode
    b = json.loads(urllib.request.urlopen(srv + "/api/labels/lab/base?" + urlencode({"run": "out_d", "file": "docs", "line": 1})).read())
    assert [x["expected_action"] for x in b["expected"]["expected_paragraphs"]] == EXPECTED
    assert b["expected"]["expected_action"] == "remove"


def test_experiment_checks_every_paragraph(srv, tmp_path):
    async def scenario(call, js, wait_for):
        await call("Page.enable")
        await call("Page.navigate", url=srv + "/label/lab/?run=out_d&file=docs&line=1")
        assert await wait_for("!!document.querySelector('[data-testid=lab-expected-0]')")
        assert await wait_for("!document.querySelector('[data-testid=lab-run]').disabled")
        await js("document.querySelector('[data-testid=lab-run]').click()")
        assert await wait_for("!!document.querySelector('[data-testid=lab-para-score-0]')", 30)
        score = await js("document.querySelector('[data-testid=lab-para-score-0]').textContent")
        assert "base 2/3" in score and "draft 2/3" in score, score
        # the strictest action is right (remove) but ¶3 is not: the line is ✗
        exp = await js("document.querySelector('[data-testid=lab-expected-0]').textContent")
        assert "base ✗" in exp.replace(" ", " ") and "draft ✗" in exp.replace(" ", " "), exp
        marks = await js("[...document.querySelectorAll('[data-testid=whole-base-0] [data-testid=para-check]')].map(e => e.textContent)")
        assert marks == ["✓", "✓", "✗"], marks
        whole = await js("document.querySelector('[data-testid=whole-base-0] [data-testid=whole-line-paras]').textContent")
        assert "2 / 3" in whole, whole

    _browser(tmp_path, scenario)
