"""nli_component.TextFilter (2026-12-04): init with a policy (file or dict), keywords (files or lines), hypotheses and
thresholds; decide() answers keep / remove / review / flag like nli_label.py; the same answers through a model service
(models="http://..."); errors for unknown labels and missing files."""
import json
from pathlib import Path

import pytest

import nli_playground
from nli_component import Decision, TextFilter, action_of
from test_label import FakeScorer

ROOT = Path(__file__).resolve().parent.parent
POLICY = {"country": "Russia", "markers": ["special military operation"], "paragraphs": {"min_chars": 20, "max_chars": 400},
          "conflict": "review",
          "labels": {"involves": {"level": 0, "decision": "gate", "threshold": 0.5, "hypothesis": "GATE"},
                     "culture": {"level": 1, "decision": "remove", "threshold": 0.8, "hypothesis": "CULTURE"},
                     "science": {"level": 1, "decision": "keep", "threshold": 0.8, "hypothesis": "SCIENCE"},
                     "sport": {"level": 1, "decision": "review", "threshold": 0.8, "hypothesis": "SPORT"},
                     "hostile_ru": {"level": 1, "decision": "flag", "threshold": 0.8, "hypothesis": "HOSTILE"}},
          "run_if": {"1": ["involves", "@marker"]}}
TEXTS = ["Russia has a famous ballet and film tradition, long enough.",
         "Moscow physics labs build a new algorithm, long enough here.\n\nRussia ballet film stars are famous here.",
         "Russia hockey teams play every winter, long enough here.",
         "Russia is a big country and subhuman words appear, long enough.",
         "No keyword at all in this text."]
EXPECTED = [("remove", "removed"), ("remove", "edited"), ("review", "review"), ("flag", "kept"), ("keep", "untouched")]


def test_decide_local():
    f = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=FakeScorer())
    ds = f.decide_many(TEXTS)
    assert [(d.action, d.document) for d in ds] == EXPECTED
    assert ds[0].reason == "remove_label: culture" and ds[0].clean_text is None
    assert ds[1].clean_text == "Moscow physics labs build a new algorithm, long enough here."
    assert [p["action"] for p in ds[1].paragraphs] == ["keep", "remove"] and ds[1].paragraphs[1]["text"].startswith("Russia ballet")
    assert ds[2].reason == "review_label: sport" and ds[2].clean_text == TEXTS[2]
    assert ds[3].flags == ["hostile_ru"] and ds[3].reason == "flag_label: hostile_ru"
    assert ds[4].reason == "no keyword or marker" and ds[4].clean_text == TEXTS[4]
    assert isinstance(f.decide(TEXTS[2]), Decision) and f.decide(TEXTS[2]).action == "review"
    assert set(ds[0].to_dict()) == {"action", "reason", "document", "labels", "flags", "paragraphs", "clean_text"}
    assert f.decide_many([]) == []


def test_keywords_files_hypotheses_thresholds(tmp_path):
    (tmp_path / "kw.txt").write_text("# my list\nMoscow\tB\tcity\n", encoding="utf-8")
    pol = dict(POLICY, keywords_file="kw.txt")
    (tmp_path / "pol.json").write_text(json.dumps(pol), encoding="utf-8")
    f = TextFilter(str(tmp_path / "pol.json"), keywords=["Russia"], models=FakeScorer(), base_dir=tmp_path)
    assert f.decide(TEXTS[1]).action == "remove"                     # Moscow from the policy's file, Russia given
    assert f.policy_data["keywords"][-2:] == ["Moscow\tB\tcity", "Russia"] and f.policy_data["keywords_file"] == []
    # a changed hypothesis: the stand-in scorer has no cue for it, so culture is never positive -> kept
    g = TextFilter(POLICY, keywords=["Russia"], hypotheses={"culture": "NO SUCH CUE"}, models=FakeScorer())
    assert g.decide(TEXTS[0]).action == "keep"
    h = TextFilter(POLICY, keywords=["Russia"], thresholds={"culture": 0.99}, models=FakeScorer())
    assert h.decide(TEXTS[0]).action == "keep"                       # 0.95 < 0.99
    with pytest.raises(KeyError):
        TextFilter(POLICY, hypotheses={"nope": "x"}, models=FakeScorer())
    with pytest.raises(FileNotFoundError):
        TextFilter(POLICY, keywords=["missing.txt"], models=FakeScorer(), base_dir=tmp_path)
    with pytest.raises(ValueError):
        TextFilter(dict(POLICY, conflict="maybe"), models=FakeScorer())
    with pytest.raises(ValueError):
        TextFilter(POLICY, models="cloud")


