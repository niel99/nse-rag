from evals.questions import QUESTIONS, Q
from evals.run import grade, states


def test_states_allows_rounding_and_sign_words_only():
    assert states("It closed at ₹2,474.90", 2474.9) and states("fell 16.6% this year", -16.63)
    assert states("Nifty ended at 25,280", 25280.4)
    assert not states("It closed at ₹2,470", 2474.9) and not states("fell 17%", -16.63)


def test_invented_citation_fails():
    tools = [
        {"name": "search_documents", "ok": True, "result": {"results": [{"doc_id": "filing-1"}]}}
    ]
    q = Q("x", {"search_documents"}, cites=True)
    assert grade(q, "Said so [[filing-1]]", tools) == []
    assert grade(q, "Said so [[filing-2]]", tools) and grade(q, "Said so", tools)


def test_thirty_questions():
    assert len(QUESTIONS) == 30
