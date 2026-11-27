"""
dct.core.sim
Self-Improvement Memory (SIM) for Continual Recursive Self-Improvement (CRSI).

Implements the memory representation, deterministic entry matching/merging,
transfer conditions, and prompt formatting from:
"Self-Improvement Memory Enables Continual Recursive Self-Improvement"
(arXiv:2611.18856v1).
"""

from __future__ import annotations

import copy
import json
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Optional

from dct.core.logging import get_logger

logger = get_logger("dct.core.sim")

DEFAULT_SIM_FILE = os.path.join(
    os.path.expanduser("~"), ".config", "dct", "sim.json"
)

TRANSFER_CONDITIONS = (
    "cold_start",
    "harness_transfer",
    "problem_only",
    "full_sim",
)

# Appendix D.2: Prompt guidance for Proposer and Selector using SIM.
SIM_PROMPT_GUIDANCE = (
    "Self-Improvement Memory (SIM) Usage Instructions:\n"
    "1. Treat entries as prior experience, with flexibility to choose a "
    "different edit.\n"
    "2. Check the domain, benchmark, and model behind each entry.\n"
    "3. Start with an existing diagnosis when it explains the current "
    "failure.\n"
    "4. Reuse the rationale and reassess the edit after a benchmark or model "
    "change.\n"
    "5. Revise, replace, or override a harness modification when new evidence "
    "warrants it.\n"
    "6. Revisit a tested direction only when new evidence justifies it.\n"
    "7. Create a new problem entry when existing diagnoses do not explain the "
    "failure.\n"
    "8. Give task-specific evidence more weight in similar settings and less "
    "when both benchmark and model change."
)


@dataclass
class AttemptRecord:
    """Single optimization attempt o_{ij}, a_{ij}, p_{ij} stored under a problem."""

    round: int
    sample: str
    accepted: bool
    what: str
    files: list[str] = field(default_factory=list)
    predicted: list[str] = field(default_factory=list)
    fixed: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    passed: int = 0
    total: int = 0
    domain: str = ""
    backfilled: bool = False
    benchmark: str = ""
    policy: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = {
            "round": self.round,
            "sample": self.sample,
            "accepted": self.accepted,
            "backfilled": self.backfilled,
            "what": self.what,
            "files": list(self.files),
            "predicted": list(self.predicted),
            "fixed": list(self.fixed),
            "missed": list(self.missed),
            "passed": self.passed,
            "total": self.total,
            "domain": self.domain,
        }
        if self.benchmark:
            data["benchmark"] = self.benchmark
        if self.policy:
            data["policy"] = self.policy
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AttemptRecord":
        return cls(
            round=int(data.get("round", 0)),
            sample=str(data.get("sample", "")),
            accepted=bool(data.get("accepted", False)),
            backfilled=bool(data.get("backfilled", False)),
            what=str(data.get("what", "")),
            files=list(data.get("files", [])),
            predicted=list(data.get("predicted", [])),
            fixed=list(data.get("fixed", [])),
            missed=list(data.get("missed", [])),
            passed=int(data.get("passed", 0)),
            total=int(data.get("total", 0)),
            domain=str(data.get("domain", "")),
            benchmark=str(data.get("benchmark", "")),
            policy=str(data.get("policy", "")),
        )


