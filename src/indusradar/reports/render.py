"""Render Daily/Weekly reports to Markdown and DOCX (daily follows Word outline order)."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

from docx import Document

from indusradar.schemas import DailyReport, WeeklyReport

# §4–§7 reader view: hide internal research fields from MD/DOCX body.
_PORTFOLIO_KEYS = frozenset(
    {"4_一级组合标的投资跟踪", "4_一级组合标的当日跟踪"}
)
_RISK_KEYS = frozenset(
    {"5_宏观环境地缘风险与组合影响", "5_地缘风险当日观察"}
)
_CATALYST_KEYS = frozenset(
    {"6_未来催化事件与关键观察", "6_明日重点催化与观察清单"}
)
_QUALITY_KEYS = frozenset(
    {"7_研究数据质量与证据完整性", "7_数据质量与来源"}
)

_RISK_LABELS = (
    "海外切割风险",
    "美联储流动性风险",
    "海外砍单风险",
    "国内对冲政策力度",
)

_PORTFOLIO_STATUS_ZH = {
    "HOLD": "持续观察",
    "ADD_WATCH": "加仓观察",
    "REDUCE_WATCH": "降仓观察",
    "WATCH": "重点观察",
    "DEFER": "暂缓判断",
}

_MARKET_POLLUTION_RE = re.compile(
    r"(?i)\b(SOX|SMH|DXY|DTWEX|DGS2|DGS10|VIX)\b|"
    r"纳指|纳斯达克|美债|美元指数|费城半导体|标普|标普500|"
    r"国债收益率|美联储加息(?!.*(?:出口|管制|砍单))"
)

_CATALYST_FILLER_RE = re.compile(
    r"观察股价是否延续|继续关注新闻|补齐数据来源|核对已披露日程|"
    r"观察美股算力|补齐产业硬核|无公开日程则本项|"
    r"继续关注市场|跟踪相关新闻"
)

_EMPTY_CATALYST_NOTE = "本期暂无已确认的重大未来催化，继续监测以下关键指标。"

_EVENT_ID_RE = re.compile(r"\s*\(EVT-[A-Za-z0-9_.:-]+\)")
_INTERNAL_SCORE_RE = re.compile(r"（P=[\d.]+ I=[\d.]+）")
_OPS_KEY_RE = re.compile(
    r"/(?:capacity|order|customer|valuation|technology|risk)_change:\s*"
)
_URL_RE = re.compile(r"https?://\S+", re.I)
_URL_EQ_RE = re.compile(r"\burl\s*=\s*\S+", re.I)
_EXCERPT_EQ_RE = re.compile(r"\b(?:source_)?excerpt\s*=\s*[^|；;]*", re.I)
_EVIDENCE_PIPE_RE = re.compile(r"\s*\|\s*evidence:\s*[^；;]*", re.I)
_GRADE_TAG_RE = re.compile(r"\[[A-Za-z0-9_]+/[A-Za-z0-9_]+(?:\s+I=[\d.]+)?\]\s*")
_DOC_HASH_RE = re.compile(r"\bdochash_[A-Za-z0-9_]+\b", re.I)
_INDUSTRY_KEYS = frozenset({"3_产业当日真实数据"})
_NA_MARKERS = frozenset(
    {
        "暂无可靠公开数据",
        "NOT_AVAILABLE",
        "数据不足（NOT_AVAILABLE）",
        "数据不足",
        "NOT_FOUND",
        "暂无可靠证据判断",
        "本期未发现新增可靠公开信息",
    }
)


def _scrub_reader_text(text: str) -> str:
    """Drop audit tokens (event ids / URLs / excerpts) from human-facing lines."""
    text = _EVENT_ID_RE.sub("", text)
    text = _INTERNAL_SCORE_RE.sub("", text)
    text = _OPS_KEY_RE.sub("：", text)
    text = _URL_RE.sub("", text)
    text = _URL_EQ_RE.sub("", text)
    text = _EXCERPT_EQ_RE.sub("", text)
    text = _EVIDENCE_PIPE_RE.sub("", text)
    text = _GRADE_TAG_RE.sub("", text)
    text = _DOC_HASH_RE.sub("", text)
    text = re.sub(r"\s*[|｜]\s*$", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ；;|")
    return text.strip()


def render_daily_markdown(report: DailyReport) -> str:
    lines = [
        f"# {report.title}",
        "",
        "算力/半导体/光模块【每日投研日报｜数据槽位版】",
        "",
        f"- 状态: {report.status}",
        f"- 交易日: {report.trade_date.isoformat()}",
        f"- 生成时间: {report.generated_at.isoformat()}",
        "",
        "## 摘要",
        report.summary or "暂无可靠公开数据",
        "",
    ]
    for key, val in report.sections.items():
        title = _daily_heading(key)
        lines.append(f"## {title}")
        lines.extend(_fmt_lines(_daily_reader_view(key, val)))
        lines.append("")
    # Full missing_fields / evidence_index stay on DailyReport / DB — not in reader body.
    return "\n".join(lines)


def render_weekly_markdown(report: WeeklyReport) -> str:
    lines = [
        f"# {report.title}",
        "",
        "算力/半导体/光模块【周度投研周报｜数据槽位版】",
        "",
        f"- 状态: `{report.status}`",
        f"- 周次: {report.week_id}",
        f"- 生成时间: {report.generated_at.isoformat()}",
        f"- 模型: {report.model_name or 'deterministic'}",
        "",
        "## 摘要",
        report.summary or "暂无可靠公开数据",
        "",
    ]
    for key, val in report.sections.items():
        if key == "summary":
            continue
        lines.append(f"## {_weekly_heading(key)}")
        lines.extend(_fmt_lines(val))
        lines.append("")
    if report.missing_fields:
        lines.append("## 缺失项")
        for m in report.missing_fields:
            lines.append(f"- {m}")
        lines.append("")
    if report.evidence_index:
        lines.append("## 来源索引")
        for e in report.evidence_index:
            lines.append(
                f"- [{e.evidence_id}] level={e.level.value} source={e.source_id} {e.url or ''}"
            )
    return "\n".join(lines)


def write_markdown(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_daily_docx(report: DailyReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(report.title, level=0)
    doc.add_paragraph("算力/半导体/光模块【每日投研日报｜数据槽位版】")
    doc.add_paragraph(
        f"状态={report.status} | 交易日={report.trade_date.isoformat()}"
    )
    doc.add_heading("摘要", level=1)
    doc.add_paragraph(report.summary or "暂无可靠公开数据")

    for key, val in report.sections.items():
        doc.add_heading(_daily_heading(key), level=1)
        _add_structured(doc, _daily_reader_view(key, val), level=2)

    doc.save(path)
    return path


def write_daily_artifacts(report: DailyReport, out_dir: Path) -> tuple[Path, Path]:
    md = render_daily_markdown(report)
    md_path = write_markdown(out_dir / f"{report.report_id}.md", md)
    docx_path = write_daily_docx(report, out_dir / f"{report.report_id}.docx")
    if report.market_core_viz:
        viz_path = out_dir / f"{report.report_id}.market_core.json"
        viz_path.write_text(
            json.dumps(report.market_core_viz, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return md_path, docx_path


def write_weekly_docx(report: WeeklyReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(report.title, level=0)
    doc.add_paragraph("算力/半导体/光模块【周度投研周报｜数据槽位版】")
    doc.add_paragraph(
        f"状态={report.status} | 周次={report.week_id} | 生成={report.generated_at.isoformat()}"
    )
    doc.add_heading("摘要", level=1)
    doc.add_paragraph(report.summary or "暂无可靠公开数据")
    for key, val in report.sections.items():
        if key == "summary":
            continue
        doc.add_heading(_weekly_heading(key), level=1)
        _add_structured(doc, val, level=2)
    doc.add_heading("缺失项", level=1)
    if report.missing_fields:
        for m in report.missing_fields:
            doc.add_paragraph(m, style="List Bullet")
    else:
        doc.add_paragraph("无")
    doc.add_heading("来源索引", level=1)
    for e in report.evidence_index[:80]:
        doc.add_paragraph(
            f"[{e.evidence_id}] level={e.level.value} source={e.source_id} {e.url or ''}",
            style="List Bullet",
        )
    doc.save(path)
    return path


def write_weekly_artifacts(report: WeeklyReport, out_dir: Path) -> tuple[Path, Path]:
    md = render_weekly_markdown(report)
    md_path = write_markdown(out_dir / f"{report.report_id}.md", md)
    docx_path = write_weekly_docx(report, out_dir / f"{report.report_id}.docx")
    return md_path, docx_path


def _daily_heading(key: str) -> str:
    mapping = {
        "1_当日核心结论": "1. 当日核心结论（1句话量化）",
        "2_市场核心数据": "2. 市场核心数据（必填）",
        "3_产业当日真实数据": "3. 产业当日真实数据（硬核落地）",
        "4_一级组合标的投资跟踪": "4. 一级组合标的【当日跟踪】",
        "4_一级组合标的当日跟踪": "4. 一级组合标的【当日跟踪】",
        "5_宏观环境地缘风险与组合影响": "5. 地缘风险当日打分（0–10分）",
        "5_地缘风险当日观察": "5. 地缘风险当日打分（0–10分）",
        "6_未来催化事件与关键观察": "6. 明日重点催化与观察清单",
        "6_明日重点催化与观察清单": "6. 明日重点催化与观察清单",
        "7_研究数据质量与证据完整性": "7. 数据质量与来源（附录）",
        "7_数据质量与来源": "7. 数据质量与来源（附录）",
        "固定备注池": "固定备注池（用户提供，未独立验证）",
    }
    return mapping.get(key, key)


def _weekly_heading(key: str) -> str:
    mapping = {
        "1_本周一句话定量总结": "1. 本周一句话定量总结",
        "2_全局宏观数据": "2. 全局宏观数据（周度定调）",
        "3_细分赛道周度量化数据": "3. 细分赛道周度量化数据",
        "4_二级标的周度跟踪": "4. 二级标的周度跟踪",
        "5_一级组合周度优先级": "5. 一级组合【周度优先级重排】",
        "6_三大情景压力测试": "6. 三大情景压力测试（假设推演）",
        "7_本周风险量化汇总": "7. 本周风险量化汇总",
        "8_下周实操动作": "8. 下周实操动作",
        "9_周度产业认知迭代": "9. 周度产业认知迭代",
        "研究假设复核": "研究假设复核（Thesis Registry）",
        "本周重要事件历史": "本周重要事件历史",
        "固定备注池": "固定备注池（研究假设，未独立验证）",
    }
    return mapping.get(key, key)


def _daily_reader_view(section_key: str, val: Any) -> Any:
    """Project §3–§7 to a researcher-readable shape; audit fields stay in report.sections."""
    if section_key in _INDUSTRY_KEYS and isinstance(val, dict):
        return _view_industry(val)
    if section_key in _PORTFOLIO_KEYS and isinstance(val, dict):
        return _view_portfolio(val)
    if section_key in _RISK_KEYS and isinstance(val, dict):
        return _view_risk(val)
    if section_key in _CATALYST_KEYS and isinstance(val, dict):
        return _view_catalysts(val)
    if section_key in _QUALITY_KEYS and isinstance(val, dict):
        return _view_quality(val)
    return val


def _signal_line(item: Any) -> str | None:
    if item is None:
        return None
    if isinstance(item, dict):
        text = str(item.get("display") or item.get("title") or "").strip()
    else:
        text = str(item).strip()
    if not text:
        return None
    return _scrub_reader_text(text) or None


def _is_market_pollution(text: str, entity_names: list[str]) -> bool:
    if not _MARKET_POLLUTION_RE.search(text):
        return False
    # Keep if clearly tied to a primary entity name.
    return not any(name and name in text for name in entity_names)


def _is_filler_catalyst(text: str) -> bool:
    return bool(_CATALYST_FILLER_RE.search(text or ""))



def _is_unavailable_text(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if t in _NA_MARKERS:
        return True
    if "NOT_AVAILABLE" in t or "数据不足" in t:
        return True
    return False


def _zone_item_line(it: dict[str, Any]) -> str:
    """Human CapEx/orders line — never emit url/excerpt/document ids."""
    bits = [
        str(it.get("ticker") or ""),
        str(it.get("fiscal_period") or it.get("period") or ""),
        str(it.get("account_type") or it.get("kind") or it.get("stage") or ""),
        f"{it.get('value_usd_bn')}bn" if it.get("value_usd_bn") is not None else "",
    ]
    if it.get("verification_status"):
        bits.append(str(it.get("verification_status")))
    if it.get("change_status") and it.get("change_status") not in {
        "UNDETERMINED",
        "INVALID_COMPARISON",
    }:
        if it.get("yoy_pct") is not None:
            bits.append(f"同比 {it['yoy_pct']:+.1f}%")
    # Optional human source attribution (no URL)
    src = it.get("source_name") or it.get("publisher") or it.get("source_id")
    if src and not str(src).startswith("http"):
        bits.append(f"来源 {src}")
    line = " · ".join(b for b in bits if b)
    return _scrub_reader_text(line)


def _slot_has_verified_content(slot: Any) -> bool:
    if slot is None:
        return False
    if isinstance(slot, str):
        return not _is_unavailable_text(slot)
    if not isinstance(slot, dict):
        return False
    status = str(slot.get("status") or slot.get("data_status") or slot.get("evidence_status") or "").upper()
    if status in {"NOT_AVAILABLE", "NOT_FOUND", "ERROR", "UNAVAILABLE"}:
        # still allow PENDING narrative with display
        if status == "NOT_FOUND" and slot.get("event_hits"):
            return not _is_unavailable_text(str(slot.get("event_hits")))
        return False
    zones = slot.get("zones") if isinstance(slot.get("zones"), dict) else {}
    formal = zones.get("formal") or slot.get("cash_actuals") or slot.get("items") or []
    pending = zones.get("pending") or slot.get("pending_verification") or []
    if isinstance(formal, list) and any(isinstance(x, dict) for x in formal):
        return True
    if isinstance(pending, list) and any(isinstance(x, dict) for x in pending):
        return True
    disp = str(slot.get("display") or "").strip()
    if disp and not _is_unavailable_text(disp):
        # Ignore pure count placeholders like 现金0/指引0
        if re.match(r"^现金\d+/指引\d+", disp):
            return bool(formal or pending)
        return True
    return False


def _slot_reader_lines(slot: Any) -> list[str]:
    """Return factual finding lines for a slot (no source notes)."""
    if not _slot_has_verified_content(slot):
        return []
    if isinstance(slot, str):
        text = _scrub_reader_text(slot)
        return [text] if text and not _is_unavailable_text(text) else []
    if not isinstance(slot, dict):
        return []

    lines: list[str] = []
    zones = slot.get("zones") if isinstance(slot.get("zones"), dict) else {}
    formal = zones.get("formal") or slot.get("cash_actuals") or slot.get("items")
    pending = zones.get("pending") or slot.get("pending_verification")
    anomaly = zones.get("anomaly") or slot.get("anomaly_review")

    if isinstance(formal, list) and formal:
        for it in formal[:8]:
            if not isinstance(it, dict):
                continue
            vs = str(it.get("verification_status") or "").upper()
            if vs and vs not in {"VERIFIED", "OK", "AVAILABLE", ""}:
                continue
            line = _zone_item_line(it)
            if line:
                lines.append(f"已验证：{line}")
    if isinstance(pending, list) and pending:
        for it in pending[:5]:
            if isinstance(it, dict):
                line = _zone_item_line(it)
                if line:
                    lines.append(f"待核验：{line}")
    if isinstance(anomaly, list) and anomaly:
        n_bad = sum(
            1
            for it in anomaly
            if isinstance(it, dict)
            and str(it.get("verification_status") or "").upper()
            in {"INVALID", "CONFLICTED", "UNVERIFIED", "ERROR"}
        )
        if n_bad:
            lines.append(
                f"发现 {n_bad} 条冲突/异常口径记录，不作为确定事实纳入方向判断。"
            )

    if lines:
        return lines

    disp = _scrub_reader_text(str(slot.get("display") or ""))
    event_hits = slot.get("event_hits")
    if disp and not _is_unavailable_text(disp) and not re.match(r"^现金\d+/指引\d+", disp):
        if "事件线索" in disp and "暂无" in disp:
            return []
        return [disp]
    if isinstance(event_hits, str):
        eh = _scrub_reader_text(event_hits)
        if eh and not _is_unavailable_text(eh):
            return [eh]
    return []


# Field skeleton for §3 — always show every slot; findings + source access note.
_INDUSTRY_FIELD_PLAN: list[tuple[str, str, str]] = [
    ("光模块", "800G最新报价变动", "行业媒体公开报价、厂商披露、研究机构公开摘要；完整连续报价可能需要付费"),
    (
        "光模块",
        "1.6T订单传闻/实锤",
        "公司公告、投资者交流记录、业绩会、客户验证及媒体报道",
    ),
    (
        "光模块",
        "海外大厂资本开支传闻",
        "微软、亚马逊、谷歌、Meta 等财报、业绩会和官方指引",
    ),
    (
        "光模块",
        "砍单/延期传闻（有/无）",
        "只能间接验证：供应商公告、客户指引变化、媒体报道，多来源交叉验证",
    ),
    (
        "HBM/存储",
        "HBM3E现货价格波动",
        "TrendForce、DRAMeXchange 等公开摘要；连续、细分报价可能付费",
    ),
    (
        "HBM/存储",
        "封测稼动率",
        "很难直接获取：公司财报、管理层交流、产能与收入变化，只能间接推断",
    ),
    (
        "HBM/存储",
        "国内新产能进度",
        "公司公告、环评、土地、施工、设备招标、项目验收",
    ),
    (
        "半导体设备/材料",
        "出口管制最新动态",
        "可以获取：BIS、Federal Register、中国商务部等官方文件",
    ),
    (
        "半导体设备/材料",
        "国产设备招标落地金额",
        "政府采购网、公共资源交易平台、中标公告、合同公告",
    ),
    (
        "半导体设备/材料",
        "新凯来/同类设备行业消息",
        "官方新闻、展会、专利、招聘、招标及产业媒体；非公开经营信息无法直接获取",
    ),
    (
        "AI SSD/推理算力",
        "寅谱/瞬元最新参数对标动态",
        "取决于公开程度：官网产品页、技术白皮书、展会资料、专利、产品发布",
    ),
    (
        "AI SSD/推理算力",
        "主控（英韧/忆芯/群联）最新迭代",
        "产品官网、规格书、新闻稿、固件和技术资料、行业媒体",
    ),
]


def _informative_unavailable(slot: Any) -> str | None:
    """Surface monitoring / doc-hit notes that are not fake hard numbers."""
    if isinstance(slot, str):
        t = _scrub_reader_text(slot)
        if t and not _is_unavailable_text(t) and t != "数据不足（NOT_AVAILABLE）":
            return t
        return None
    if not isinstance(slot, dict):
        return None
    candidates = [
        slot.get("display"),
        slot.get("note"),
        slot.get("missing_reason"),
        slot.get("event_hits"),
        slot.get("monitoring_summary"),
    ]
    # 1.6T / cut often stash human status in display even when status=NOT_AVAILABLE
    for raw in candidates:
        if not raw or not isinstance(raw, str):
            continue
        t = _scrub_reader_text(raw)
        if not t or _is_unavailable_text(t):
            continue
        if t in {"数据不足（NOT_AVAILABLE）", "暂无可靠公开数据"}:
            continue
        # Skip pure machine status dumps
        if t.startswith("状态：collection=") or "collection=" in t[:40]:
            continue
        return t
    # Explicit monitoring outcome
    evid = str(slot.get("evidence_status") or "").upper()
    coll = str(slot.get("collection_status") or "").upper()
    if evid == "NOT_FOUND" or str(slot.get("status") or "").upper() == "NOT_FOUND":
        return (
            "本期完成预定检索，未发现满足证据要求的新增公开记录"
            "（NOT_FOUND ≠ 确认现实中不存在相关情况）。"
        )
    if coll == "COMPLETE" and str(slot.get("status") or "").upper() in {
        "NOT_AVAILABLE",
        "NOT_FOUND",
    }:
        return "本期采集流程已跑完，但仍无满足口径的结构化硬数据入库。"
    return None


def _field_reader_block(slot: Any, source_note: str) -> OrderedDict[str, Any]:
    findings = _slot_reader_lines(slot)
    if findings:
        period = findings if len(findings) > 1 else findings[0]
    else:
        info = _informative_unavailable(slot)
        period = info or "本期暂无满足证据与口径要求的新增硬数据，暂不作方向性判断。"
    return OrderedDict(
        [
            ("本期", period),
            ("来源口径", source_note),
        ]
    )


def _view_industry(val: dict[str, Any]) -> OrderedDict[str, Any]:
    """§3 reader: full field skeleton; scrubbed findings; no URL/zone dump."""
    out: OrderedDict[str, Any] = OrderedDict()
    for seg, key, note in _INDUSTRY_FIELD_PLAN:
        bucket = val.get(seg) if isinstance(val.get(seg), dict) else {}
        # Prefer hard utilization slot; fall back to rumour narrative if needed
        slot = bucket.get(key)
        if key == "封测稼动率" and not _slot_has_verified_content(slot):
            rumour = bucket.get("封测稼动率传闻")
            if _slot_has_verified_content(rumour) or _informative_unavailable(rumour):
                slot = rumour
        block = _field_reader_block(slot, note)
        if seg not in out:
            out[seg] = OrderedDict()
        out[seg][key] = block
    return out


def _view_portfolio(val: dict[str, Any]) -> OrderedDict[str, Any]:
    pool = val.get("观察池") or []
    entity_names = [str(x) for x in pool] if isinstance(pool, list) else []

    def _clean_signals(raw: Any) -> list[str]:
        items = raw if isinstance(raw, list) else ([raw] if raw else [])
        out: list[str] = []
        for it in items:
            line = _signal_line(it)
            if not line:
                continue
            if _is_market_pollution(line, entity_names):
                continue
            if _is_unavailable_text(line):
                continue
            out.append(line)
        return out or ["本期未发现足够可靠且可验证的重大新增公司级事件。"]

    changes = val.get("估值/订单/客户/产能最新变化")
    if isinstance(changes, list) and changes:
        change_lines = [
            _scrub_reader_text(str(x)) for x in changes if str(x).strip()
        ]
        change_lines = [
            x for x in change_lines
            if x and not _is_unavailable_text(x)
        ] or ["本期无满足证据要求的估值/订单/客户/产能变化。"]
    else:
        change_lines = ["本期无满足证据要求的估值/订单/客户/产能变化。"]

    status_map: OrderedDict[str, list[str]] = OrderedDict()
    cfg = val.get("当日配置判断") or {}
    statuses = cfg.get("statuses") if isinstance(cfg, dict) else None
    if isinstance(statuses, list) and statuses:
        for row in statuses:
            if not isinstance(row, dict):
                continue
            ent = str(row.get("entity") or "")
            st = str(row.get("portfolio_status") or "DEFER")
            zh = _PORTFOLIO_STATUS_ZH.get(st, "暂缓判断")
            status_map.setdefault(zh, []).append(ent)
    else:
        # Fallback: scan 分标的线索 without dumping internals
        for clue in val.get("分标的线索") or []:
            if not isinstance(clue, dict):
                continue
            ent = str(clue.get("entity") or "")
            st = str(clue.get("portfolio_status") or "DEFER")
            zh = _PORTFOLIO_STATUS_ZH.get(st, "暂缓判断")
            status_map.setdefault(zh, []).append(ent)

    merged: list[str] = []
    for zh, names in status_map.items():
        names = [n for n in names if n]
        if not names:
            continue
        merged.append(f"{zh}：{'、'.join(names)}")
    if not merged:
        merged = ["暂缓判断"]
    merged.append("说明：研究向观察结论，不构成买卖建议。")

    return OrderedDict(
        [
            ("观察池", "、".join(entity_names) if entity_names else "暂无"),
            ("今日新增正面信号", _clean_signals(val.get("今日新增正面信号"))),
            ("今日新增负面信号", _clean_signals(val.get("今日新增负面信号"))),
            ("估值/订单/客户/产能最新变化", change_lines),
            ("当日配置判断", merged),
        ]
    )


def _risk_reason(slot: dict[str, Any]) -> str:
    for key in ("display", "gpt_explain", "note"):
        raw = slot.get(key)
        if not raw:
            continue
        text = str(raw).strip()
        if not text:
            continue
        # First sentence / clause
        for sep in ("。", "；", "\n", ". "):
            if sep in text:
                text = text.split(sep, 1)[0].strip()
                break
        return _scrub_reader_text(text[:160]) or "暂无充分说明"
    return "暂无充分说明"


def _view_risk(val: dict[str, Any]) -> OrderedDict[str, Any]:
    out: OrderedDict[str, Any] = OrderedDict()
    for label in _RISK_LABELS:
        slot = val.get(label)
        if not isinstance(slot, dict):
            out[label] = "暂无可靠评分 — 暂无充分说明"
            continue
        scored = (
            slot.get("score") is not None
            and str(slot.get("score_status") or "").upper() == "SCORED"
        )
        reason = _risk_reason(slot)
        # Never display None as 0
        if scored:
            try:
                score_txt = f"{float(slot['score']):.1f}/10"
            except (TypeError, ValueError):
                score_txt = f"{slot['score']}/10"
            impact = ""
            mechs = slot.get("transmission_mechanism") or []
            if isinstance(mechs, list):
                for m in mechs:
                    if not isinstance(m, dict):
                        continue
                    cls = str(m.get("evidence_class") or "")
                    if cls in {"DIRECT_EVIDENCE", "INDIRECT_EVIDENCE"} and m.get("path"):
                        impact = f"；传导：{m['path']}（{('直接' if cls.startswith('DIRECT') else '间接')}证据）"
                        break
            out[label] = f"{score_txt} — {reason}{impact}"
        else:
            # Keep UNAVAILABLE honest — do not coerce missing score to 0
            out[label] = f"暂无可靠评分 — {reason}"
    return out


def _view_catalysts(val: dict[str, Any]) -> OrderedDict[str, Any]:
    catalysts_raw = val.get("catalysts")
    lines: list[str] = []
    if isinstance(catalysts_raw, list):
        for c in catalysts_raw:
            if isinstance(c, dict):
                name = str(c.get("catalyst_name") or "").strip()
                if not name or _is_filler_catalyst(name):
                    continue
                related = c.get("related_entities") or []
                related_txt = "、".join(str(x) for x in related if x) or "产业链"
                metric = str(c.get("verification_metric") or "公开披露验证").strip()
                metric_zh = {
                    "official_calendar_or_filing": "官方日程或披露文件",
                    "stage_progress_disclosure": "阶段进展披露",
                    "official_update_or_multi_source": "官方更新或多源交叉验证",
                }.get(metric, metric.replace("_", " "))
                metric = metric_zh
                date_bit = ""
                if c.get("expected_date"):
                    date_bit = f"｜日期 {c['expected_date']}"
                elif c.get("expected_window"):
                    date_bit = f"｜窗口 {c['expected_window']}"
                lines.append(
                    f"{name}｜相关：{related_txt}｜验证：{metric}{date_bit}"
                )
            else:
                text = str(c).strip()
                if text and not _is_filler_catalyst(text):
                    lines.append(text)
            if len(lines) >= 5:
                break
    elif isinstance(catalysts_raw, str) and catalysts_raw.strip():
        if not _is_filler_catalyst(catalysts_raw):
            lines.append(catalysts_raw.strip())

    monitoring: list[str] = []
    for m in val.get("monitoring_metrics") or []:
        if isinstance(m, dict):
            name = str(m.get("name") or "").strip()
            if name:
                monitoring.append(name)
        elif str(m).strip():
            monitoring.append(str(m).strip())

    out: OrderedDict[str, Any] = OrderedDict()
    if lines:
        out["未来催化"] = lines
    else:
        note = val.get("display_note") or _EMPTY_CATALYST_NOTE
        out["未来催化"] = str(note)
    if monitoring:
        out["关键监测指标"] = monitoring[:5]
    return out


def _view_quality(val: dict[str, Any]) -> OrderedDict[str, Any]:
    cov = val.get("research_coverage") if isinstance(val.get("research_coverage"), dict) else {}
    dist = (
        val.get("evidence_distribution")
        if isinstance(val.get("evidence_distribution"), dict)
        else {}
    )
    uncovered = cov.get("uncovered_areas") or []
    limitations = val.get("conclusion_limitations") or []
    if not isinstance(limitations, list):
        limitations = [str(limitations)]

    coverage_line = (
        f"实体 {cov.get('entities_covered', '—')}/{cov.get('entities_expected', '—')}；"
        f"产业硬槽 {cov.get('industry_slots_valid', '—')}/{cov.get('industry_slots_expected', '—')}；"
        f"有证据事件 {cov.get('evidenced_events', '—')}"
    )

    missing_bits: list[str] = []
    if isinstance(uncovered, list):
        missing_bits.extend(str(x) for x in uncovered[:8] if x)
    for lim in limitations[:4]:
        s = str(lim).strip()
        if s and s not in missing_bits:
            missing_bits.append(s)
    # Cap industry/market-ish missing_fields without dumping all debug
    for m in val.get("missing_fields") or []:
        s = str(m)
        if any(k in s for k in ("industry:", "行情", "market", "history", "光模块", "CapEx")):
            if s not in missing_bits:
                missing_bits.append(s)
        if len(missing_bits) >= 10:
            break

    grade_bits = []
    for g in ("E1", "E2", "E3", "E4", "E5", "CONFLICTED"):
        if g in dist and dist.get(g) is not None:
            grade_bits.append(f"{g}={dist.get(g)}")
    indep = dist.get("independent_evidence_links")
    reprint = dist.get("reprint_evidence_links")
    evidence_line = "；".join(grade_bits) if grade_bits else "暂无窗口证据分布"
    if indep is not None or reprint is not None:
        evidence_line += f"。独立证据链 {indep or 0}，转载 {reprint or 0}"

    health = (
        val.get("source_health_summary")
        if isinstance(val.get("source_health_summary"), dict)
        else {}
    )
    src_line = (
        f"预定源 {health.get('sources_expected', '—')}；"
        f"采集成功 {health.get('sources_succeeded', '—')}；"
        f"失败 {health.get('sources_failed', '—')}；"
        f"成功率 {health.get('success_rate', '—')}；"
        f"入库文档 {health.get('documents_collected', '—')}（去重后 {health.get('documents_after_dedup', '—')}）。"
        "以上为实际 SourceHealth / 文档统计，不等于证据完整度。"
    )

    return OrderedDict(
        [
            ("核心数据覆盖情况", coverage_line),
            ("来源采集实况", src_line),
            ("重要缺失数据", missing_bits or ["本期无明显额外缺失说明"]),
            ("主要证据质量问题", evidence_line),
            ("对当日研究结论的限制", limitations[:6] or ["本期关键槽位可用；仍须区分事实/传闻/推断"]),
        ]
    )


def _add_structured(doc: Document, val: Any, level: int = 2) -> None:
    if isinstance(val, dict):
        for k, v in val.items():
            if str(k).startswith("_"):
                continue
            if isinstance(v, (dict, list)):
                doc.add_heading(str(k), level=min(level, 3))
                _add_structured(doc, v, level=min(level + 1, 3))
            else:
                doc.add_paragraph(f"{k}：{_fmt(v)}")
    elif isinstance(val, list):
        for item in val:
            if isinstance(item, (dict, list)):
                _add_structured(doc, item, level=level)
            else:
                doc.add_paragraph(str(item), style="List Number")
    else:
        doc.add_paragraph(_fmt(val))


def _fmt_lines(val: Any, indent: int = 0) -> list[str]:
    pad = "  " * indent
    if val is None:
        return [f"{pad}暂无可靠公开数据"]
    if isinstance(val, str):
        return [f"{pad}{val}"]
    if isinstance(val, list):
        lines: list[str] = []
        for i, item in enumerate(val, 1):
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{i}.")
                lines.extend(_fmt_lines(item, indent + 1))
            else:
                lines.append(f"{pad}{i}. {item}")
        return lines
    if isinstance(val, dict):
        lines = []
        for k, v in val.items():
            if str(k).startswith("_"):
                continue
            if isinstance(v, dict) and "display" in v and "status" in v:
                lines.append(f"{pad}- **{k}**：{_fmt(v)}")
            elif isinstance(v, (dict, list)):
                lines.append(f"{pad}- **{k}**")
                lines.extend(_fmt_lines(v, indent + 1))
            else:
                lines.append(f"{pad}- **{k}**：{_fmt(v)}")
        return lines
    return [f"{pad}{json.dumps(val, ensure_ascii=False)}"]


def _fmt_research_zones(val: dict[str, Any]) -> str:
    """Render formal/pending/anomaly without audit URLs or empty chapter spam."""
    formal = val.get("items") if isinstance(val.get("items"), list) else None
    pending = val.get("pending_verification") if isinstance(val.get("pending_verification"), list) else None
    anomaly = val.get("anomaly_review") if isinstance(val.get("anomaly_review"), list) else None
    zones = val.get("zones") if isinstance(val.get("zones"), dict) else None
    if zones:
        formal = zones.get("formal", formal)
        pending = zones.get("pending", pending)
        anomaly = zones.get("anomaly", anomaly)

    formal_l = [x for x in (formal or []) if isinstance(x, dict)] if isinstance(formal, list) else []
    pending_l = [x for x in (pending or []) if isinstance(x, dict)] if isinstance(pending, list) else []
    anomaly_l = [x for x in (anomaly or []) if isinstance(x, dict)] if isinstance(anomaly, list) else []

    # Empty zones → compact display (do not print three empty headers)
    if not formal_l and not pending_l and not anomaly_l:
        disp = _scrub_reader_text(str(val.get("display") or val.get("status") or ""))
        return disp or "暂无可靠公开数据"

    lines: list[str] = []
    if formal_l:
        lines.append("【正式数据区】")
        lines.extend(f"  - {_zone_item_line(it)}" for it in formal_l[:12])
    if pending_l:
        lines.append("【待核验区】")
        lines.extend(f"  - {_zone_item_line(it)}" for it in pending_l[:12])
    if anomaly_l:
        lines.append("【异常核验区】")
        lines.extend(f"  - {_zone_item_line(it)}" for it in anomaly_l[:12])
    return "\n".join(lines)


def _fmt(val: Any) -> str:
    if val is None:
        return "暂无可靠公开数据"
    if isinstance(val, str):
        return _scrub_reader_text(val) or val
    # Compact NOT_AVAILABLE / evidence-slot dicts in markdown/docx
    if isinstance(val, dict) and "display" in val and "status" in val:
        # Zone-shaped CapEx/orders slots (weekly or any leftover raw path)
        if (
            isinstance(val.get("zones"), dict)
            or isinstance(val.get("items"), list)
            or isinstance(val.get("pending_verification"), list)
            or isinstance(val.get("anomaly_review"), list)
        ):
            return _fmt_research_zones(val)
        return _scrub_reader_text(str(val.get("display") or val.get("status") or "")) or "暂无可靠公开数据"
    return json.dumps(val, ensure_ascii=False, indent=2)
