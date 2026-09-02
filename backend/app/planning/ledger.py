"""Dual Session Ledger: outer task_ledger survives; inner progress is reset."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

LAYER_KEYS = (
    "model",
    "persistence",
    "service",
    "api",
    "worker",
    "config",
    "types",
    "ui",
    "tests",
    "wiring",
    "docs",
)

Status = Literal[
    "exploring",
    "locating",
    "reasoning",
    "questioning",
    "composing",
    "ready",
    "failed",
]


def _layer_pending() -> dict[str, Any]:
    return {"state": "missing", "reason": "not yet audited"}


def empty_layer_coverage() -> dict[str, dict[str, str]]:
    return {key: _layer_pending() for key in LAYER_KEYS}


def empty_change_set() -> dict[str, list[dict[str, Any]]]:
    return {"modify": [], "create": [], "wire": [], "read": []}


def empty_progress() -> dict[str, Any]:
    return {
        "locate_step": "tree",
        "seeds": [],
        "graph_frontier": [],
        "inner_round": 0,
        "stall_count": 0,
        "reflection": "",
        "last_deepen_reason": "",
    }


def empty_task_ledger() -> dict[str, Any]:
    return {
        "facts": [],
        "inferences": [],
        "rejected_concerns": [],
        "open_decisions": [],
        "competing_designs": {
            "A": {"name": "", "summary": "", "files": []},
            "B": {"name": "", "summary": "", "files": []},
        },
        "design_diff": {"agree": [], "diverge": []},
        "change_set": empty_change_set(),
        "layer_coverage": empty_layer_coverage(),
        "pending_questions": [],
        "answer_log": [],
        "shown_inferences": [],
        "rejected_option_labels": [],
        "change_set_fixed_point": False,
        "prompt_critic_passed": False,
        "allow_abstain_ship": False,
        "winning_design": None,
        "intent": {
            "goal": "",
            "change_type": "new_feature",
            "non_goals": [],
            "acceptance": [],
        },
    }


def change_entry(
    *,
    path: str,
    symbols: list[str] | None = None,
    why: str = "",
    change: str = "",
    do_not: str = "",
    evidence: str = "",
) -> dict[str, Any]:
    return {
        "path": path.replace("\\", "/"),
        "symbols": list(symbols or []),
        "why": why,
        "change": change,
        "do_not": do_not,
        "evidence": evidence,
    }


def create_entry(
    *,
    path: str,
    purpose: str = "",
    pattern_from: str = "",
    public_surface: list[str] | None = None,
    what_goes_here: str = "",
    wired_from: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "path": path.replace("\\", "/"),
        "purpose": purpose,
        "pattern_from": (pattern_from or "").replace("\\", "/"),
        "public_surface": list(public_surface or []),
        "what_goes_here": what_goes_here,
        "wired_from": list(wired_from or []),
    }


def read_entry(*, path: str, why: str = "") -> dict[str, Any]:
    return {"path": path.replace("\\", "/"), "why": why}


def _paths_in_bucket(entries: list[dict[str, Any]]) -> set[str]:
    return {str(e.get("path") or "").replace("\\", "/") for e in entries if e.get("path")}


@dataclass
class PlanningLedger:
    v: int = 1
    status: str = "exploring"
    round: int = 0
    original_request: str = ""
    task_ledger: dict[str, Any] = field(default_factory=empty_task_ledger)
    progress: dict[str, Any] = field(default_factory=empty_progress)

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.v,
            "status": self.status,
            "round": self.round,
            "original_request": self.original_request,
            "task_ledger": self.task_ledger,
            "progress": self.progress,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> PlanningLedger:
        if not data:
            return new_ledger("")
        tl = empty_task_ledger()
        incoming_tl = data.get("task_ledger") or {}
        tl.update(incoming_tl)
        if not isinstance(tl.get("change_set"), dict):
            tl["change_set"] = empty_change_set()
        else:
            cs = empty_change_set()
            cs.update(tl["change_set"])
            tl["change_set"] = cs
        if not isinstance(tl.get("layer_coverage"), dict) or not tl["layer_coverage"]:
            tl["layer_coverage"] = empty_layer_coverage()
        else:
            coverage = empty_layer_coverage()
            coverage.update(tl["layer_coverage"])
            tl["layer_coverage"] = coverage
        if not isinstance(tl.get("rejected_option_labels"), list):
            tl["rejected_option_labels"] = []
        if not isinstance(tl.get("facts"), list):
            tl["facts"] = []
        if "winning_design" not in tl:
            tl["winning_design"] = None
        prog = empty_progress()
        incoming_p = data.get("progress") or {}
        prog.update(incoming_p)
        return cls(
            v=int(data.get("v") or 1),
            status=str(data.get("status") or "exploring"),
            round=int(data.get("round") or 0),
            original_request=str(data.get("original_request") or ""),
            task_ledger=tl,
            progress=prog,
        )

    def reset_progress(self, *, keep_stall: bool = False, keep_reflection: bool = False) -> None:
        stall = int(self.progress.get("stall_count") or 0) if keep_stall else 0
        reflection = str(self.progress.get("reflection") or "") if keep_reflection else ""
        inner = int(self.progress.get("inner_round") or 0)
        self.progress = empty_progress()
        self.progress["stall_count"] = stall
        self.progress["reflection"] = reflection
        self.progress["inner_round"] = inner

    def invalidate_change_set_on_answer(self) -> None:
        """User answer: keep facts/log, wipe CHANGE SET and inner progress."""
        self.task_ledger["change_set"] = empty_change_set()
        self.task_ledger["layer_coverage"] = empty_layer_coverage()
        self.task_ledger["pending_questions"] = []
        self.task_ledger["change_set_fixed_point"] = False
        self.task_ledger["prompt_critic_passed"] = False
        self.task_ledger["open_decisions"] = []
        self.round += 1
        self.reset_progress()

    def add_fact(
        self,
        claim: str,
        *,
        evidence_paths: list[str] | None = None,
        source: str = "index",
    ) -> None:
        facts: list[dict[str, Any]] = self.task_ledger.setdefault("facts", [])
        claim_n = (claim or "").strip()
        if not claim_n:
            return
        existing = {str(f.get("claim") or "").strip().lower() for f in facts}
        if claim_n.lower() in existing:
            return
        facts.append(
            {
                "claim": claim_n,
                "evidence_paths": list(evidence_paths or []),
                "source": source,
            }
        )

    def reject_concern(self, concern: str) -> None:
        rejected: list[str] = self.task_ledger.setdefault("rejected_concerns", [])
        c = (concern or "").strip().lower()
        if c and c not in rejected:
            rejected.append(c)

    def change_set_paths(self) -> set[str]:
        cs = self.task_ledger.get("change_set") or empty_change_set()
        out: set[str] = set()
        for bucket in ("modify", "create", "wire", "read"):
            out |= _paths_in_bucket(cs.get(bucket) or [])
        return {p for p in out if p}

    def upsert_change(self, bucket: str, entry: dict[str, Any]) -> bool:
        """Insert or merge by path. Returns True if the set grew or fields changed."""
        cs = self.task_ledger.setdefault("change_set", empty_change_set())
        rows: list[dict[str, Any]] = cs.setdefault(bucket, [])
        path = str(entry.get("path") or "").replace("\\", "/")
        if not path:
            return False
        entry = dict(entry)
        entry["path"] = path
        for i, existing in enumerate(rows):
            if str(existing.get("path") or "").replace("\\", "/") == path:
                merged = dict(existing)
                changed = False
                for key, val in entry.items():
                    if key == "path":
                        continue
                    if isinstance(val, list):
                        old = list(merged.get(key) or [])
                        new = list(dict.fromkeys(old + [x for x in val if x not in old]))
                        if new != old:
                            merged[key] = new
                            changed = True
                    elif val and not merged.get(key):
                        merged[key] = val
                        changed = True
                rows[i] = merged
                return changed
        rows.append(entry)
        return True

    def pending_questions(self) -> list[dict[str, Any]]:
        return list(self.task_ledger.get("pending_questions") or [])

    def shown_inferences(self) -> list[dict[str, Any]]:
        shown = list(self.task_ledger.get("shown_inferences") or [])
        if shown:
            return shown
        return list(self.task_ledger.get("inferences") or [])

    def change_set_counts(self) -> dict[str, int]:
        cs = self.task_ledger.get("change_set") or empty_change_set()
        return {k: len(cs.get(k) or []) for k in ("modify", "create", "wire", "read")}

    def has_winning_design(self) -> bool:
        wd = self.task_ledger.get("winning_design")
        if isinstance(wd, dict) and (wd.get("name") or wd.get("implies") or wd.get("files")):
            return True
        b = ((self.task_ledger.get("competing_designs") or {}).get("B") or {})
        return str(b.get("name") or "").strip().lower() == "(rejected)"

    def no_analog_facts(self) -> set[str]:
        out: set[str] = set()
        for fact in self.task_ledger.get("facts") or []:
            claim = str(fact.get("claim") or "")
            if claim.startswith("no_analog:"):
                out.add(claim.split(":", 1)[1].strip().replace("\\", "/"))
        return out


def new_ledger(original_request: str) -> PlanningLedger:
    return PlanningLedger(
        v=1,
        status="exploring",
        round=0,
        original_request=(original_request or "").strip(),
        task_ledger=empty_task_ledger(),
        progress=empty_progress(),
    )


def planning_payload_summary(ledger: PlanningLedger | dict[str, Any] | None) -> dict[str, Any]:
    """Compact fields for list/GET without dumping the full CHANGE SET."""
    if ledger is None:
        return {
            "planning_status": None,
            "pending_questions": [],
            "shown_inferences": [],
        }
    obj = ledger if isinstance(ledger, PlanningLedger) else PlanningLedger.from_dict(ledger)
    return {
        "planning_status": obj.status,
        "pending_questions": obj.pending_questions() if obj.status == "questioning" else [],
        "shown_inferences": obj.shown_inferences() if obj.status in {"questioning", "ready"} else [],
        "round": obj.round,
        "change_set_counts": obj.change_set_counts(),
    }