@dataclass
class ProblemEntry:
    """Problem-grouped SIM entry m_i = (c_i, [(a_{ij}, o_{ij}, p_{ij})]_j)."""

    id: str
    name: str
    opened_round: int
    attempts: list[AttemptRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "opened_round": self.opened_round,
            "attempts": [a.to_dict() for a in self.attempts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProblemEntry":
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            opened_round=int(data.get("opened_round", 0)),
            attempts=[
                AttemptRecord.from_dict(a) for a in data.get("attempts", [])
            ],
        )


class SelfImprovementMemory:
    """
    Persistent Self-Improvement Memory (SIM) store.

    Groups harness edits by recurring root-cause hypotheses and records
    rationales, pre-evaluation predictions, post-evaluation outcomes, and
    provenance across continual RSI runs.
    """

    def __init__(self, path: Optional[str] = None):
        self.path = path
        self.next_id: int = 1
        self.carried_from: Optional[dict[str, Any]] = None
        self.aliases: dict[str, str] = {}
        self.problems: list[ProblemEntry] = []
        self._lock = threading.Lock()
        if self.path and os.path.exists(self.path):
            self.load()

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            data: dict[str, Any] = {
                "next_id": self.next_id,
                "aliases": dict(self.aliases),
                "problems": [p.to_dict() for p in self.problems],
            }
            if self.carried_from is not None:
                data["carried_from"] = copy.deepcopy(self.carried_from)
            return data

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], path: Optional[str] = None
    ) -> "SelfImprovementMemory":
        sim = cls(path=None)
        sim.path = path
        sim.next_id = int(data.get("next_id", 1))
        sim.carried_from = (
            copy.deepcopy(data["carried_from"])
            if "carried_from" in data and data["carried_from"] is not None
            else None
        )
        sim.aliases = dict(data.get("aliases", {}))
        sim.problems = [
            ProblemEntry.from_dict(p) for p in data.get("problems", [])
        ]
        return sim

    def load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            loaded = SelfImprovementMemory.from_dict(data, path=self.path)
            with self._lock:
                self.next_id = loaded.next_id
                self.carried_from = loaded.carried_from
                self.aliases = loaded.aliases
                self.problems = loaded.problems
        except Exception:
            logger.exception("Failed to load SIM from %s", self.path)

    def save(self, path: Optional[str] = None) -> None:
        target = path or self.path
        if not target:
            return
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
        snapshot = self.to_dict()
        try:
            with open(target, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2)
        except Exception:
            logger.exception("Failed to save SIM to %s", target)

    def clear(self) -> None:
        with self._lock:
            self.next_id = 1
            self.carried_from = None
            self.aliases = {}
            self.problems = []
        if self.path:
            self.save()

    def _resolve_id_unlocked(self, problem_id: str) -> str:
        cur = problem_id
        seen: set[str] = set()
        while cur in self.aliases and cur not in seen:
            seen.add(cur)
            cur = self.aliases[cur]
        return cur

    def resolve_id(self, problem_id: str) -> str:
        with self._lock:
            return self._resolve_id_unlocked(problem_id)

    def find_problem_by_id(self, problem_id: str) -> Optional[ProblemEntry]:
        with self._lock:
            canonical = self._resolve_id_unlocked(problem_id)
            for p in self.problems:
                if p.id == canonical:
                    return p
            return None

    def find_problem_by_name(self, name: str) -> Optional[ProblemEntry]:
        with self._lock:
            for p in self.problems:
                if p.name == name:
                    return p
            return None

    def merge_identical_root_causes(self) -> dict[str, str]:
        """
        Deterministically merge entries with identical root-cause text,
        preserving all attempts and recording aliases (e.g., P6 -> P5).
        """
        merged_map: dict[str, str] = {}
        with self._lock:
            by_name: dict[str, ProblemEntry] = {}
            kept: list[ProblemEntry] = []
            for entry in self.problems:
                if entry.name not in by_name:
                    by_name[entry.name] = entry
                    kept.append(entry)
                else:
                    canonical = by_name[entry.name]
                    canonical.attempts.extend(entry.attempts)
                    canonical.opened_round = min(
                        canonical.opened_round, entry.opened_round
                    )
                    self.aliases[entry.id] = canonical.id
                    merged_map[entry.id] = canonical.id
            # Re-point any existing aliases that referenced merged IDs
            for src, dst in list(self.aliases.items()):
                self.aliases[src] = self._resolve_id_unlocked(dst)
            self.problems = kept
        if merged_map and self.path:
            self.save()
        return merged_map

    def update(
        self,
        attempt: Optional[AttemptRecord],
        problem_id: Optional[str] = None,
        root_cause: Optional[str] = None,
    ) -> Optional[ProblemEntry]:
        """
        Update SIM: M_{t+1} = U(M_t, e_t).

        If attempt is None (no edit accepted, e_t = empty), leaves M_t unchanged.
        Otherwise appends the attempt to the cited problem_id, merges into an
        existing entry with identical root_cause text, or creates a new entry.
        """
        if attempt is None:
            return None

        with self._lock:
            target: Optional[ProblemEntry] = None
            if problem_id:
                canonical = self._resolve_id_unlocked(problem_id)
                for p in self.problems:
                    if p.id == canonical:
                        target = p
                        break

            if target is None and root_cause:
                for p in self.problems:
                    if p.name == root_cause:
                        target = p
                        break

            if target is None:
                cause_text = (root_cause or "").strip()
                if not cause_text:
                    cause_text = f"Unspecified root cause (round {attempt.round})"
                new_id = f"P{self.next_id}"
                self.next_id += 1
                target = ProblemEntry(
                    id=new_id,
                    name=cause_text,
                    opened_round=attempt.round,
                    attempts=[],
                )
                self.problems.append(target)

            target.attempts.append(attempt)

        if self.path:
            self.save()
        return target

    def transfer(
        self,
        source_run: str,
        target_run: str,
        source_domain: str,
        condition: str = "full_sim",
        path: Optional[str] = None,
    ) -> "SelfImprovementMemory":
        """
        Create a target SIM initialized from this source SIM under one of the
        four CRSI conditions: cold_start, harness_transfer, problem_only, full_sim.
        """
        if condition not in TRANSFER_CONDITIONS:
            raise ValueError(
                f"Unknown transfer condition {condition!r}; "
                f"expected one of {TRANSFER_CONDITIONS}"
            )

        target = SelfImprovementMemory(path=None)
        target.path = path

        if condition in ("cold_start", "harness_transfer"):
            if path:
                target.save()
            return target

        with self._lock:
            target.next_id = self.next_id
            target.aliases = dict(self.aliases)
            target.carried_from = {
                "arm": source_run,
                "domain": source_domain,
                "into": target_run,
            }
            if condition == "problem_only":
                target.problems = [
                    ProblemEntry(
                        id=p.id,
                        name=p.name,
                        opened_round=p.opened_round,
                        attempts=[],
                    )
                    for p in self.problems
                ]
            else:  # full_sim
                target.problems = copy.deepcopy(self.problems)

        if path:
            target.save()
        return target

    def format_for_prompt(self, condition: str = "full_sim") -> str:
        """
        Render the complete SIM (no retrieval or truncation) for Proposer and
        Selector system prompts, including Appendix D.2 usage instructions.
        """
        if condition in ("cold_start", "harness_transfer"):
            return ""

        with self._lock:
            if not self.problems:
                return (
                    f"{SIM_PROMPT_GUIDANCE}\n\n"
                    "Current Self-Improvement Memory: (empty)"
                )

            lines: list[str] = [SIM_PROMPT_GUIDANCE, "", "Current Self-Improvement Memory:"]
            if self.carried_from:
                lines.append(
                    f"Carried from: arm={self.carried_from.get('arm')}, "
                    f"domain={self.carried_from.get('domain')}, "
                    f"into={self.carried_from.get('into')}"
                )
            if self.aliases:
                alias_str = ", ".join(
                    f"{k}->{v}" for k, v in sorted(self.aliases.items())
                )
                lines.append(f"Merged aliases: {alias_str}")

            for p in self.problems:
                lines.append(
                    f"\n[{p.id}] {p.name} (opened_round={p.opened_round})"
                )
                if condition == "problem_only" or not p.attempts:
                    continue
                for a in p.attempts:
                    prov = f"domain={a.domain}"
                    if a.benchmark:
                        prov += f", benchmark={a.benchmark}"
                    if a.policy:
                        prov += f", policy={a.policy}"
                    status = "ACCEPTED" if a.accepted else "REJECTED"
                    lines.append(
                        f"  - round={a.round} sample={a.sample} [{status}] "
                        f"score={a.passed}/{a.total} ({prov})"
                    )
                    lines.append(f"    what: {a.what}")
                    if a.files:
                        lines.append(f"    files: {', '.join(a.files)}")
                    if a.predicted or a.fixed or a.missed:
                        lines.append(
                            f"    predicted={a.predicted} fixed={a.fixed} "
                            f"missed={a.missed}"
                        )
            return "\n".join(lines)


_global_sim: Optional[SelfImprovementMemory] = None
_sim_lock = threading.Lock()


def get_sim_store(path: str = DEFAULT_SIM_FILE) -> SelfImprovementMemory:
    global _global_sim
    if _global_sim is None or _global_sim.path != path:
        with _sim_lock:
            if _global_sim is None or _global_sim.path != path:
                _global_sim = SelfImprovementMemory(path=path)
    return _global_sim
