"""Quality gates for events and report inputs."""

from __future__ import annotations

from indusradar.schemas import Event, EvidenceLevel


def gate_event(event: Event) -> list[str]:
    flags: list[str] = []
    if not event.evidence:
        flags.append("missing_evidence")
    else:
        if any(not e.url and e.level != EvidenceLevel.E for e in event.evidence):
            flags.append("evidence_missing_url")
        if event.evidence_level in {EvidenceLevel.A, EvidenceLevel.B} and all(
            e.level in {EvidenceLevel.D, EvidenceLevel.E} for e in event.evidence
        ):
            flags.append("evidence_level_inflated")
    if event.evidence_level == EvidenceLevel.E:
        flags.append("model_inference_only")
    if not event.title.strip():
        flags.append("empty_title")
    return flags


def allow_as_fact(event: Event) -> bool:
    """Facts require at least one non-E evidence with URL."""
    if event.evidence_level == EvidenceLevel.E:
        return False
    return any(e.level != EvidenceLevel.E and e.url for e in event.evidence)