def test_review_as_remove_and_line_unit():
    two = "Russia hockey teams play every winter here.\n\nMoscow physics labs build a new algorithm, long enough."
    f = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=FakeScorer(), review_as="remove")
    d = f.decide(two)
    assert d.action == "remove" and d.document == "edited" and d.clean_text.startswith("Moscow physics")
    g = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=FakeScorer(), unit="line")
    assert g.decide(TEXTS[1]).document == "removed"


def test_action_of():
    assert action_of({"action": "edited"}) == "remove" and action_of({"action": "removed"}) == "remove"
    assert action_of({"action": "review", "flags": ["x"]}) == "review"
    assert action_of({"action": "kept", "flags": ["x"]}) == "flag" and action_of({"action": "pass"}) == "keep"


class _StandIn:
    """A model for nli_playground.py: FakeScorer's cues, scored per (premise, hypothesis)."""
    name, devices, mode = "stand-in", ["cpu"], "single"

    def __init__(self):
        self.f = FakeScorer()

    def score(self, premises, hypotheses):
        return [s for s, _, _ in self.f.score(premises, hypotheses)]

    def close(self):
        pass


def test_remote_gives_the_same_answers():
    # judge=False: the service scores with its fast model only (the stand-in)
    srv = nli_playground.serve(nli_playground.Playground(_StandIn(), None), "127.0.0.1", 0)
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        f = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=url, judge=False)
        ds = f.decide_many(TEXTS)
        assert [(d.action, d.document) for d in ds] == EXPECTED
        assert ds[1].clean_text == "Moscow physics labs build a new algorithm, long enough here."
        many = f.decide_many(TEXTS * 5)                                  # 25 texts: two requests of at most 20
        assert [d.action for d in many] == [a for a, _ in EXPECTED] * 5
    finally:
        srv.shutdown()
    with pytest.raises(RuntimeError, match="not reachable"):
        TextFilter(POLICY, models="http://127.0.0.1:9", judge=False, timeout=2).decide("Russia ballet film here, long enough.")


def test_real_policy_file_loads():
    f = TextFilter(ROOT / "policy" / "russia_llm_policy_v2.json", models=FakeScorer())
    assert f.policy.keyword_forms and len(f.matcher.keywords) > 100 and "khokhol" in f.policy.markers
    assert f.decide("Nothing to see here.").action == "keep"


# ---- speed (2026-12-04): stats, needs_model, decide_stream, close, the speed test tool ----------------------------
def test_stats_and_needs_model():
    f = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=FakeScorer())
    assert f.needs_model(TEXTS) == [True, True, True, True, False]
    assert f.needs_model(["special military operation, nothing else"]) == [True]     # a marker
    f.decide_many(TEXTS)
    st = f.last_stats
    assert st["texts"] == 5 and st["texts_with_keywords"] == 4 and st["paragraphs_checked"] == 5
    assert st["pairs"] > 0 and st["actions"] == {"keep": 1, "remove": 2, "review": 1, "flag": 1}
    assert st["texts_per_second"] and st["pairs_per_second"]
    f.decide(TEXTS[4])                                   # no keyword: no model pairs
    assert f.last_stats["pairs"] == 0 and f.stats["calls"] == 2 and f.stats["texts"] == 6


def test_decide_stream_keeps_order_and_overlaps():
    import threading
    f = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=FakeScorer())
    seen_threads = set()

    def items():                                         # e.g. a generator that decompresses files
        for i in range(23):
            seen_threads.add(threading.current_thread().name)
            yield {"id": i, "body": TEXTS[i % 5]}
    out = list(f.decide_stream(items(), batch=5, text=lambda x: x["body"]))
    assert [it["id"] for it, _ in out] == list(range(23))
    assert [d.action for _, d in out] == [EXPECTED[i % 5][0] for i in range(23)]
    assert seen_threads == {"nli_component-reader"}      # the items are read in the background thread
    assert f.stats["calls"] == 5                         # 5 + 5 + 5 + 5 + 3

    def broken():
        yield TEXTS[0]
        raise OSError("bad archive")
    with pytest.raises(OSError, match="bad archive"):
        list(f.decide_stream(broken(), batch=10))


