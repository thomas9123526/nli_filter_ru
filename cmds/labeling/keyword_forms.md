# Keyword forms (`"keyword_forms"` in the policy)

Since 2026-11-30 a keyword can also match its common English forms, so you no longer need a separate line for
`hryvnias` next to `hryvnia`, or for `Carpathian` next to `Carpathians`.

## Switching it on or off

It is a policy setting. `policy\russia_llm_policy_v2.json` has it on:

```json
"keywords_file": ["keywords/russia_v3.txt", "keywords/ukraine.txt"],
"keyword_forms": true,
```

`false` or no line = off: keywords match only exactly as written (the behaviour before 2026-11-30; other policies are
unchanged). A run records the setting in its `summary.json` (`policy.keyword_forms`).

## Which forms are added

Only for the **last word** of a keyword, only for plain Latin words of 3 letters or more:

| Keyword | Also matches | Rule |
|---|---|---|
| `hryvnia` | hryvnias, hryvnian, hryvnians | plural `-s`; after a final `a`: `-n`, `-ns` |
| `Crimea` | Crimeas, Crimean, Crimeans | the same |
| `Carpathians` | Carpathian | a plural also matches its singular |
| `city` / `cities` | cities / city | `-y` ↔ `-ies` |
| `church` / `churches` | churches / church | `-es` after s, x, z, ch, sh |
| `Muscovite` | Muscovites | plural |
| `St. Petersburg` | St. Petersburgs | last word of a phrase |
| `Belarus`, `Paris`, `news`, `gas` | nothing | words ending in -us / -is / -os, or short words ending in s |
| `UAH`, `NATO` | nothing | acronyms (all capitals) |
| `Москва`, `COVID-19` | nothing | not a plain Latin word |

As before, case is ignored and `'s` is fine ("Moscow's"). A form that is not a real word (e.g. "Kyivs") is harmless:
it simply never occurs.

**Not covered** (still need their own line): other spellings (`hryvnya`, `hryvni`, `Kiev` / `Kyiv`), other words
from the same root (`Ukraine` → `Ukrainian`, `Moscow` → `Muscovite`), irregular plurals, the currency sign `₴` and code
`UAH`.

## Level A keywords stay exact

The level column of the keyword file decides:

- **B** (the default, the models decide): gets the forms.
- **A** (strict): matched only exactly as written. Use A for a keyword whose forms you do not want, e.g. a word whose
  plural means something else.

## A form you list yourself

If you list a form yourself (e.g. `hryvnias` on its own line), your line is used, with its own level, type and gloss,
and no form is generated for it. A word that is a form of two keywords belongs to the one listed first.

## Where to see it

- **Keyword files** (`/label/files/`): under the check, **Generated forms: N** (click to open) lists every keyword with
  its forms and says whether the page's policy has the setting **on** or **off**.
- **Run outputs**: a hit on a form names the word it matched and what it is a form of:
  `{"kw": "hryvnias", "span": [26, 34], "form_of": "hryvnia"}`.
- **Document page → Keywords now**: `hryvnias (form of hryvnia)`.
- **Keyword distribution** (`nli_kwstats.py`, Start scan): a form is its own row, with `form_of`.
- The Experiment page and Try use the same matcher, so they see the forms too.

## What it changed on the benchmark (2026-11-30)

On `corpus_benchmark` (450 lines, 754 paragraphs, russia_v3 + ukraine): 88 keywords → 142 with the forms; paragraphs
checked 333 → 348 (+15, +2 %); new hits: hryvnias 14, Carpathian 9, Crimean 6, Siberian 4, Muscovites 4, death 2, all
correct. 8 more lines that the benchmark expects to be removed or reviewed are now checked. Most remaining misses are
words that are not in the lists at all (e.g. the slur `khokhol` / `khokhols`, Bandera, Eurovision, varenyky): add those
as keywords. The comparison of the other approaches (prefix stems, stemming, fuzzy matching) is in
`cmds\conversation\2026-11-30.md`.

## After changing the setting

The keyword scan decides which paragraphs are checked, so an existing run does not change: run the corpus (or one file:
the run page's **Run this file again**) again. Redecide cannot add paragraphs (it reuses the stored scores).
