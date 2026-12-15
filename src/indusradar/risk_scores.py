"""Gap E — geo/macro risk scores 0–10 (architecture §7).

Three-layer pipeline:
1. Python extracts quantitative features (events, macro deltas, evidence links).
2. Jev classification (J07 risk_type / J08 risk_score) is read when present —
   never invented.
3. Python fixed rules produce probability / impact / total scores.
4. GPT explains only when a scored slot has evidence_refs (soft-fail without key).

No evidence / insufficient macro → score=null + NOT_AVAILABLE (never a mid default).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import (
    EventEvidenceRow,
    EventRow,
    GptAnalysisRow,
    JevResultRow,
    MacroObservationRow,
)
from indusradar.reports.status import MISSING_SOFT, NOT_AVAILABLE, NOT_AVAILABLE_ZH
from indusradar.settings import Settings, get_settings

RULE_VERSION = "risk_rules_v1"
GPT_EXPLAIN_PROMPT = "risk_explain_v1"

RiskKey = Literal[
    "overseas_cut",
    "fed_liquidity",
    "overseas_order_cut",
    "domestic_hedge",
]

RISK_KEYS: tuple[RiskKey, ...] = (
    "overseas_cut",
    "fed_liquidity",
    "overseas_order_cut",
    "domestic_hedge",
)

DAILY_LABELS: dict[RiskKey, str] = {
    "overseas_cut": "海外切割风险",
    "fed_liquidity": "美联储流动性风险",
    "overseas_order_cut": "海外砍单风险",
    "domestic_hedge": "国内对冲政策力度",
}

# J07 labels that reinforce each daily risk bucket (architecture §5.7 / §7).
J07_BY_KEY: dict[RiskKey, frozenset[str]] = {
    "overseas_cut": frozenset(
        {"GEOPOLITICAL_RISK", "EXPORT_CONTROL_RISK"}
    ),
    "fed_liquidity": frozenset({"LIQUIDITY_RISK"}),
    "overseas_order_cut": frozenset(
        {"ORDER_DECLINE_RISK", "CUSTOMER_CONCENTRATION_RISK"}
    ),
    "domestic_hedge": frozenset({"POLICY_RISK"}),
}

GRADE_POINTS: dict[str, float] = {
    "E1": 3.0,
    "E2": 2.5,
    "E3": 2.0,
    "E4": 1.0,
    "E5": 0.5,
}

STATUS_MULT: dict[str, float] = {
    "CONFIRMED": 1.0,
    "OFFICIAL": 1.0,
    "IMPLEMENTED": 1.0,
    "REPORTED": 0.85,
    "ANNOUNCED": 0.8,
    "RUMOR": 0.35,
    "UNKNOWN": 0.4,
    "CONFLICTED": 0.55,
}

# Fixed combination weights (documented; not LLM-chosen).
W_PROBABILITY = 0.45
W_IMPACT = 0.55

# Macro lookback for Fed liquidity deltas (calendar days).
MACRO_LOOKBACK_DAYS = 10

# Fixed bp / index thresholds for liquidity stress (documented).
LIQ_2Y_BP = 0.15  # +15 bp → tighter
LIQ_10Y_BP = 0.15
LIQ_DXY_PTS = 1.0  # +1 index point → tighter USD
LIQ_SPREAD_NARROW_BP = 0.10  # 2s10s narrowing

CUT_KEYWORDS = ("出口管制", "实体清单", "切割", "制裁", "断供", "export", "entity list", "sanction")
# EXPORT_RESTRICTION alone is enough; REGULATION needs geo keywords/topics (not domestic policy).
CUT_TYPES = frozenset({"EXPORT_RESTRICTION"})
CUT_TOPICS = frozenset({"EXPORT_CONTROL", "GEOPOLITICS"})

FED_KEYWORDS = ("美联储", "fed", "降息", "加息", "流动性", "fomc", "缩表", "qt")
FED_TOPICS = frozenset({"MONETARY", "MACRO"})

ORDER_KEYWORDS = ("砍单", "cut order", "需求下滑", "订单取消", "延期订单", "order cancel")
ORDER_TYPES = frozenset({"CUT_ORDER", "DELAY"})

POLICY_KEYWORDS = (
    "产业政策",
    "补贴",
    "国产替代",
    "专项债",
    "对冲",
    "大基金",
    "落地",
    "中标",
)
POLICY_TYPES = frozenset({"REGULATION", "TENDER", "BID_WINNING", "POLICY"})
POLICY_EXECUTION_KW = ("落地", "中标", "投放", "开工", "量产导入", "专项债发行")
POLICY_PLAN_ONLY_KW = ("规划", "征求意见", "草案", "研究制定", "拟出台")


@dataclass
class MacroDelta:
    series_id: str
    first_value: float
    last_value: float
    delta: float
    first_date: date
    last_date: date
    provider: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "series_id": self.series_id,
            "first_value": self.first_value,
            "last_value": self.last_value,
            "delta": self.delta,
            "first_date": self.first_date.isoformat(),
            "last_date": self.last_date.isoformat(),
            "provider": self.provider,
        }


@dataclass
class EventFeature:
    event_id: str
    evidence_grade: str | None
    event_status: str | None
    event_type: str | None
    importance_score: float | None
    impact_direction: str | None
    has_evidence: bool
    evidence_refs: list[str] = field(default_factory=list)
    j07_risk_type: str | None = None
    j08_risk_score: float | None = None
    j08_probability: float | None = None
    j08_impact: float | None = None
    keyword_hits: list[str] = field(default_factory=list)
    title: str = ""


@dataclass
class RiskScoreResult:
    key: RiskKey
    label: str
    score: float | None
    probability_score: float | None
    impact_score: float | None
    score_status: str  # SCORED | NOT_AVAILABLE | PARTIAL
    rule_version: str
    features: dict[str, Any]
    jev_classifications: list[str]
    evidence_refs: list[str]
    events: list[str]
    display: str
    note: str
    gpt_explain: str | None = None
    gpt_explain_status: str = NOT_AVAILABLE

    def as_slot(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "probability_score": self.probability_score,
            "impact_score": self.impact_score,
            "score_status": self.score_status,
            "rule_version": self.rule_version,
            "display": self.display,
            "evidence_refs": list(self.evidence_refs),
            "events": list(self.events),
            "jev_classifications": list(self.jev_classifications),
            "features": self.features,
            "note": self.note,
            "gpt_explain": self.gpt_explain,
            "gpt_explain_status": self.gpt_explain_status,
            # Research upgrade fields (filled by enrich_risk_slot)
            "score_change": None,
            "prior_score_status": None,
            "change_status": "UNDETERMINED",
            "transmission_mechanism": [],
            "portfolio_exposure": [],
            "pending_verification": None,
        }


def evidence_refs_for(session: Session, event_id: str, *, limit: int = 4) -> list[str]:
    links = list(
        session.scalars(
            select(EventEvidenceRow)
            .where(EventEvidenceRow.event_id == event_id)
            .order_by(EventEvidenceRow.id)
            .limit(limit)
        ).all()
    )
    out: list[str] = []
    for lnk in links:
        grade = lnk.evidence_grade or "?"
        excerpt = (lnk.evidence_excerpt or "")[:80]
        out.append(
            f"{lnk.document_id[:12]}… role={lnk.evidence_role} grade={grade} {excerpt}"
        )
    return out


def has_evidence_link(session: Session, event_id: str) -> bool:
    return (
        session.scalar(
            select(EventEvidenceRow.id).where(EventEvidenceRow.event_id == event_id).limit(1)
        )
        is not None
    )


def _parse_jev_summary(row: EventRow) -> dict[str, Any]:
    try:
        data = json.loads(row.jev_summary_json or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _pick_jev_field(summary: dict[str, Any], task_id: str, field: str) -> Any:
    block = summary.get(task_id) or summary.get(task_id.split("_")[0])
    if not isinstance(block, dict):
        # Flat summary fallback
        if field in summary:
            return summary.get(field)
        return None
    result = block.get("result") or block
    if isinstance(result, dict):
        return result.get(field)
    return None


def load_j08_from_results(
    session: Session, event_id: str
) -> tuple[float | None, float | None, float | None]:
    """Return (risk_score, probability_score, impact_score) from latest valid J08 row."""
    rows = list(
        session.scalars(
            select(JevResultRow)
            .where(
                JevResultRow.event_id == event_id,
                JevResultRow.task_id.in_(["J08_RISK_SCORE", "J08"]),
                JevResultRow.validation_status.in_(["ok", "valid", "passed"]),
            )
            .order_by(JevResultRow.id.desc())
            .limit(3)
        ).all()
    )
    for r in rows:
        try:
            payload = json.loads(r.result_json or "{}")
        except json.JSONDecodeError:
            continue
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            result = payload if isinstance(payload, dict) else {}
        risk = _safe_float(result.get("risk_score"))
        prob = _safe_float(result.get("probability_score"))
        impact = _safe_float(result.get("impact_score"))
        if risk is not None or prob is not None or impact is not None:
            return risk, prob, impact
    return None, None, None


def _safe_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _clamp_score(v: float | None) -> float | None:
    if v is None:
        return None
    return round(max(0.0, min(10.0, float(v))), 1)


def _combine(prob: float, impact: float) -> float:
    return _clamp_score(W_PROBABILITY * prob + W_IMPACT * impact) or 0.0


def macro_delta(
    session: Session,
    series_id: str,
    *,
    as_of: date,
    lookback_days: int = MACRO_LOOKBACK_DAYS,
) -> MacroDelta | None:
    """First→last observed value in lookback window. Prefer fred_csv on same day."""
    start = as_of - timedelta(days=lookback_days)
    rows = list(
        session.scalars(
            select(MacroObservationRow)
            .where(
                MacroObservationRow.series_id == series_id,
                MacroObservationRow.observation_date >= start,
                MacroObservationRow.observation_date <= as_of,
            )
            .order_by(MacroObservationRow.observation_date.asc())
        ).all()
    )
    if not rows:
        return None
    by_day: dict[date, MacroObservationRow] = {}
    for r in rows:
        prev = by_day.get(r.observation_date)
        if prev is None or (r.provider == "fred_csv" and prev.provider != "fred_csv"):
            by_day[r.observation_date] = r
    ordered = [by_day[d] for d in sorted(by_day)]
    if len(ordered) < 2:
        return None
    first, last = ordered[0], ordered[-1]
    return MacroDelta(
        series_id=series_id,
        first_value=float(first.value),
        last_value=float(last.value),
        delta=float(last.value) - float(first.value),
        first_date=first.observation_date,
        last_date=last.observation_date,
        provider=last.provider,
    )


def _blob(row: EventRow) -> str:
    return f"{row.title} {row.summary} {row.primary_topic or ''} {row.event_type or ''}".lower()


def _keyword_hits(blob: str, keywords: tuple[str, ...]) -> list[str]:
    return [k for k in keywords if k.lower() in blob]


def _topic_hit(row: EventRow, topics: frozenset[str]) -> bool:
    try:
        topic_list = json.loads(row.topics_json or "[]")
    except json.JSONDecodeError:
        topic_list = []
    pt = (row.primary_topic or "").upper()
    upper = {str(t).upper() for t in topic_list}
    return bool(topics.intersection(upper)) or pt in topics


def match_events_for_key(rows: list[EventRow], key: RiskKey) -> list[EventRow]:
    hits: list[EventRow] = []
    for r in rows:
        blob = _blob(r)
        if key == "overseas_cut":
            type_hit = (r.event_type or "").upper() in CUT_TYPES
            ok = (
                type_hit
                or _topic_hit(r, CUT_TOPICS)
                or bool(_keyword_hits(blob, CUT_KEYWORDS))
            )
        elif key == "fed_liquidity":
            ok = _topic_hit(r, FED_TOPICS) or bool(_keyword_hits(blob, FED_KEYWORDS))
        elif key == "overseas_order_cut":
            ok = bool(_keyword_hits(blob, ORDER_KEYWORDS)) or (
                (r.event_type or "").upper() in ORDER_TYPES
            )
        else:  # domestic_hedge
            ok = bool(_keyword_hits(blob, POLICY_KEYWORDS)) or (
                (r.event_type or "").upper() in POLICY_TYPES
                and _keyword_hits(blob, POLICY_KEYWORDS)
            )
            if not ok and bool(_keyword_hits(blob, POLICY_KEYWORDS)):
                ok = True
        if ok:
            hits.append(r)
    return hits


def build_event_feature(session: Session, row: EventRow, key: RiskKey) -> EventFeature:
    refs = evidence_refs_for(session, row.event_id, limit=3)
    has_ev = bool(refs) or has_evidence_link(session, row.event_id)
    summary = _parse_jev_summary(row)
    j07 = _pick_jev_field(summary, "J07_RISK_TYPE", "risk_type") or _pick_jev_field(
        summary, "J07", "risk_type"
    )
    if j07 is None and (row.event_type or "").upper() in {
        "EXPORT_RESTRICTION",
        "CUT_ORDER",
        "REGULATION",
    }:
        # Soft type→J07 map only when type already classified; still not inventing score.
        j07 = {
            "EXPORT_RESTRICTION": "EXPORT_CONTROL_RISK",
            "CUT_ORDER": "ORDER_DECLINE_RISK",
            "REGULATION": "POLICY_RISK",
        }.get((row.event_type or "").upper())
    j08_risk, j08_prob, j08_impact = load_j08_from_results(session, row.event_id)
    if j08_risk is None:
        j08_risk = _safe_float(_pick_jev_field(summary, "J08_RISK_SCORE", "risk_score"))
    if j08_prob is None:
        j08_prob = _safe_float(
            _pick_jev_field(summary, "J08_RISK_SCORE", "probability_score")
        )
    if j08_impact is None:
        j08_impact = _safe_float(
            _pick_jev_field(summary, "J08_RISK_SCORE", "impact_score")
        )

    kw_map = {
        "overseas_cut": CUT_KEYWORDS,
        "fed_liquidity": FED_KEYWORDS,
        "overseas_order_cut": ORDER_KEYWORDS,
        "domestic_hedge": POLICY_KEYWORDS,
    }
    return EventFeature(
        event_id=row.event_id,
        evidence_grade=(row.evidence_grade or "").upper() or None,
        event_status=(row.event_status or "").upper() or None,
        event_type=(row.event_type or "").upper() or None,
        importance_score=row.importance_score,
        impact_direction=(row.impact_direction or "").upper() or None,
        has_evidence=has_ev,
        evidence_refs=refs,
        j07_risk_type=str(j07).upper() if j07 else None,
        j08_risk_score=j08_risk,
        j08_probability=j08_prob,
        j08_impact=j08_impact,
        keyword_hits=_keyword_hits(_blob(row), kw_map[key]),
        title=row.title or "",
    )


def _probability_from_features(feats: list[EventFeature]) -> float | None:
    evidenced = [f for f in feats if f.has_evidence]
    if not evidenced:
        return None
    scores: list[float] = []
    for f in evidenced:
        if f.j08_probability is not None:
            scores.append(max(0.0, min(10.0, f.j08_probability)))
            continue
        grade_pts = GRADE_POINTS.get(f.evidence_grade or "", 0.5)
        # Map grade points (0.5–3) → ~2–9 probability band
        base = min(9.0, 1.5 + grade_pts * 2.2)
        mult = STATUS_MULT.get(f.event_status or "UNKNOWN", 0.4)
        scores.append(base * mult)
    if not scores:
        return None
    # Credible max with mild multi-source lift (capped)
    top = max(scores)
    lift = min(1.5, 0.4 * (len(scores) - 1))
    return _clamp_score(top + lift)


def _impact_from_features(feats: list[EventFeature], *, key: RiskKey) -> float | None:
    evidenced = [f for f in feats if f.has_evidence]
    if not evidenced:
        return None
    scores: list[float] = []
    for f in evidenced:
        if f.j08_impact is not None:
            scores.append(max(0.0, min(10.0, f.j08_impact)))
            continue
        if f.j08_risk_score is not None:
            scores.append(max(0.0, min(10.0, f.j08_risk_score)))
            continue
        imp = 4.0
        if f.importance_score is not None:
            imp = max(imp, min(10.0, float(f.importance_score)))
        # Direction: for risk buckets, NEGATIVE raises impact; for domestic_hedge
        # POSITIVE policy support raises "力度" (strength), not hazard.
        direction = f.impact_direction or ""
        if key == "domestic_hedge":
            if direction in {"POSITIVE", "STRONG_POSITIVE"}:
                imp = min(10.0, imp + 1.0)
            elif direction in {"NEGATIVE", "STRONG_NEGATIVE"}:
                imp = max(0.0, imp - 1.0)
        else:
            if direction in {"NEGATIVE", "STRONG_NEGATIVE"}:
                imp = min(10.0, imp + 1.0)
            elif direction in {"POSITIVE", "STRONG_POSITIVE"}:
                imp = max(0.0, imp - 0.5)
        # Keyword severity bumps (documented; still evidence-gated)
        severe = {
            "overseas_cut": ("实体清单", "断供", "全面制裁"),
            "overseas_order_cut": ("砍单", "取消订单", "order cancel"),
            "fed_liquidity": ("加息", "缩表", "qt"),
            "domestic_hedge": POLICY_EXECUTION_KW,
        }.get(key, ())
        blob = " ".join(f.keyword_hits) + " " + f.title
        if any(s.lower() in blob.lower() for s in severe):
            imp = min(10.0, imp + 1.0)
        if key == "domestic_hedge" and any(
            s.lower() in blob.lower() for s in POLICY_PLAN_ONLY_KW
        ):
            # Architecture: policy count ≠ strength; plan-only dampens.
            imp = max(0.0, imp - 1.5)
        scores.append(imp)
    return _clamp_score(max(scores)) if scores else None


def score_event_risk(
    session: Session,
    rows: list[EventRow],
    key: RiskKey,
) -> RiskScoreResult:
    """Python rules for event-backed risks (cut / order / domestic hedge)."""
    label = DAILY_LABELS[key]
    matched = match_events_for_key(rows, key)
    feats = [build_event_feature(session, r, key) for r in matched]
    evidenced = [f for f in feats if f.has_evidence]
    jev_labels = sorted(
        {
            f.j07_risk_type
            for f in feats
            if f.j07_risk_type and f.j07_risk_type in J07_BY_KEY[key]
        }
    )
    # Also accept J07 labels that appear even if bucket keywords differed
    for f in feats:
        if f.j07_risk_type and f.j07_risk_type in J07_BY_KEY[key]:
            if f.j07_risk_type not in jev_labels:
                jev_labels.append(f.j07_risk_type)

    refs: list[str] = []
    for f in evidenced:
        refs.extend(f.evidence_refs)
    refs = refs[:10]
    event_ids = [f.event_id for f in evidenced] or [f.event_id for f in feats[:5]]

    if not evidenced:
        display = (
            f"{MISSING_SOFT}（窗口内无带证据的{label}事件，不做 0–10 伪精确打分）"
            if not matched
            else (
                f"有 {len(matched)} 条相关事件但均无 evidence 链接 → "
                f"{NOT_AVAILABLE_ZH}（不打分）"
            )
        )
        return RiskScoreResult(
            key=key,
            label=label,
            score=None,
            probability_score=None,
            impact_score=None,
            score_status=NOT_AVAILABLE,
            rule_version=RULE_VERSION,
            features={
                "matched_events": len(matched),
                "evidenced_events": 0,
                "reason": "no_evidence_links",
            },
            jev_classifications=jev_labels,
            evidence_refs=[],
            events=[f.event_id for f in feats[:5]],
            display=display,
            note=f"{label}：无证据不评分（{RULE_VERSION}）",
        )

    prob = _probability_from_features(feats)
    impact = _impact_from_features(feats, key=key)
    if prob is None or impact is None:
        return RiskScoreResult(
            key=key,
            label=label,
            score=None,
            probability_score=prob,
            impact_score=impact,
            score_status=NOT_AVAILABLE,
            rule_version=RULE_VERSION,
            features={"matched_events": len(matched), "evidenced_events": len(evidenced)},
            jev_classifications=jev_labels,
            evidence_refs=refs,
            events=event_ids,
            display=NOT_AVAILABLE_ZH,
            note=f"{label}：维度不足，不合成总分",
        )

    total = _combine(prob, impact)
    lines = [
        f"[{f.evidence_grade or '?'}/{f.event_status or '?'}] {f.title} ({f.event_id})"
        for f in evidenced[:5]
    ]
    return RiskScoreResult(
        key=key,
        label=label,
        score=total,
        probability_score=prob,
        impact_score=impact,
        score_status="SCORED",
        rule_version=RULE_VERSION,
        features={
            "matched_events": len(matched),
            "evidenced_events": len(evidenced),
            "weights": {"probability": W_PROBABILITY, "impact": W_IMPACT},
            "formula": "score = 0.45*probability + 0.55*impact (clamped 0–10)",
        },
        jev_classifications=jev_labels,
        evidence_refs=refs,
        events=event_ids,
        display=f"规则分 {total:.1f}/10（P={prob:.1f} I={impact:.1f}）｜" + "；".join(lines),
        note=f"{label}：{RULE_VERSION}；Jev 仅作分类/维度输入，总分由 Python 规则合成",
    )


def score_fed_liquidity(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date,
) -> RiskScoreResult:
    """Fed liquidity risk from macro deltas + optional monetary-event evidence."""
    label = DAILY_LABELS["fed_liquidity"]
    d2 = macro_delta(session, "DGS2", as_of=as_of)
    d10 = macro_delta(session, "DGS10", as_of=as_of)
    dxy = macro_delta(session, "DTWEXBGS", as_of=as_of)

    macro_feats: dict[str, Any] = {
        "DGS2": d2.as_dict() if d2 else None,
        "DGS10": d10.as_dict() if d10 else None,
        "DTWEXBGS": dxy.as_dict() if dxy else None,
        "thresholds": {
            "dgs2_bp": LIQ_2Y_BP,
            "dgs10_bp": LIQ_10Y_BP,
            "dxy_pts": LIQ_DXY_PTS,
            "spread_narrow_bp": LIQ_SPREAD_NARROW_BP,
        },
    }
    available = [m for m in (d2, d10, dxy) if m is not None]

    # Event layer (optional bump; still evidence-gated for classification notes)
    event_result = score_event_risk(session, rows, "fed_liquidity")

    if not available:
        # Fall back to event-only score if evidenced monetary events exist
        if event_result.score_status == "SCORED":
            event_result.features = {
                **event_result.features,
                "macro": macro_feats,
                "macro_status": NOT_AVAILABLE,
            }
            event_result.note += "；宏观序列不足，仅用事件规则分"
            return event_result
        return RiskScoreResult(
            key="fed_liquidity",
            label=label,
            score=None,
            probability_score=None,
            impact_score=None,
            score_status=NOT_AVAILABLE,
            rule_version=RULE_VERSION,
            features={"macro": macro_feats, "reason": "insufficient_macro_points"},
            jev_classifications=event_result.jev_classifications,
            evidence_refs=event_result.evidence_refs,
            events=event_result.events,
            display=(
                f"{NOT_AVAILABLE_ZH}（DGS2/DGS10/美元指数窗口内不足 2 个观测点，"
                "且无带证据的货币事件）"
            ),
            note=f"{label}：无可靠宏观差分 → 不评分",
        )

    # Impact from tightening signals (higher = more liquidity stress)
    impact_pts = 0.0
    components: list[str] = []
    if d2 is not None:
        if d2.delta >= LIQ_2Y_BP:
            impact_pts += 2.5
            components.append(f"2Y↑{d2.delta:+.3f}")
        elif d2.delta <= -LIQ_2Y_BP:
            impact_pts -= 1.5
            components.append(f"2Y↓{d2.delta:+.3f}")
        else:
            components.append(f"2YΔ{d2.delta:+.3f}")
    if d10 is not None:
        if d10.delta >= LIQ_10Y_BP:
            impact_pts += 2.0
            components.append(f"10Y↑{d10.delta:+.3f}")
        elif d10.delta <= -LIQ_10Y_BP:
            impact_pts -= 1.0
            components.append(f"10Y↓{d10.delta:+.3f}")
        else:
            components.append(f"10YΔ{d10.delta:+.3f}")
    if dxy is not None:
        if dxy.delta >= LIQ_DXY_PTS:
            impact_pts += 2.0
            components.append(f"DXY↑{dxy.delta:+.3f}")
        elif dxy.delta <= -LIQ_DXY_PTS:
            impact_pts -= 1.0
            components.append(f"DXY↓{dxy.delta:+.3f}")
        else:
            components.append(f"DXYΔ{dxy.delta:+.3f}")
    if d2 is not None and d10 is not None:
        # Approximate spread change from series deltas (same window)
        spread_delta = d10.delta - d2.delta
        if spread_delta <= -LIQ_SPREAD_NARROW_BP:
            impact_pts += 1.0
            components.append(f"2s10s收窄{spread_delta:+.3f}")
        macro_feats["spread_delta_approx"] = spread_delta

    # Baseline mid when we have data but quiet moves: still a real rule output
    impact = _clamp_score(5.0 + impact_pts) or 5.0

    # Probability: more independent series agreeing on tightening → higher
    tighten_votes = 0
    ease_votes = 0
    if d2 is not None:
        tighten_votes += int(d2.delta >= LIQ_2Y_BP)
        ease_votes += int(d2.delta <= -LIQ_2Y_BP)
    if d10 is not None:
        tighten_votes += int(d10.delta >= LIQ_10Y_BP)
        ease_votes += int(d10.delta <= -LIQ_10Y_BP)
    if dxy is not None:
        tighten_votes += int(dxy.delta >= LIQ_DXY_PTS)
        ease_votes += int(dxy.delta <= -LIQ_DXY_PTS)
    n = len(available)
    if tighten_votes == 0 and ease_votes == 0:
        prob = 4.0  # quiet regime — low-moderate probability of stress materializing
    else:
        # Agreement ratio among available series
        prob = _clamp_score(3.0 + 2.0 * tighten_votes + 0.5 * n - 1.5 * ease_votes) or 3.0

    # Optional evidenced event bump (max +1.5), never replaces macro math
    if event_result.score_status == "SCORED" and event_result.score is not None:
        bump = min(1.5, 0.15 * float(event_result.score))
        impact = _clamp_score(impact + bump) or impact
        components.append(f"事件加成+{bump:.1f}")

    total = _combine(prob, impact)
    refs = list(event_result.evidence_refs)
    # Macro provenance acts as numeric evidence trail (not invented)
    for m in available:
        refs.append(
            f"macro:{m.series_id} {m.first_date}→{m.last_date} "
            f"{m.first_value}→{m.last_value} ({m.delta:+.4g}) | {m.provider}"
        )

    return RiskScoreResult(
        key="fed_liquidity",
        label=label,
        score=total,
        probability_score=_clamp_score(prob),
        impact_score=_clamp_score(impact),
        score_status="SCORED",
        rule_version=RULE_VERSION,
        features={
            "macro": macro_feats,
            "components": components,
            "event_score": event_result.score,
            "weights": {"probability": W_PROBABILITY, "impact": W_IMPACT},
            "formula": (
                "impact = clamp(5 + Σmacro_stress_pts [+ optional event bump]); "
                "probability from series agreement; "
                f"score = {W_PROBABILITY}*P + {W_IMPACT}*I"
            ),
        },
        jev_classifications=event_result.jev_classifications,
        evidence_refs=refs[:12],
        events=event_result.events,
        display=(
            f"规则分 {total:.1f}/10（P={prob:.1f} I={impact:.1f}）｜"
            + "；".join(components)
        ),
        note=f"{label}：宏观差分由 Python 计算；事件仅作有证据加成",
    )


def score_risk(
    session: Session,
    rows: list[EventRow],
    key: RiskKey,
    *,
    as_of: date | None = None,
) -> RiskScoreResult:
    if key == "fed_liquidity":
        if as_of is None:
            raise ValueError("fed_liquidity scoring requires as_of date")
        return score_fed_liquidity(session, rows, as_of=as_of)
    return score_event_risk(session, rows, key)


def explain_risk_score(
    session: Session,
    result: RiskScoreResult,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
) -> RiskScoreResult:
    """GPT explains a scored risk when evidence_refs exist. Soft-fail without key."""
    if result.score is None or result.score_status != "SCORED":
        result.gpt_explain = None
        result.gpt_explain_status = NOT_AVAILABLE
        return result
    if not result.evidence_refs:
        result.gpt_explain = None
        result.gpt_explain_status = NOT_AVAILABLE
        result.note += "；无 evidence 不做 GPT 解释"
        return result

    settings = settings or get_settings()
    if not use_llm or not (settings.llm_api_key or "").strip():
        result.gpt_explain = None
        result.gpt_explain_status = "NOT_CONFIGURED"
        return result

    # Reuse prior GPT deep risk_explain snippets bound to the same events when present
    reused = _reuse_gpt_risk_snippets(session, result.events)
    if reused:
        result.gpt_explain = reused
        result.gpt_explain_status = "REUSED_EVENT_ANALYSIS"
        return result

    payload = {
        "risk_key": result.key,
        "label": result.label,
        "score": result.score,
        "probability_score": result.probability_score,
        "impact_score": result.impact_score,
        "rule_version": result.rule_version,
        "features": result.features,
        "jev_classifications": result.jev_classifications,
        "evidence_refs": result.evidence_refs,
        "events": result.events,
        "display": result.display,
    }
    system = (
        "你是投研风险解释助手。只能依据给定的规则分、特征与 evidence_refs 解释，"
        "不得编造未出现的数字、订单金额或政策金额。"
        "区分 FACT / INFERENCE。只返回 JSON。"
    )
    user = (
        "根据下列风险评分 JSON，返回："
        '{"explanation":str,"drivers":[str],"uncertainties":[str],'
        '"evidence_ids_used":[str]}。'
        "explanation 用中文简述为何得到该分数；不得改写 score。\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    try:
        from indusradar.llm.deepseek import DeepSeekClient

        client = DeepSeekClient(settings)
        out = client.generate_json(system_prompt=system, user_prompt=user)
        parsed = dict(out.parsed)
        expl = parsed.get("explanation")
        if not isinstance(expl, str) or not expl.strip():
            result.gpt_explain = None
            result.gpt_explain_status = NOT_AVAILABLE
            return result
        # Strip any hallucinated absolute numbers not present in payload (light guard)
        expl = _strip_unknown_amounts(expl, payload)
        drivers = parsed.get("drivers") if isinstance(parsed.get("drivers"), list) else []
        result.gpt_explain = expl.strip()
        if drivers:
            result.gpt_explain += "｜驱动：" + "；".join(str(d) for d in drivers[:4])
        result.gpt_explain_status = "OK"
        # Persist lightweight record keyed by first event when available
        if result.events:
            session.add(
                GptAnalysisRow(
                    event_id=result.events[0],
                    analysis_type="risk_explain",
                    prompt_version=GPT_EXPLAIN_PROMPT,
                    model_name=getattr(out, "model_version", None),
                    analysis_json=json.dumps(
                        {
                            "risk_key": result.key,
                            "score": result.score,
                            "explanation": result.gpt_explain,
                            "parsed": parsed,
                        },
                        ensure_ascii=False,
                    ),
                    evidence_refs=json.dumps(result.evidence_refs, ensure_ascii=False),
                    created_at=datetime.now(timezone.utc),
                    status="ok",
                )
            )
    except Exception as exc:  # noqa: BLE001 — soft-fail for report path
        result.gpt_explain = None
        result.gpt_explain_status = "ERROR"
        result.note += f"；GPT 解释失败: {type(exc).__name__}"
    return result


def _reuse_gpt_risk_snippets(session: Session, event_ids: list[str]) -> str | None:
    if not event_ids:
        return None
    parts: list[str] = []
    for eid in event_ids[:5]:
        rows = list(
            session.scalars(
                select(GptAnalysisRow)
                .where(
                    GptAnalysisRow.event_id == eid,
                    GptAnalysisRow.status == "ok",
                    GptAnalysisRow.analysis_type.in_(
                        ["deep_research", "risk_explain"]
                    ),
                )
                .order_by(GptAnalysisRow.id.desc())
                .limit(2)
            ).all()
        )
        for row in rows:
            try:
                data = json.loads(row.analysis_json or "{}")
            except json.JSONDecodeError:
                continue
            if row.analysis_type == "risk_explain":
                expl = data.get("explanation")
                if isinstance(expl, str) and expl.strip():
                    parts.append(f"[{eid}] {expl.strip()[:240]}")
                    continue
            risks = data.get("risk_explain") or []
            if isinstance(risks, list):
                for item in risks[:2]:
                    if not isinstance(item, dict):
                        continue
                    mech = item.get("mechanism") or item.get("severity")
                    rtype = item.get("risk_type") or "risk"
                    evid = item.get("evidence_ids") or []
                    if mech and evid:
                        parts.append(f"[{eid}/{rtype}] {str(mech)[:200]}")
    if not parts:
        return None
    return "；".join(parts[:3])


_AMOUNT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:亿|万|USD|美元|元|%)")


def _strip_unknown_amounts(text: str, payload: dict[str, Any]) -> str:
    """Drop amount-like tokens that do not appear in the scoring payload JSON."""
    blob = json.dumps(payload, ensure_ascii=False)
    out = text
    for m in _AMOUNT_RE.findall(text):
        token = m.strip()
        if token and token not in blob:
            out = out.replace(token, "[未在证据中的数量已省略]")
    return out


def _path_hit_class(rows: list[EventRow], path: str, key: RiskKey) -> str:
    """DIRECT if evidenced event hits risk+path keywords; else INDIRECT/INFERENCE/UNKNOWN."""
    path_kw = {
        "AI计算硬件": ("gpu", "算力", "nvidia", "训练", "推理服务器"),
        "光模块与光芯片": ("光模块", "800g", "1.6t", "光芯片", "cpo", "硅光"),
        "HBM与先进封装": ("hbm", "cowos", "先进封装", "封测"),
        "半导体设备与材料": ("设备", "光刻", "刻蚀", "材料", "新凯来"),
        "国产替代和本土算力": ("国产替代", "本土", "政企", "信创", "大基金"),
    }.get(path, ())
    kw_map = {
        "overseas_cut": CUT_KEYWORDS,
        "fed_liquidity": FED_KEYWORDS,
        "overseas_order_cut": ORDER_KEYWORDS,
        "domestic_hedge": POLICY_KEYWORDS,
    }
    risk_kw = kw_map.get(key, ())
    evidenced = False
    path_hit = False
    for r in rows:
        blob = f"{r.title or ''} {r.summary or ''}".lower()
        has_risk = any(k.lower() in blob for k in risk_kw) or (
            (r.event_type or "").upper() in (
                CUT_TYPES | ORDER_TYPES | POLICY_TYPES | frozenset({"EXPORT_RESTRICTION"})
            )
        )
        if not has_risk:
            continue
        refs_ok = True  # classify_event_features already filters; use grade as proxy
        grade = (r.evidence_grade or "").upper()
        if grade in {"E1", "E2", "E3", "A", "B", "C"}:
            evidenced = True
        if any(p.lower() in blob for p in path_kw):
            path_hit = True
            if grade in {"E1", "E2", "A", "B"}:
                return "DIRECT_EVIDENCE"
    if evidenced and path_hit:
        return "INDIRECT_EVIDENCE"
    if evidenced:
        return "RESEARCH_INFERENCE"
    return "UNKNOWN"


def enrich_risk_slot(
    session: Session,
    rows: list[EventRow],
    key: RiskKey,
    slot: dict[str, Any],
    *,
    as_of: date,
    entities: list[Any] | None = None,
) -> dict[str, Any]:
    """Attach prior delta, transmission paths, portfolio exposure (no score rewrite)."""
    from indusradar.portfolio import entity_match_terms, event_mentions_entity
    from indusradar.research_coverage import load_research_coverage

    prior = score_risk(session, rows, key, as_of=as_of - timedelta(days=1))
    slot["prior_score_status"] = prior.score_status
    if (
        slot.get("score") is not None
        and prior.score is not None
        and slot.get("score_status") == "SCORED"
        and prior.score_status == "SCORED"
    ):
        slot["score_change"] = float(slot["score"]) - float(prior.score)
        slot["change_status"] = (
            "CHANGED" if abs(slot["score_change"]) > 1e-9 else "UNCHANGED"
        )
    else:
        slot["score_change"] = None
        slot["change_status"] = "UNDETERMINED"

    cov = load_research_coverage()
    paths = cov.risk_transmission_paths.get(key) or []
    mechanisms = []
    for p in paths:
        evidence_class = _path_hit_class(rows, p.path, key)
        if evidence_class == "UNKNOWN" and p.default_class:
            # Keep UNKNOWN when no window evidence; otherwise use default only as inference tag
            evidence_class = (
                "RESEARCH_INFERENCE"
                if p.default_class == "RESEARCH_INFERENCE"
                else "UNKNOWN"
            )
            if not any(
                any(k.lower() in f"{r.title or ''} {r.summary or ''}".lower() for k in (
                    CUT_KEYWORDS if key == "overseas_cut" else
                    FED_KEYWORDS if key == "fed_liquidity" else
                    ORDER_KEYWORDS if key == "overseas_order_cut" else
                    POLICY_KEYWORDS
                ))
                for r in rows
            ):
                evidence_class = "UNKNOWN"
        mechanisms.append(
            {
                "path": p.path,
                "evidence_class": evidence_class,
                "note": (
                    "规则映射+窗口事件命中；非概率"
                    if evidence_class != "UNKNOWN"
                    else "窗口内无路径相关证据"
                ),
            }
        )
    slot["transmission_mechanism"] = mechanisms

    exposures: list[dict[str, Any]] = []
    kw_map = {
        "overseas_cut": CUT_KEYWORDS,
        "fed_liquidity": FED_KEYWORDS,
        "overseas_order_cut": ORDER_KEYWORDS,
        "domestic_hedge": POLICY_KEYWORDS,
    }
    risk_kw = kw_map.get(key, ())
    for ent in entities or []:
        terms = entity_match_terms(ent)
        hits = [r for r in rows if event_mentions_entity(r, terms)]
        linked = []
        for r in hits:
            blob = f"{r.title or ''} {r.summary or ''}".lower()
            if any(k.lower() in blob for k in risk_kw) or (
                (r.event_type or "").upper()
                in (CUT_TYPES | ORDER_TYPES | frozenset({"EXPORT_RESTRICTION", "REGULATION"}))
            ):
                if evidence_refs_for(session, r.event_id, limit=1):
                    linked.append(r)
        if not linked:
            continue
        top = linked[0]
        direction = (top.impact_direction or top.direction or "uncertain").upper()
        exposures.append(
            {
                "entity": getattr(ent, "name", str(ent)),
                "business_link": (top.event_type or "related_event"),
                "direction": direction,
                "evidence_ids": [r.event_id for r in linked[:4]],
                "unverified_conditions": [],
            }
        )
    slot["portfolio_exposure"] = exposures
    if not exposures:
        slot["pending_verification"] = (
            "仅行业层面风险描述；无公司级证据，不强行关联一级组合标的"
        )
    elif slot.get("score_status") != "SCORED":
        slot["pending_verification"] = "有线索但风险分未成立，覆盖不足"
    else:
        slot["pending_verification"] = None

    # Display: event → change → transmission → exposure → pending
    slot["research_flow"] = {
        "风险事件": list(slot.get("events") or [])[:5],
        "风险变化": {
            "score": slot.get("score"),
            "score_change": slot.get("score_change"),
            "change_status": slot.get("change_status"),
        },
        "传导机制": slot["transmission_mechanism"],
        "组合影响": slot["portfolio_exposure"],
        "待验证事项": slot["pending_verification"],
    }
    return slot


def build_daily_risk_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date,
    settings: Settings | None = None,
    use_llm: bool = True,
    entities: list[Any] | None = None,
) -> dict[str, Any]:
    """Daily §5 — four architecture risk scores with rules + optional GPT explain."""
    settings = settings or get_settings()
    if entities is None:
        try:
            from indusradar.config_loader import load_watchlist

            entities = [e for e in load_watchlist(settings.watchlist_path).entities if e.enabled]
        except Exception:  # noqa: BLE001
            entities = []
    out: dict[str, Any] = {}
    for key in RISK_KEYS:
        result = score_risk(session, rows, key, as_of=as_of)
        result = explain_risk_score(
            session, result, settings=settings, use_llm=use_llm
        )
        slot = result.as_slot()
        out[DAILY_LABELS[key]] = enrich_risk_slot(
            session, rows, key, slot, as_of=as_of, entities=entities
        )
    out["说明"] = (
        f"四类风险按 {RULE_VERSION}：Python 特征 + Jev 分类/维度（若有）→ "
        "固定权重合成 0–10；无证据或宏观点不足 → NOT_AVAILABLE。"
        "分数不是真实概率。GPT 仅解释已评分且有 evidence 的项，不改写分数。"
        f"权重 P={W_PROBABILITY} I={W_IMPACT}。"
    )
    out["标题说明"] = "宏观环境、地缘风险与组合影响"
    out["_policy"] = {
        "rule_version": RULE_VERSION,
        "soft_llm_locked_fields": [
            "score",
            "probability_score",
            "impact_score",
            "score_status",
            "score_change",
            "evidence_refs",
            "features",
            "jev_classifications",
            "transmission_mechanism",
            "portfolio_exposure",
        ],
    }
    return out


def build_weekly_risk_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date,
    settings: Settings | None = None,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Weekly §8.10 — reuse Gap E engine for overlapping risks; honest NA elsewhere."""
    settings = settings or get_settings()
    fed = score_risk(session, rows, "fed_liquidity", as_of=as_of)
    fed = explain_risk_score(session, fed, settings=settings, use_llm=use_llm)
    order = score_risk(session, rows, "overseas_order_cut", as_of=as_of)
    order = explain_risk_score(session, order, settings=settings, use_llm=use_llm)
    cut = score_risk(session, rows, "overseas_cut", as_of=as_of)
    hedge = score_risk(session, rows, "domestic_hedge", as_of=as_of)

    return {
        "流动性风险": fed.as_slot(),
        "海外订单风险": order.as_slot(),
        "海外切割风险（周度复用）": cut.as_slot(),
        "国内对冲政策力度": hedge.as_slot(),
        "国产替代进度不及预期风险": {
            "score": None,
            "score_status": NOT_AVAILABLE,
            "display": NOT_AVAILABLE_ZH,
            "note": "Gap E 未启用独立国产替代不及预期公式；无可靠分母不评分",
        },
        "一级募资冷却风险": {
            "score": None,
            "score_status": NOT_AVAILABLE,
            "display": NOT_AVAILABLE_ZH,
            "note": "无一级募资结构化数据源",
        },
        "说明": (
            f"周度风险复用 {RULE_VERSION}；流动性优先宏观差分；"
            "国产替代/一级募资仍 NOT_AVAILABLE。"
        ),
    }


def domestic_hedge_slot_for_macro(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date,
) -> dict[str, Any]:
    """Weekly macro § 对冲力度打分 — same domestic_hedge rules."""
    return score_risk(session, rows, "domestic_hedge", as_of=as_of).as_slot()
