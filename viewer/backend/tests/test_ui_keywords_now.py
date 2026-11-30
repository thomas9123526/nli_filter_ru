"""After the keyword lists change (2026-11-30): the document page's "Keywords now" scans the line again with today's
lists (no model) and shows which paragraphs the run did not check but would now; any paragraph opens on the
Experiment page (span=); "Run this file again" fills in Start a run on /label/. Headless browser, stand-in model."""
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

PARAS = ["Moscow is the largest city and its crisis is long, long enough to count here.",
         "The founder from Kyiv married a television presenter and fans follow his holidays.",
         "Developers earn well, but rent near the metro takes a third of their pay now."]


class Fake:
    def __init__(self):
        self.fast_pairs = self.judge_pairs = 0

    def score(self, premises, hyps):
        return [(0.97, None, 0.97) if "largest" in p.lower() else (0.1, None, 0.1) for p in premises]


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    import uvicorn
    import nli_label
    proj = tmp_path_factory.mktemp("pkw")
    for d in ("policy", "labels", "dataset/corpus"):
        (proj / d).mkdir(parents=True)
    kw = proj / "kw.txt"
    kw.write_text("Moscow\n", encoding="utf-8")
    policy = {"country": "Russia", "keywords_file": str(kw), "markers": [], "paragraphs": {"min_chars": 20, "max_chars": 400},
              "conflict": "review",
              "labels": {"involves": {"level": 0, "decision": "gate", "threshold": 0.5, "hypothesis": "GATE"},
                         "culture": {"level": 1, "decision": "remove", "threshold": 0.8, "hypothesis": "CULTURE"}},
              "run_if": {"1": ["involves"]}}
    (proj / "policy" / "p.json").write_text(json.dumps(policy), encoding="utf-8")
    inp = proj / "dataset" / "corpus" / "docs.jsonl"
    inp.write_text(json.dumps({"id": "D1", "text": "\n\n".join(PARAS)}) + "\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nli_label, "build_scorer", lambda args: (Fake(), None, None))
        assert nli_label.main(["run", "--compress", "none", str(inp), "--output-dir", str(proj / "dataset" / "out_k"),
                               "--policy", str(proj / "policy" / "p.json"), "--write-clean"]) == 0
    kw.write_text("Moscow\nKyiv\n", encoding="utf-8")   # a keyword added after the run
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = ViewerConfig(datasets=[], cache_dir=str(tmp_path_factory.mktemp("ck")), project_dir=str(proj),
                       playground_url="http://127.0.0.1:9", base_dir=str(proj))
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


def get(srv, path, **q):
    import urllib.request
    from urllib.parse import urlencode
    return json.loads(urllib.request.urlopen(srv + path + "?" + urlencode(q)).read())


def test_keywords_now_api(srv):
    r = get(srv, "/api/labels/out_k/keywords-now", file="docs", line=1)
    assert r["available"] and r["new"] == [2] and r["lost"] == []
    ps = r["paragraphs"]
    assert [(p["checked_then"], p["checked_now"]) for p in ps] == [(True, True), (False, True), (False, False)]
    assert ps[1]["keywords"] == ["Kyiv"] and ps[0]["action_then"]


def test_lab_base_any_paragraph_by_span(srv):
    text = "\n\n".join(PARAS)
    a = text.index(PARAS[1])
    b = get(srv, "/api/labels/lab/base", run="out_k", file="docs", line=1, span=f"{a}-{a + len(PARAS[1])}")
    assert b["paragraph"] == PARAS[1]
    import urllib.error
    with pytest.raises(urllib.error.HTTPError):
        get(srv, "/api/labels/lab/base", run="out_k", file="docs", line=1, span="5-99999")


def test_keywords_now_page_experiment_and_rerun(srv, tmp_path):
    async def scenario(call, js, wait_for):
        await call("Page.enable")
        await call("Page.navigate", url=srv + "/label/doc/?run=out_k&file=docs&line=1")
        assert await wait_for("!!document.querySelector('[data-testid=kw-now-scan]')")
        assert await js("!!document.querySelector('[data-testid=lab-whole]')")
        # the run did not check ¶2: the Whole line step offers it on the Experiment page
        assert await wait_for("document.querySelectorAll('[data-testid=whole-try-gap]').length === 2")
        await js("document.querySelector('[data-testid=kw-now-scan]').click()")
        assert await wait_for("!!document.querySelector('[data-testid=kw-now-summary]')")
        assert "would now also check ¶2" in await js("document.querySelector('[data-testid=kw-now-summary]').textContent")
        rerun = await js("document.querySelector('[data-testid=kw-now-rerun]').getAttribute('href')")
        assert "start_corpus=" in rerun and "start_policy=" in rerun and "start_clean=1" in rerun, rerun
        await js("document.querySelector('[data-testid=kw-now-lab-2]').click()")
        assert await wait_for("location.pathname.startsWith('/label/lab') && location.search.includes('span=')")
        assert await wait_for(f"[...document.querySelectorAll('[data-testid=lab-texts] textarea')].some(t => t.value === {json.dumps(PARAS[1])})")
        # Run this file again: Start a run filled in
        await call("Page.navigate", url=srv + rerun)
        assert await wait_for("!!document.querySelector('[data-testid=start-prefilled]')")
        out = await js("document.querySelector('[data-testid=start-output]').value")
        assert out == "dataset/out_k_docs_again", out
        cmd = await js("document.querySelector('[data-testid=label-start]').textContent")
        cmd = cmd[cmd.index("python nli_label.py run"):]   # the built command (the form's labels name --overwrite too)
        assert "--write-clean" in cmd and "--overwrite" not in cmd and "docs.jsonl" in cmd and "policy/p.json" in cmd, cmd

    _browser(tmp_path, scenario)