def test_close_and_with():
    class Closing(FakeScorer):
        closed = False

        def close(self):
            Closing.closed = True
    with TextFilter(POLICY, keywords=["Russia"], models=Closing()) as f:
        assert f.decide(TEXTS[0]).action == "remove"
    assert not Closing.closed                            # a scorer object given by the caller is the caller's to close


def test_bench_tool(tmp_path, capsys):
    from nli_component import bench
    sample = tmp_path / "sample.jsonl"
    sample.write_text("".join(json.dumps({"text": TEXTS[i % 5]}) + "\n" for i in range(40)), encoding="utf-8")
    pol = tmp_path / "pol.json"
    pol.write_text(json.dumps(dict(POLICY, keywords=["Russia", "Moscow"])), encoding="utf-8")

    def make(**kw):   # the tool's settings arrive here; the stand-in scorer replaces the models
        assert kw["batch_size"] in (16, 64) and kw["judge"] is True
        return TextFilter(kw["policy"], keywords=kw["keywords"], models=FakeScorer())
    out = tmp_path / "bench.json"
    assert bench.main(["--texts", str(sample), "--policy", str(pol), "--batch", "4", "40", "--batch-size", "16", "64",
                       "--json", str(out)], make_filter=make) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    runs = res["results"][0]["runs"]
    assert res["texts"] == 40 and len(res["results"]) == 2
    assert [(r["batch"], r["inflight"]) for r in runs] == [(4, 1), (4, 2), (40, 1), (40, 2)]   # --inflight 1 2 (default)
    r = res["results"][0]
    assert r["keyword_scan"]["share"] == 0.8 and r["runs"][0]["texts"] == 40 and r["runs"][0]["calls"] == 10
    assert res["best"]["texts_per_call"] in (4, 40)
    printed = capsys.readouterr().out
    assert "80.0 % of the texts have a keyword" in printed and "fastest:" in printed
    txt = tmp_path / "s.txt"
    txt.write_text("Russia ballet film here, long enough.\n\nNo keyword.\n", encoding="utf-8")
    assert bench.read_texts(str(txt)) == ["Russia ballet film here, long enough.", "No keyword."]


def test_decide_stream_inflight_overlaps_batches():
    """inflight=3: up to 3 batches are decided at once (the scorer sees overlapping calls); results stay in order and
    the totals stay exact (pairs from the scorer's counters, texts/s from the wall clock)."""
    import threading
    import time as _t

    class Slow(FakeScorer):
        active = peak = 0
        lock = threading.Lock()

        def score(self, premises, hyps):
            with Slow.lock:
                Slow.active += 1
                Slow.peak = max(Slow.peak, Slow.active)
            _t.sleep(0.05)
            try:
                return super().score(premises, hyps)
            finally:
                with Slow.lock:
                    Slow.active -= 1
    f = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=Slow(), inflight=3)
    out = list(f.decide_stream(((i, TEXTS[i % 5]) for i in range(30)), batch=2, text=lambda x: x[1]))
    assert [it[0] for it, _ in out] == list(range(30))
    assert [d.action for _, d in out] == [EXPECTED[i % 5][0] for i in range(30)]
    assert Slow.peak >= 2                                  # batches really overlapped
    one = TextFilter(POLICY, keywords=["Russia", "Moscow"], models=FakeScorer(), inflight=1)
    list(one.decide_stream(TEXTS * 6, batch=2))
    assert f.stats["pairs"] == one.stats["pairs"] and f.stats["texts"] == 30
    assert f.stats["wall_seconds"] <= f.stats["seconds"]   # overlapping calls: wall clock < summed call time
    f.reset_stats()
    assert f.stats["texts"] == 0 and f.stats["pairs"] == 0
    f.decide(TEXTS[0])
    assert f.stats["pairs"] == f.last_stats["pairs"] > 0
