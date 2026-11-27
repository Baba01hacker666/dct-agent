"""
Tests for Self-Improvement Memory (SIM) and Continual Recursive Self-Improvement
(CRSI) from arXiv:2611.18856v1.
"""

import json
import os
import tempfile

from dct.agent.crsi import (
    CRSIEngine,
    EvalFeedback,
    HarnessState,
    LLMProposer,
    LLMSelector,
    TaskOutcome,
    WorkspaceHarnessEvaluator,
    _extract_json_block,
    make_dct_llm_fn,
)
from dct.core.sim import (
    AttemptRecord,
    ProblemEntry,
    SIM_PROMPT_GUIDANCE,
    SelfImprovementMemory,
)


def _sample_attempt(
    round_idx: int = 0,
    sample: str = "s0",
    accepted: bool = True,
    what: str = "Add verification step",
    predicted: list[str] | None = None,
    fixed: list[str] | None = None,
    missed: list[str] | None = None,
    passed: int = 3,
    total: int = 4,
    domain: str = "coding",
) -> AttemptRecord:
    return AttemptRecord(
        round=round_idx,
        sample=sample,
        accepted=accepted,
        what=what,
        files=["harness.py"],
        predicted=predicted or ["t1"],
        fixed=fixed or ["t1"],
        missed=missed or [],
        passed=passed,
        total=total,
        domain=domain,
        benchmark="TB2.1",
        policy="gemini-3.8-flash",
    )


def test_sim_update_noop_and_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "sim.json")
        sim = SelfImprovementMemory(path=path)

        # e_t = empty -> no-op
        assert sim.update(None, root_cause="Unused") is None
        assert sim.problems == []
        assert sim.next_id == 1

        # Create P1
        p1 = sim.update(
            _sample_attempt(round_idx=0, what="Add retry"),
            root_cause="Transient tool timeout",
        )
        assert p1 is not None
        assert p1.id == "P1"
        assert sim.next_id == 2

        # Append to P1 by citing problem_id
        p1_again = sim.update(
            _sample_attempt(round_idx=1, sample="s1", what="Increase timeout"),
            problem_id="P1",
        )
        assert p1_again is p1
        assert len(p1.attempts) == 2

        # Reload from disk and verify Appendix D.3 schema
        reloaded = SelfImprovementMemory(path=path)
        assert reloaded.next_id == 2
        assert len(reloaded.problems) == 1
        assert reloaded.problems[0].id == "P1"
        assert len(reloaded.problems[0].attempts) == 2
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        assert set(raw.keys()) >= {"next_id", "aliases", "problems"}


def test_sim_deterministic_merge_and_aliases():
    sim = SelfImprovementMemory()
    sim.problems = [
        ProblemEntry(
            id="P5",
            name="Premature completion",
            opened_round=1,
            attempts=[_sample_attempt(round_idx=1, what="First fix")],
        ),
        ProblemEntry(
            id="P6",
            name="Premature completion",
            opened_round=3,
            attempts=[_sample_attempt(round_idx=3, what="Second fix")],
        ),
    ]
    sim.next_id = 7

    merged = sim.merge_identical_root_causes()
    assert merged == {"P6": "P5"}
    assert sim.resolve_id("P6") == "P5"
    assert len(sim.problems) == 1
    assert len(sim.problems[0].attempts) == 2

    # Citing old alias P6 still appends to P5
    entry = sim.update(
        _sample_attempt(round_idx=4, what="Third fix"),
        problem_id="P6",
    )
    assert entry is not None
    assert entry.id == "P5"
    assert len(entry.attempts) == 3


def test_sim_transfer_conditions_and_prompt_formatting():
    sim = SelfImprovementMemory()
    sim.update(
        _sample_attempt(round_idx=0, what="Require final test run"),
        root_cause="Premature completion",
    )

    cold = sim.transfer("src", "tgt", "coding", condition="cold_start")
    assert cold.problems == []
    assert cold.format_for_prompt("cold_start") == ""

    harness_only = sim.transfer(
        "src", "tgt", "coding", condition="harness_transfer"
    )
    assert harness_only.problems == []
    assert harness_only.format_for_prompt("harness_transfer") == ""

    prob_only = sim.transfer("src", "tgt", "coding", condition="problem_only")
    assert len(prob_only.problems) == 1
    assert prob_only.problems[0].attempts == []
    assert prob_only.carried_from == {
        "arm": "src",
        "domain": "coding",
        "into": "tgt",
    }
    prob_prompt = prob_only.format_for_prompt("problem_only")
    assert "[P1] Premature completion" in prob_prompt
    assert "Require final test run" not in prob_prompt

    full = sim.transfer("src", "tgt", "coding", condition="full_sim")
    assert len(full.problems) == 1
    assert len(full.problems[0].attempts) == 1
    full_prompt = full.format_for_prompt("full_sim")
    assert SIM_PROMPT_GUIDANCE in full_prompt
    assert "Require final test run" in full_prompt
    assert "domain=coding, benchmark=TB2.1, policy=gemini-3.8-flash" in full_prompt


class _ToyEvaluator:
    """Evaluates harness['prompt'] based on keywords present."""

    def evaluate(self, harness: HarnessState) -> EvalFeedback:
        prompt = harness.files.get("prompt.txt", "")
        t1 = "verify" in prompt
        t2 = "retry" in prompt
        t3 = "format" in prompt
        outcomes = [
            TaskOutcome("t1", passed=t1, score=1.0 if t1 else 0.0, error="" if t1 else "no verify"),
            TaskOutcome("t2", passed=t2, score=1.0 if t2 else 0.0, error="" if t2 else "no retry"),
            TaskOutcome("t3", passed=t3, score=1.0 if t3 else 0.0, error="" if t3 else "no format"),
        ]
        return EvalFeedback(outcomes=outcomes)


