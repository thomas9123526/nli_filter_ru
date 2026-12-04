"""nli_component - nli_label.py's decision as a component for other projects.

    from nli_component import TextFilter

    f = TextFilter(policy="policy/russia_llm_policy_v2.json",    # a file or a dict (labels, hypotheses, markers ...)
                   keywords=["keywords/russia_v3.txt"],            # files and / or keyword lines (optional)
                   hypotheses={"history": "This text is about ..."},  # change a label's hypothesis (optional)
                   models="local")                                 # or "http://host:8100" (nli_playground.py)
    d = f.decide("some text")
    d.action        # "keep" | "remove" | "review" | "flag"
    d.reason, d.labels, d.flags, d.paragraphs, d.clean_text, d.row
    f.decide_many(["text 1", "text 2"])

The decision is nli_label.py's own (the same Policy, keyword matching and Labeller), so a text gets the same answer
as in a labelling run with the same policy, keywords and models. See README_component.md.
"""
from .core import Decision, TextFilter, action_of

__all__ = ["TextFilter", "Decision", "action_of"]
__version__ = "0.1.0"
