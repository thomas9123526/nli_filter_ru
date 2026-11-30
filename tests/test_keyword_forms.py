"""Policy "keyword_forms" (2026-11-30): every level-B keyword also matches its common English forms (plural <->
singular, -n / -ns after a final "a"); level A keywords stay exact; a form listed in the file is the listed keyword;
hits name the form and what it is a form of; off unless the policy says true."""
import json

import nli_label
from nli_label import Labeller, build_matchers, keyword_forms
from nli_models import Record
from test_label import FakeScorer, small_policy


def test_forms_of_a_keyword():
    assert keyword_forms("hryvnia") == ["hryvnias", "hryvnian", "hryvnians"]
    assert keyword_forms("Carpathians") == ["Carpathian"]
    assert keyword_forms("Crimea") == ["Crimeas", "Crimean", "Crimeans"]
    assert keyword_forms("city") == ["cities"] and keyword_forms("cities") == ["city"]
    assert keyword_forms("church") == ["churches"] and keyword_forms("churches") == ["church"]
    assert keyword_forms("Muscovite") == ["Muscovites"] and keyword_forms("deaths") == ["death"]
    assert keyword_forms("St. Petersburg") == ["St. Petersburgs"]           # the last word of a phrase
    for none in ("Belarus", "Paris", "news", "gas", "UAH", "NATO", "Москва", "ru", "COVID-19"):
        assert keyword_forms(none) == [], none


def write_keywords(tmp_path, lines):
    p = tmp_path / "kw.txt"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(p)


def test_matcher_with_and_without_forms(tmp_path):
    kw = write_keywords(tmp_path, ["hryvnia\tB\tcurrency", "Carpathians", "Kremlin\tA\tplace", "Crimean\tB\tplace", "Crimea"])
    text = "120,000 hryvnias in the Carpathian villages; the Kremlins; Crimeans and a Crimean town."
    off = build_matchers(small_policy(keywords_file=kw))[0]
    assert [text[h.start:h.end] for h in off.find(text)] == ["Crimean"]
    on = build_matchers(small_policy(keywords_file=kw, keyword_forms=True))[0]
    found = [(text[h.start:h.end], on.keywords[h.kw], on.form_of.get(h.kw)) for h in on.find(text)]
    assert found == [("hryvnias", "hryvnias", "hryvnia"), ("Carpathian", "Carpathian", "Carpathians"),
                     ("Crimeans", "Crimeans", "Crimean"), ("Crimean", "Crimean", None)]
    # a listed keyword stays itself (Crimean); a form of two keywords belongs to the first listed (Crimeans: Crimean)
    # level A (Kremlin) stays exact: "Kremlins" is not found
    assert not any(k.lower() == "kremlins" for k in on.keywords)
    assert on.warnings == []


def test_run_rows_name_the_form(tmp_path):
    kw = write_keywords(tmp_path, ["hryvnia", "Moscow"])
    pol = small_policy(keywords_file=kw, keyword_forms=True)
    matcher, rules, markers = build_matchers(pol)
    lab = Labeller(pol, matcher, rules, FakeScorer(), marker_matcher=markers)
    data = {"text": "A Moscow cafe charges 300 hryvnias for a coffee, long enough."}
    out = lab.process([Record("t", 1, data, json.dumps(data).encode())])
    hits = out[0].row["hits"]
    assert {"kw": "hryvnias", "span": [26, 34], "form_of": "hryvnia"} in hits
    assert {"kw": "Moscow", "span": [2, 8]} in hits
    assert pol.summary()["keyword_forms"] is True


def test_policy_file_v2_has_it_on():
    data = json.loads((nli_label.HERE / "policy" / "russia_llm_policy_v2.json").read_text(encoding="utf-8-sig"))
    assert data.get("keyword_forms") is True