def test_crsi_engine_source_and_target_continuation():
    seen_proposer_sys: list[str] = []
    seen_selector_sys: list[str] = []

    def mock_proposer_llm(sys_prompt: str, user_prompt: str) -> str:
        seen_proposer_sys.append(sys_prompt)
        req = json.loads(user_prompt)
        r = req["round"]
        if r == 0:
            return json.dumps([
                {
                    "sample": "s0",
                    "problem_id": None,
                    "root_cause": "Missing verification step",
                    "what": "Add verify instruction to prompt",
                    "predicted": ["t1", "t2"],
                    "edits": {"prompt.txt": "Always verify before finishing."},
                }
            ])
        return json.dumps([
            {
                "sample": "s0",
                "problem_id": "P1",
                "root_cause": "Missing verification step",
                "what": "No-op regression edit",
                "predicted": ["t2"],
                "edits": {"prompt.txt": "Empty"},
            }
        ])

    def mock_selector_llm(sys_prompt: str, user_prompt: str) -> str:
        seen_selector_sys.append(sys_prompt)
        req = json.loads(user_prompt)
        best = max(req["candidates"], key=lambda c: c["aggregate_score"])
        if best["aggregate_score"] > req["baseline_score"]:
            return json.dumps({
                "accepted": True,
                "selected_index": best["index"],
                "reason": "Improved score",
            })
        return json.dumps({
            "accepted": False,
            "selected_index": None,
            "reason": "Regression rejected",
        })

    evaluator = _ToyEvaluator()
    seed_harness = HarnessState(files={"prompt.txt": "Solve task."})
    source_engine = CRSIEngine(
        evaluator=evaluator,
        proposer=LLMProposer(mock_proposer_llm),
        selector=LLMSelector(mock_selector_llm),
        domain="coding",
        benchmark="TB2.0",
        policy="model-A",
        condition="full_sim",
    )
    src_result = source_engine.run(seed_harness, rounds=2, num_candidates=1)

    # Round 0 accepted (t1 fixed, t2 missed); Round 1 rejected (no SIM update)
    assert src_result.initial_feedback.passed_count == 0
    assert src_result.final_feedback.passed_count == 1
    assert len(src_result.sim.problems) == 1
    p1 = src_result.sim.problems[0]
    assert p1.id == "P1"
    assert len(p1.attempts) == 1
    assert p1.attempts[0].fixed == ["t1"]
    assert p1.attempts[0].missed == ["t2"]

    # Transfer to target CRSI run under Full SIM
    tgt_harness, tgt_sim = CRSIEngine.prepare_continuation(
        seed_harness=seed_harness,
        source_harness=src_result.final_harness,
        source_sim=src_result.sim,
        source_run="src-model-A",
        target_run="tgt-model-B",
        source_domain="coding",
        condition="full_sim",
    )

    def target_proposer_llm(sys_prompt: str, user_prompt: str) -> str:
        seen_proposer_sys.append(sys_prompt)
        return json.dumps([
            {
                "sample": "s0",
                "problem_id": None,
                "root_cause": "Missing retry on transient errors",
                "what": "Add retry instruction while keeping verify",
                "predicted": ["t2"],
                "edits": {"prompt.txt": "Always verify and retry on error."},
            }
        ])

    target_engine = CRSIEngine(
        evaluator=evaluator,
        proposer=LLMProposer(target_proposer_llm),
        selector=LLMSelector(),  # deterministic selector fallback
        domain="coding",
        benchmark="TB2.1",
        policy="model-B",
        condition="full_sim",
    )
    tgt_result = target_engine.run(
        tgt_harness, sim=tgt_sim, rounds=1, num_candidates=1
    )
    assert tgt_result.final_feedback.passed_count == 2
    assert len(tgt_result.sim.problems) == 2
    assert tgt_result.sim.carried_from == {
        "arm": "src-model-A",
        "domain": "coding",
        "into": "tgt-model-B",
    }
    # Target proposer received full source SIM in its system prompt
    assert "Add verify instruction to prompt" in seen_proposer_sys[-1]
    assert SIM_PROMPT_GUIDANCE in seen_selector_sys[0]


def test_workspace_evaluator_and_dct_llm_adapter(monkeypatch):
    import dct.core.client as client_mod

    monkeypatch.setattr(
        client_mod,
        "chat_once",
        lambda srv, model, msgs: {
            "content": 'Here is the plan:\n[{"sample": "s0", "what": "ok"}]'
        },
    )
    llm_fn = make_dct_llm_fn(srv=None, model="test-model")  # type: ignore[arg-type]
    raw = llm_fn("sys", "usr")
    parsed = _extract_json_block(raw)
    assert isinstance(parsed, list) and parsed[0]["sample"] == "s0"

    evaluator = WorkspaceHarnessEvaluator("python3 check.py", task_id="py_chk")
    bad = evaluator.evaluate(HarnessState(files={"check.py": "raise SystemExit(1)"}))
    assert bad.passed_count == 0
    good = evaluator.evaluate(HarnessState(files={"check.py": "print('ok')"}))
    assert good.passed_count == 1
