"""Missing-data status labels (architecture master §2 / §17). Missing ≠ 0."""

from __future__ import annotations

# Machine-readable + Chinese display for industry hard fields.
NOT_AVAILABLE = "NOT_AVAILABLE"
NOT_AVAILABLE_ZH = "数据不足（NOT_AVAILABLE）"
# Softer copy used when a qualitative slot has no evidence (not a numeric hard field).
MISSING_SOFT = "暂无可靠公开数据"
NO_NEW = "本期未发现新增可靠公开信息"
NO_EVIDENCE_JUDGMENT = "暂无可靠证据判断"
