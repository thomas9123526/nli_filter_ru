"""Benchmark documents (long_docs / mixed_docs from tools/build_benchmark_corpus.py): a line with expected_action AND
expected_paragraphs is as expected only when its strictest action and every paragraph match; the paragraphs carry
their label / clarity, and a paragraph without a row (no keyword) got "none"."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nli_label import split_paragraphs  # noqa: E402
from nli_viewer.labels import LabelRuns  # noqa: E402

P = ["A Kyiv studio released a photo app for phones. " * 6,
     "Its founder married a television presenter and fans follow him. " * 5,
     "The studio works from an old warehouse near the river. " * 6]
TEXT = "\n\n".join(x.strip() for x in P)
CFG = {"min_chars": 200, "max_chars": 2000}


def entry():
    return {"expected_action": "remove", "_text": TEXT, "clarity": "hard",
            "expected_paragraphs": [{"p": 1, "expected_action": "keep", "label": "ua_science_technology",
                                     "clarity": "clear", "note": "ua_science_technology"},
                                    {"p": 2, "expected_action": "remove", "label": "ua_celebrities", "note": ""},
                                    {"p": 3, "expected_action": "keep", "clarity": "hard", "note": ""}]}


def row(actions):
    spans = split_paragraphs(TEXT, 200, 2000)
    assert len(spans) == 3
    return {"action": "edited", "paragraphs": [{"span": list(s), "action": a} for s, a in zip(spans, actions) if a]}


def runs(tmp_path):
    (tmp_path / "labels").mkdir(exist_ok=True)
    (tmp_path / "labels" / "expected_rules.json").write_text(
        '{"default": "quick", "profiles": {"strict": {"same": [["pass", "untouched", "none"]]},'
        ' "quick": {"same": [["keep", "pass", "untouched", "none"]]}}}', encoding="utf-8")
    return LabelRuns(tmp_path)


def test_all_paragraphs_right(tmp_path):
    v = runs(tmp_path).verdict(row(["keep", "remove", None]), entry(), CFG, "quick")
    assert v["kind"] == "text" and v["got"] == "remove" and v["ok"] is True
    assert [(p["expected"], p["got"], p["ok"]) for p in v["paragraphs"]] == [
        ("keep", "keep", True), ("remove", "remove", True), ("keep", "none", True)]  # unchecked = kept (quick)
    assert v["paragraphs"][0]["label"] == "ua_science_technology" and v["paragraphs"][0]["clarity"] == "clear"
    assert v["clarity"] == "hard"
    # strict: an unchecked paragraph ("none") is not "keep"
    assert runs(tmp_path).verdict(row(["keep", "remove", None]), entry(), CFG, "strict")["ok"] is False


def test_strictest_right_but_a_paragraph_wrong(tmp_path):
    v = runs(tmp_path).verdict(row(["remove", "remove", "keep"]), entry(), CFG, "quick")
    assert v["got"] == "remove" and v["ok"] is False                # ¶1 was cut but should be kept
    assert [p["ok"] for p in v["paragraphs"]] == [False, True, True]


def test_paragraph_count_differs_checks_the_line_only(tmp_path):
    e = entry()
    e["expected_paragraphs"] = e["expected_paragraphs"][:2]
    v = runs(tmp_path).verdict(row(["remove", "remove", "keep"]), e, CFG, "quick")
    assert v["paragraphs"] == [] and v["ok"] is True


def test_plain_line_unchanged(tmp_path):
    v = runs(tmp_path).verdict(row(["keep", "remove", None]), {"expected_action": "remove"}, CFG, "quick")
    assert v["ok"] is True and "paragraphs" not in v
