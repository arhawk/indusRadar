"""J01–J10 fixed task definitions (architecture master §5). Labels are closed enums."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from indusradar.jev.adapter import JevTaskKind


class JevTaskId(str, Enum):
    J01 = "J01_TOPIC_CLASSIFICATION"
    J02 = "J02_EVENT_TYPE"
    J03 = "J03_EVIDENCE_CLASSIFICATION"
    J04 = "J04_EVENT_STAGE"
    J05 = "J05_IMPACT_DIRECTION"
    J06 = "J06_IMPORTANCE_SCORE"
    J07 = "J07_RISK_TYPE"
    J08 = "J08_RISK_SCORE"
    J09 = "J09_DIRECT_EVIDENCE"
    J10 = "J10_ENTITY_RECOGNITION"


TASK_VERSION = "1.0"

J01_LABELS = [
    "MACRO",
    "MONETARY",
    "GEOPOLITICS",
    "EXPORT_CONTROL",
    "AI_CAPEX",
    "OPTICAL_MODULE",
    "OPTICAL_CHIP",
    "HBM",
    "MEMORY",
    "ADVANCED_PACKAGING",
    "SEMICONDUCTOR_EQUIPMENT",
    "SEMICONDUCTOR_MATERIAL",
    "AI_SSD",
    "INFERENCE_COMPUTE",
    "ASIC",
    "ROBOTICS",
    "COMPANY",
    "OTHER",
    "UNKNOWN",
]

J02_LABELS = [
    "ORDER",
    "CUSTOMER_VALIDATION",
    "CUSTOMER_CHANGE",
    "CAPEX",
    "PRODUCT_RELEASE",
    "TECHNOLOGY_ITERATION",
    "CAPACITY_EXPANSION",
    "CAPACITY_RAMP",
    "TENDER",
    "BID_WINNING",
    "CONTRACT",
    "PRICE_CHANGE",
    "CUT_ORDER",
    "DELAY",
    "REGULATION",
    "EXPORT_RESTRICTION",
    "FINANCIAL_RESULT",
    "MANAGEMENT_GUIDANCE",
    "PATENT",
    "OTHER",
    "UNKNOWN",
]

J03_EVIDENCE_GRADES = ["E1", "E2", "E3", "E4", "E5", "UNKNOWN"]
J03_EVENT_STATUS = [
    "CONFIRMED",
    "REPORTED",
    "RUMORED",
    "CONFLICTED",
    "UNKNOWN",
]
J03_COMPLETENESS = ["C0", "C1", "C2", "C3", "C4", "UNKNOWN"]
J03_DIRECT = ["YES", "NO", "UNKNOWN"]

J04_LABELS = [
    "ANNOUNCED",
    "PLANNED",
    "APPROVED",
    "UNDER_CONSTRUCTION",
    "EQUIPMENT_INSTALLED",
    "TESTING",
    "CUSTOMER_VALIDATION",
    "PILOT_PRODUCTION",
    "MASS_PRODUCTION",
    "DELIVERED",
    "COMPLETED",
    "CANCELLED",
    "DELAYED",
    "UNKNOWN",
]

J05_LABELS = [
    "STRONG_POSITIVE",
    "POSITIVE",
    "NEUTRAL",
    "NEGATIVE",
    "STRONG_NEGATIVE",
    "UNKNOWN",
]
J05_HORIZON = ["SHORT", "MEDIUM", "LONG", "UNKNOWN"]
J05_DIRECTNESS = ["DIRECT", "INDIRECT", "UNKNOWN"]

J07_LABELS = [
    "GEOPOLITICAL_RISK",
    "EXPORT_CONTROL_RISK",
    "ORDER_DECLINE_RISK",
    "CUSTOMER_CONCENTRATION_RISK",
    "CAPACITY_OVEREXPANSION_RISK",
    "TECHNOLOGY_SUBSTITUTION_RISK",
    "PRICE_DECLINE_RISK",
    "LIQUIDITY_RISK",
    "COMPETITION_RISK",
    "POLICY_RISK",
    "EXECUTION_RISK",
    "OTHER",
    "UNKNOWN",
]

J09_LABELS = ["YES", "NO", "UNKNOWN"]

J10_ENTITY_TYPES = [
    "COMPANY",
    "PRODUCT",
    "CUSTOMER",
    "SUPPLIER",
    "SEGMENT",
    "EVENT",
    "PROJECT",
    "UNKNOWN",
]

# SystemOne Score allows at most 10 ordered levels (indices 0..9 → mapped to 0–10).
J06_SCORE_LEVELS = [
    "Negligible: no meaningful industry or company relevance",
    "Minimal: local noise or weakly related mention",
    "Low: minor company-specific detail without chain impact",
    "Limited: narrow segment relevance, weak evidence",
    "Moderate: notable company ops signal, limited scope",
    "Material: clear segment supply/demand or ops impact",
    "Elevated: multi-factor industry-scope signal",
    "High: strong ops/trend evidence with broad relevance",
    "Very high: chain-wide or multi-company impact",
    "Critical: industry-moving event with strong direct evidence",
]

J08_SCORE_LEVELS = [
    "Negligible risk: no credible risk signal",
    "Minimal risk: remote / speculative concern",
    "Low risk: limited probability or impact",
    "Contained risk: localized, manageable exposure",
    "Moderate risk: credible but bounded exposure",
    "Elevated risk: material probability or impact",
    "High risk: significant probability and impact",
    "Severe risk: broad scope or lasting damage path",
    "Critical risk: high probability of major loss",
    "Extreme risk: systemic / irreversible threat signal",
]


@dataclass(frozen=True)
class JevTaskDefinition:
    task_id: str
    kind: JevTaskKind
    version: str
    title: str
    description: str
    labels: list[str] = field(default_factory=list)
    score_scale: tuple[float, float] | None = None
    score_levels: list[str] = field(default_factory=list)
    result_required: list[str] = field(default_factory=list)
    schema_name: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "kind": self.kind.value,
            "version": self.version,
            "title": self.title,
            "description": self.description,
            "labels": list(self.labels),
            "score_scale": list(self.score_scale) if self.score_scale else None,
            "score_levels": list(self.score_levels) if self.score_levels else None,
            "result_required": list(self.result_required),
            "schema_name": self.schema_name,
            "notes": self.notes,
        }


def build_task_catalog() -> dict[str, JevTaskDefinition]:
    """Closed registry — no free-form labels outside these definitions."""
    defs = [
        JevTaskDefinition(
            task_id=JevTaskId.J01.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="新闻主题分类",
            description="Classify primary industry topic for a document.",
            labels=list(J01_LABELS),
            result_required=["primary_topic", "secondary_topics", "classification_confidence"],
            schema_name="j01_topic",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J02.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="事件类型分类",
            description="Classify event type for a document/event.",
            labels=list(J02_LABELS),
            result_required=["event_type", "secondary_event_types", "event_summary"],
            schema_name="j02_event_type",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J03.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="证据等级分类",
            description="Evidence grade / status / completeness. Marketing tone must not raise grade.",
            labels=list(J03_EVIDENCE_GRADES),
            result_required=[
                "evidence_grade",
                "event_status",
                "evidence_completeness",
                "direct_evidence",
            ],
            schema_name="j03_evidence",
            notes="independent_source_count is Python-only; Jev must not invent it.",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J04.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="事件进展阶段",
            description="Progress stage for orders/capacity/product events.",
            labels=list(J04_LABELS),
            result_required=["event_stage"],
            schema_name="j04_stage",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J05.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="影响方向",
            description="Impact direction for a company/segment.",
            labels=list(J05_LABELS),
            result_required=["impact_direction", "time_horizon", "direct_or_indirect"],
            schema_name="j05_impact",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J06.value,
            kind=JevTaskKind.SCORE,
            version=TASK_VERSION,
            title="事件重要性 Score",
            description="Importance 0–10; missing evidence dimensions stay null (not mid-score).",
            labels=[],
            score_scale=(0.0, 10.0),
            score_levels=list(J06_SCORE_LEVELS),
            result_required=["importance_score", "dimension_scores"],
            schema_name="j06_importance",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J07.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="风险事件分类",
            description="Risk type classification.",
            labels=list(J07_LABELS),
            result_required=["risk_type"],
            schema_name="j07_risk_type",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J08.value,
            kind=JevTaskKind.SCORE,
            version=TASK_VERSION,
            title="风险等级 Score",
            description="Risk score 0–10 with probability vs impact kept separate; null when unknown.",
            labels=[],
            score_scale=(0.0, 10.0),
            score_levels=list(J08_SCORE_LEVELS),
            result_required=["risk_score", "probability_score", "impact_score"],
            schema_name="j08_risk_score",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J09.value,
            kind=JevTaskKind.NOUL,
            version=TASK_VERSION,
            title="是否存在明确证据",
            description="YES/NO/UNKNOWN for direct evidence questions. Missing evidence ≠ NO.",
            labels=list(J09_LABELS),
            result_required=["answer", "evidence_question"],
            schema_name="j09_direct_evidence",
        ),
        JevTaskDefinition(
            task_id=JevTaskId.J10.value,
            kind=JevTaskKind.CHOICE,
            version=TASK_VERSION,
            title="公司与产业链实体识别",
            description="Propose entities; must not create unverified master data.",
            labels=list(J10_ENTITY_TYPES),
            result_required=["entities"],
            schema_name="j10_entities",
        ),
    ]
    return {d.task_id: d for d in defs}
