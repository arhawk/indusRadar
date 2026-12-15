"""Reader-facing MD/DOCX must not leak internal research fields (§4–§7)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import tempfile

from docx import Document

from indusradar.reports.render import (
    _daily_reader_view,
    render_daily_markdown,
    write_daily_docx,
)
from indusradar.schemas import DailyReport, Evidence, EvidenceLevel


LEAK_TOKENS = (
    "probability_score",
    "impact_score",
    "matched_event_ids",
    "thesis_status",
    "catalyst_id",
    "gpt_explain_status",
    "rule_version",
    "features",
    "jev_classifications",
    "hypothesis_tag",
    "supporting_evidence_ids",
    "transmission_mechanism",
    "research_flow",
)


def _fat_sections() -> dict:
    return {
        "1_当日核心结论": {"盘面情绪": "中性", "核心驱动": "测试"},
        "2_市场核心数据": {"纳指": "+1%"},
        "3_产业当日真实数据": {
            "光模块": {
                "800G最新报价变动": {
                    "status": "NOT_AVAILABLE",
                    "display": "暂无可靠公开数据",
                },
                "1.6T订单传闻/实锤": {
                    "status": "ok",
                    "display": "进入客户认证阶段",
                    "items": [],
                },
                "海外大厂资本开支传闻": {
                    "status": "ok",
                    "display": "现金1/指引0",
                    "items": [
                        {
                            "ticker": "MSFT",
                            "fiscal_period": "FY25",
                            "account_type": "cash_capex",
                            "value_usd_bn": 10.0,
                            "url": "https://example.com/sec/msft",
                            "source_excerpt": "CapEx increased…",
                            "verification_status": "VERIFIED",
                        }
                    ],
                    "zones": {
                        "formal": [
                            {
                                "ticker": "MSFT",
                                "fiscal_period": "FY25",
                                "account_type": "cash_capex",
                                "value_usd_bn": 10.0,
                                "url": "https://evil.example/x",
                                "source_excerpt": "secret",
                                "verification_status": "VERIFIED",
                            }
                        ],
                        "pending": [],
                        "anomaly": [],
                    },
                },
                "砍单/延期传闻（有/无）": {
                    "status": "NOT_FOUND",
                    "display": "未发现公开砍单事件",
                },
            },
            "HBM/存储": {
                "HBM3E现货价格波动": {"status": "NOT_AVAILABLE", "display": "暂无可靠公开数据"},
                "封测稼动率传闻": (
                    "[E2/REPORTED I=7.0] 先进封装扩产 (EVT-x) | evidence: "
                    "dochash_abc… https://news.example/a excerpt=foo"
                ),
            },
            "半导体设备/材料": {},
            "AI SSD/推理算力": {},
        },
        "4_一级组合标的投资跟踪": {
            "观察池": ["新凯来", "寅谱", "算苗"],
            "今日新增正面信号": [
                "新凯来产能扩张公开报道",
                "SOX 指数大涨带动情绪",
                "纳指收高，美债收益率下行",
            ],
            "今日新增负面信号": ["暂无可靠证据判断"],
            "估值/订单/客户/产能最新变化": ["新凯来/capacity_change: 产能扩张"],
            "当日配置判断": {
                "research_only": True,
                "statuses": [
                    {"entity": "新凯来", "portfolio_status": "ADD_WATCH"},
                    {"entity": "寅谱", "portfolio_status": "DEFER"},
                    {"entity": "算苗", "portfolio_status": "DEFER"},
                ],
            },
            "分标的线索": [
                {
                    "entity": "新凯来",
                    "thesis_status": "STRENGTHENING",
                    "hypothesis_tag": "USER_RESEARCH_HYPOTHESIS",
                    "matched_event_ids": ["EVT-1"],
                    "supporting_evidence_ids": ["EVT-1"],
                    "portfolio_status": "ADD_WATCH",
                }
            ],
            "投资逻辑状态汇总": [{"entity": "新凯来", "thesis_status": "STRENGTHENING"}],
        },
        "5_宏观环境地缘风险与组合影响": {
            "海外切割风险": {
                "score": 7.2,
                "score_status": "SCORED",
                "probability_score": 0.7,
                "impact_score": 0.8,
                "features": {"matched_events": 2},
                "jev_classifications": ["EXPORT_CONTROL_RISK"],
                "rule_version": "risk_v3",
                "gpt_explain_status": "ok",
                "gpt_explain": "出口管制证据增强，行业传导仍待公司级验证。",
                "display": "规则评分 7.2：出口管制相关事件有证据支撑。",
                "evidence_refs": ["doc:abc"],
                "transmission_mechanism": [{"path": "光模块", "evidence_class": "UNKNOWN"}],
                "research_flow": {"风险事件": []},
            },
            "美联储流动性风险": {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "probability_score": None,
                "impact_score": None,
                "display": "宏观点不足，无法评分。",
                "features": {},
                "rule_version": "risk_v3",
            },
            "海外砍单风险": {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "display": "窗口内无砍单证据。",
            },
            "国内对冲政策力度": {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "display": "暂无政策加码证据。",
            },
            "说明": "内部说明不应主导阅读视图",
            "_policy": {"soft_llm_locked_fields": ["score"]},
        },
        "6_未来催化事件与关键观察": {
            "catalysts": [
                {
                    "catalyst_id": "dated:EVT-e",
                    "catalyst_name": "某公司将于2026年12月19日召开业绩说明会",
                    "catalyst_type": "DATED",
                    "expected_date": "2026-12-19",
                    "expected_window": None,
                    "related_entities": [],
                    "verification_metric": "official_calendar_or_filing",
                    "evidence_ids": ["EVT-e"],
                },
                "观察美股算力相关标的是否延续当日涨跌方向",
                "补齐产业硬核字段的公开来源",
            ],
            "monitoring_metrics": [
                {"id": "optical_800g", "name": "800G公开报价连续性", "verification_metric": "x"}
            ],
            "display_note": None,
        },
        "7_研究数据质量与证据完整性": {
            "research_coverage": {
                "entities_covered": 3,
                "entities_expected": 10,
                "industry_slots_valid": 0,
                "industry_slots_expected": 7,
                "evidenced_events": 1,
                "uncovered_areas": ["800G公开报价", "1.6T订单/验证证据"],
            },
            "evidence_distribution": {
                "E1": 1,
                "E2": 0,
                "E3": 0,
                "E4": 0,
                "E5": 0,
                "CONFLICTED": 0,
                "independent_evidence_links": 1,
                "reprint_evidence_links": 0,
            },
            "source_health_summary": {
                "lines": ["rss_news: fail ...", "sec_edgar: fail ..."],
                "success_rate": 0.0,
            },
            "conclusion_limitations": ["缺乏连续可比的 800G 公开报价"],
            "gpt_depth_tally": {"ok": 0, "skipped": 2},
            "market_as_of": {"NVDA": "2026-12-04"},
            "price_basis": "secret debug",
            "missing_fields": ["industry:光模块:800G最新报价变动"],
        },
        "固定备注池": {"notes": ["用户假设"]},
    }


def _report() -> DailyReport:
    return DailyReport(
        report_id="daily-2026-12-04",
        trade_date=date(2026, 12, 4),
        status="draft",
        title="indusRadar 日报 2026-12-04",
        summary="测试摘要",
        market_as_of={},
        sections=_fat_sections(),
        missing_fields=["LLM soft fields failed: debug", "news documents"],
        evidence_index=[
            Evidence(
                evidence_id="ev1",
                level=EvidenceLevel.A,
                source_id="sec",
                url="https://example.com",
                excerpt="x",
            )
        ],
        generated_at=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc),
        model_name="should-not-dominate",
        prompt_version="daily_outline_v9",
    )


def test_industry_view_hides_urls_and_keeps_full_skeleton():
    view = _daily_reader_view(
        "3_产业当日真实数据", _fat_sections()["3_产业当日真实数据"]
    )
    blob = str(view)
    assert "https://" not in blob
    assert "http://" not in blob
    assert "url=" not in blob
    assert "source_excerpt" not in blob
    assert "excerpt=" not in blob
    assert "EVT-" not in blob
    assert "dochash_" not in blob
    assert "【正式数据区】" not in blob
    # Full skeleton present
    assert "光模块" in view
    assert "HBM/存储" in view
    assert "半导体设备/材料" in view
    assert "AI SSD/推理算力" in view
    assert "800G最新报价变动" in view["光模块"]
    assert "1.6T订单传闻/实锤" in view["光模块"]
    assert "海外大厂资本开支传闻" in view["光模块"]
    assert "砍单/延期传闻（有/无）" in view["光模块"]
    assert "来源口径" in view["光模块"]["800G最新报价变动"]
    assert "付费" in view["光模块"]["800G最新报价变动"]["来源口径"]
    # CapEx findings without URLs
    capex = view["光模块"]["海外大厂资本开支传闻"]["本期"]
    capex_txt = "\n".join(capex) if isinstance(capex, list) else str(capex)
    assert "MSFT" in capex_txt
    assert "https://" not in capex_txt


def test_industry_empty_state_still_lists_fields():
    view = _daily_reader_view(
        "3_产业当日真实数据",
        {
            "光模块": {
                "800G最新报价变动": {"status": "NOT_AVAILABLE", "display": "暂无可靠公开数据"},
                "海外大厂资本开支传闻": {
                    "status": "ok",
                    "display": "现金0/指引0/租赁辅0/待核验0/异常0",
                    "items": [],
                    "zones": {"formal": [], "pending": [], "anomaly": []},
                },
            }
        },
    )
    assert "光模块" in view
    assert "800G最新报价变动" in view["光模块"]
    assert "暂不作方向性判断" in str(view["光模块"]["800G最新报价变动"]["本期"])
    assert "来源口径" in view["光模块"]["800G最新报价变动"]


def test_portfolio_view_filters_market_and_merges_status():
    view = _daily_reader_view(
        "4_一级组合标的投资跟踪", _fat_sections()["4_一级组合标的投资跟踪"]
    )
    assert list(view.keys()) == [
        "观察池",
        "今日新增正面信号",
        "今日新增负面信号",
        "估值/订单/客户/产能最新变化",
        "当日配置判断",
    ]
    pos = "\n".join(view["今日新增正面信号"])
    assert "新凯来" in pos
    assert "SOX" not in pos
    assert "纳指" not in pos
    cfg = "\n".join(view["当日配置判断"])
    assert "加仓观察：新凯来" in cfg
    assert "暂缓判断：寅谱、算苗" in cfg
    assert "买卖建议" in cfg
    assert "thesis_status" not in str(view)
    assert "ADD_WATCH" not in str(view)


def test_risk_view_score_and_unavailable():
    view = _daily_reader_view(
        "5_宏观环境地缘风险与组合影响",
        _fat_sections()["5_宏观环境地缘风险与组合影响"],
    )
    assert "7.2/10" in view["海外切割风险"]
    assert "暂无可靠评分" in view["美联储流动性风险"]
    blob = str(view)
    assert "probability_score" not in blob
    assert "rule_version" not in blob
    assert "transmission_mechanism" not in blob


def test_catalyst_view_no_filler_and_empty_note():
    view = _daily_reader_view(
        "6_未来催化事件与关键观察", _fat_sections()["6_未来催化事件与关键观察"]
    )
    fut = view["未来催化"]
    assert isinstance(fut, list)
    assert any("业绩说明会" in x for x in fut)
    joined = "\n".join(fut)
    assert "观察美股算力" not in joined
    assert "补齐产业硬核" not in joined
    assert "catalyst_id" not in joined
    assert "关键监测指标" in view
    assert "optical_800g" not in str(view["关键监测指标"])

    empty = _daily_reader_view(
        "6_未来催化事件与关键观察",
        {"catalysts": [], "monitoring_metrics": [{"name": "800G公开报价连续性"}]},
    )
    assert "本期暂无已确认的重大未来催化" in str(empty["未来催化"])


def test_markdown_and_docx_hide_leaks_and_audit_footers():
    report = _report()
    md = render_daily_markdown(report)
    assert "4. 一级组合标的【当日跟踪】" in md
    assert "5. 地缘风险当日打分（0–10分）" in md
    assert "6. 明日重点催化与观察清单" in md
    assert "7. 数据质量与来源（附录）" in md
    assert "## 来源索引" not in md
    assert "## 缺失项清单" not in md
    assert "模型:" not in md
    for tok in LEAK_TOKENS:
        assert tok not in md, tok
    assert "SOX" not in md
    assert "纳指收高" not in md
    assert "7.2/10" in md
    assert "暂无可靠评分" in md
    assert "加仓观察：新凯来" in md
    assert "核心数据覆盖情况" in md
    assert "来源采集实况" in md
    # §3–§7 reader body should not expose audit tokens
    s3 = md.split("## 3.")[1].split("## 4.")[0]
    s4 = md.split("## 4.")[1].split("## 5.")[0]
    s5 = md.split("## 5.")[1].split("## 6.")[0]
    s6 = md.split("## 6.")[1].split("## 7.")[0]
    s7 = md.split("## 7.")[1].split("## 固定")[0] if "## 固定" in md else md.split("## 7.")[1]
    for block in (s3, s4, s5, s6, s7):
        assert "EVT-" not in block
        assert "https://" not in block
        assert "url=" not in block
        assert "source_excerpt" not in block
        for tok in LEAK_TOKENS:
            assert tok not in block, tok
    assert "MSFT" in s3
    assert "【正式数据区】" not in s3
    assert "800G最新报价变动" in s3
    assert "来源口径" in s3
    assert "HBM/存储" in s3
    assert "AI SSD/推理算力" in s3

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "t.docx"
        write_daily_docx(report, path)
        doc = Document(str(path))
        text = "\n".join(p.text for p in doc.paragraphs)
    for tok in LEAK_TOKENS:
        assert tok not in text, tok
    assert "来源索引" not in text
    assert "缺失项清单" not in text
    assert "加仓观察：新凯来" in text
    # Header should not emphasize model debug
    assert "should-not-dominate" not in text
