"""The fictional low-footprint cases double as a regression test for false accusations."""

from app.llm.heuristic import HeuristicProvider
from evals.run import run_all, summarize


async def test_low_footprint_cases():
    outcomes = await run_all(HeuristicProvider())
    s = summarize(outcomes)
    wrong = [o for o in outcomes if not o.verdict_ok or o.false_matches]
    assert not wrong, wrong
    assert s["honest_wrongly_accused"][0] == 0
    assert s["fakes_caught"][0] == s["fakes_caught"][1]
    assert s["true_facts_found"][0] >= 14
