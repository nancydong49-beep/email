from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class StructuredError:
    row_number: Optional[int]
    column_name: Optional[str]
    error_type: str
    raw_message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FieldPatch:
    row_number: int
    column_name: str
    new_value: Any
    reason: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LLMDecision:
    can_auto_fix: bool
    confidence: float
    reason: str
    patches: list[FieldPatch] = field(default_factory=list)
    issues: list[StructuredError] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "can_auto_fix": self.can_auto_fix,
            "confidence": self.confidence,
            "reason": self.reason,
            "patches": [patch.to_dict() for patch in self.patches],
            "issues": [issue.to_dict() for issue in self.issues],
        }

