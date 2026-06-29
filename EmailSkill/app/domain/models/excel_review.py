from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from app.domain.models.autofix import FieldPatch


@dataclass
class ReviewBlock:
    block_id: str
    group_key: str
    scope_type: str
    row_numbers: list[int]
    window_index: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewFinding:
    finding_id: str
    rule_id: str
    level: str
    severity: str
    message: str
    row_numbers: list[int] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    review_block_id: str = ""
    source: str = "rule_engine"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewSuggestion:
    suggestion_id: str
    row_number: int
    column_name: str
    suggested_value: Any
    current_value: Any = None
    reason: str = ""
    confidence: float = 0.0
    action: str = "manual_review"
    source_rule_ids: list[str] = field(default_factory=list)
    review_block_id: str = ""
    source: str = "rule_engine"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_field_patch(self) -> FieldPatch:
        return FieldPatch(
            row_number=self.row_number,
            column_name=self.column_name,
            new_value=self.suggested_value,
            reason=self.reason,
            confidence=self.confidence,
        )


@dataclass
class GlobalReviewIssue:
    issue_id: str
    issue_type: str
    severity: str
    message: str
    related_suggestion_ids: list[str] = field(default_factory=list)
    row_numbers: list[int] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GlobalReviewDecision:
    status: str
    conclusion: str
    issues: list[GlobalReviewIssue] = field(default_factory=list)
    approved_suggestion_ids: list[str] = field(default_factory=list)
    blocked_suggestion_ids: list[str] = field(default_factory=list)
    source: str = "program"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "conclusion": self.conclusion,
            "issues": [issue.to_dict() for issue in self.issues],
            "approved_suggestion_ids": list(self.approved_suggestion_ids),
            "blocked_suggestion_ids": list(self.blocked_suggestion_ids),
            "source": self.source,
        }

