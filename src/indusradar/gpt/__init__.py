"""GPT deep-research layer (selective upgrade path; never mutates market raw data)."""

from indusradar.gpt.deep_analysis import (
    PROMPT_VERSION,
    DeepAnalysisOutcome,
    has_evidence_for_analysis,
    run_deep_analysis,
    should_run_deep_analysis,
)

__all__ = [
    "PROMPT_VERSION",
    "DeepAnalysisOutcome",
    "has_evidence_for_analysis",
    "run_deep_analysis",
    "should_run_deep_analysis",
]
