# 日报 / 周报真实数据获取与 LLM 分工实施规范

> 目标：在现有 `cursor/template-reports-viewer-6e17` 分支基础上，优先让日报、周报中的可公开获取字段真正有数据，而不是继续扩充空模板或让 LLM 填空。
>
> 本文是对现有实现的增量任务说明。不要重建项目，不要替换已有 SQLite、SQLAlchemy、Collector、Report、Viewer 结构。先修正数据链路，再增加新采集器。

## 0. 对当前分支的代码审查结论

已检查当前分支的 README、sources/watchlist 配置、collector pipeline、RSS、AKShare、BaoStock、yfinance、FRED、metrics、events、daily.py、weekly.py 和三个 prompts。

### 0.1 已经有的真实采集能力

| 能力 | 当前实现 | 结论 |
|---|---|---|
| A 股个股日线 | `akshare_cn.py`，失败后 `baostock_cn.py` | 已有，需加强交易日/复权口径和质量检查 |
| 美股个股、指数、ETF 日线 | `yfinance_us.py` + `yahoo_chart.py`（Yahoo 体系备用） | 已有；当前也通过 Yahoo ticker 拉取 A 股 ETF 代理。yfinance 与 yahoo_chart 同属 Yahoo 体系，仅为冗余兜底，**不作独立交叉验证**；东财 kline 才是异源备用 |
| 光模块自定义等权篮子 | `basket.py` | 已有，依赖成分股行情 |
| 美国利率、美元广义指数 | `fred_macro.py` | 已有，使用 FRED CSV；DTWEXBGS 不是 ICE DXY |
| 北向收盘汇总 | `eastmoney_hsgt.py` | 东方财富 history + kamt；成交额入库，净买入仅 API 原样 |
| Yahoo 宏观代理 | `yfinance_macro.py` | 已有备用/代理逻辑，报告必须保留 proxy 标记 |
| 新闻 | `rss_news.py` | 只保存 RSS 标题、摘要、链接和时间，不是全文搜索引擎 |
| 事件抽取 | `events.py` | DeepSeek 从已采集新闻元数据抽取事件 |
| 日报/周报 | `reports/daily.py`、`weekly.py` | 章节已搭好，但大量产业字段仍是固定缺失值 |

### 0.2 当前最大缺口

1. `sources.example.yaml` 虽然列出一些 RSS，但官方资料来源覆盖很弱；SEC、巨潮均处于 testing/disabled，未形成真实公告采集。
2. 没有出口管制官方采集器、政府采购/招标采集器、公司 IR 披露采集器、产品规格/白皮书采集器。
3. 新闻目前主要依赖 RSS 标题和摘要；不能假设摘要包含订单金额、价格、客户、产能等关键事实。
4. 日报 `_industry_from_events()` 只有关键词匹配事件，800G 报价、HBM 价格、招标金额等字段仍然硬编码为 MISSING。
5. 事件抽取 `_coerce_event()` 当前把 `event_date` 固定写成 `None`，即使 LLM 返回了日期也会丢失。
6. 日报事件查询按 `created_at` 取最近 30 条，没有限制报告日期/新闻发布时间窗口，旧事件可能混入当日。
7. 周报事件查询 `select(EventRow).limit(50)` 没有日期过滤和确定排序，可能把历史事件混进本周。
8. 日报 `market_as_of` 当前把 US、CN 都写成同一个 `trade_date`。A 股和美股交易日历、时区不同，不能假定同一自然日都有对应收盘数据。
9. RSS collector 在同一个循环中抓取多个 feed；某个 feed 抛异常会中断整个 collector，其他 feed 也可能全部丢失。必须做到单 feed 隔离。
10. README 将 Phase 1–4 标为 Done，但“有采集器”不等于“数据源经过运行验证”。增加数据源实测状态，不要仅凭代码存在标记 Done。

## 1. 数据分层：明确哪些由代码取、哪些由 LLM 做

每个报告字段必须标记一种获取方式：

- **DIRECT**：公开源直接返回结构化数据，Python 解析并存储。
- **DOCUMENT**：公开文件/公告/网页，Python 下载元数据和正文/表格，LLM 从材料提取事实。
- **LLM_EXTRACT**：只负责从已采集的材料提取实体、事件、阶段、影响，不负责产生原始事实。
- **DERIVED**：Python 根据已存储的原始数据计算。
- **MANUAL_OR_PAID**：公开数据不充分、需要人工录入或商业数据库；MVP 不强行填充。
- **NOT_PUBLIC**：商业机密或通常不公开，报告应明确缺失，不推算为事实。

严格原则：
- 所有数字的原始值必须来自 DIRECT 或 DOCUMENT 中的原始证据。
- LLM 可以把文档里的数字提取为结构化字段，但每个数字必须保留原文摘录、来源 URL、发布时间和 evidence_id。
- Python 负责计算涨跌幅、周变化、金额汇总、均值、分位数、事件数量、趋势变化。
- LLM 负责语义理解、事件归类、产业链关系解释、事实/传闻区分、报告文字表达。
- LLM 不得估算未披露订单、砍单比例、稼动率、报价或客户份额。
- “今天没有新材料”与“今天产业没有变化”是两件事。报告应写“本期未发现新增可靠公开披露”，不可写“没有变化”。

## 2. 日报和周报：字段—来源—实现映射

### 2.1 市场核心数据（优先完成，绝大多数无需 LLM）

| 报告字段 | 获取方式 | 主来源/当前实现 | Python 处理 | LLM |
|---|---|---|---|---|
| 纳斯达克综合指数 | DIRECT | Yahoo Finance `^IXIC`（当前 yfinance） | 收盘价、日涨跌、周涨跌 | 不需要 |
| 费城半导体指数 SOX | DIRECT | Yahoo Finance `^SOX`（当前 watchlist） | 同上 | 不需要 |
| SMH 半导体 ETF | DIRECT | Yahoo Finance `SMH` | 同上；明确是 ETF，不是指数 | 不需要 |
| NVDA、AMD、AVGO | DIRECT | yfinance | OHLCV、日/周涨跌 | 不需要 |
| MSFT、AMZN、GOOGL、META | DIRECT | yfinance | OHLCV、日/周涨跌；用于 CapEx 语境 | 不需要 |
| A 股重点股票 | DIRECT | AKShare，BaoStock 备用 | OHLCV、日/周涨跌 | 不需要 |
| A 股半导体/芯片 ETF | DIRECT | 当前 watchlist 的 512480、159995 Yahoo ticker | ETF 收盘和涨跌；注明代理属性 | 不需要 |
| 光模块自定义篮子 | DERIVED | 当前 basket.py 的成分股行情 | 等权指数/日变化；记录成分与权重 | 不需要 |
| AI 算力自建代理 | DERIVED | 当前日报 NVDA/AMD/AVGO | 固定规则计算等权收益；明确非官方指数 | 可解释，不可改数 |
| 北向资金 | DIRECT | `eastmoney_hsgt.py`：RPT_MUTUAL_DEAL_HISTORY + kamt 收盘 | 成交额（万元）入库；净买入仅当 API 仍返回；停披后报告标注「停披」+成交额 | 不得估算净流入 |

**必须修正的市场日期逻辑：**
- CN 和 US 分别确定最近完整交易日，分别写入 `market_as_of.CN`、`market_as_of.US`。
- 交易日历应识别周末、节假日、半日市、夏令时和临时休市。
- 数据日期、采集时间、市场时区、延迟状态分别保存。
- yfinance 数据必须标注其数据提供方及延迟/授权限制，不得描述为实时行情。
- 复权口径必须统一。建议用于当日行情展示的收盘价采用未复权收盘价；用于长期收益计算时另设 adjusted close 字段/数据集。不可把 AKShare 前复权与 BaoStock 前复权、yfinance 未复权数据不加区分地拼接。
- 不能以同一个自然日作为 A 股和美股的共同交易日期。

### 2.2 宏观数据（DIRECT + DERIVED）

当前 FRED collector 已有：
- `DGS2`：美国 2 年期国债收益率，单位 percent。
- `DGS10`：美国 10 年期国债收益率，单位 percent。
- `DTWEXBGS`：贸易加权美元广义指数，**不等于 ICE DXY**。

建议继续采集：
- 美联储政策利率：从 Federal Reserve 官方发布材料/可核验官方数据源获取；不要用媒体预测替代实际利率。
- SOFR：FRED series `SOFR`，用于短端资金市场参考（需保留 series metadata）。
- VIX：可选官方/授权来源；如果用 Cboe 历史文件，先核验下载条款和字段。
- 其他宏观序列只在报告确实使用时增加，不要无目的堆指标。

| 报告字段 | 获取方式 | 处理 |
|---|---|---|
| 美债 2Y / 10Y | DIRECT：FRED | 展示最新观测值和观测日期 |
| 美债周变化 | DERIVED | 本周首个有效观测值与最后有效观测值相减，注明日期 |
| 美元环境 | DIRECT + DERIVED | DTWEXBGS 的变化率/点数变化，标注广义美元指数代理 |
| 美联储表态 | DOCUMENT + LLM_EXTRACT | FOMC 声明、会议纪要、主席讲话原文；LLM 摘取政策倾向并附引用 |
| 流动性判断 | DERIVED + LLM | 先提供可观测利率/流动性指标，LLM 解释，不输出无模型分数 |

FRED 当前 CSV 方式可保留为免费 MVP 路径；若未来改用 FRED API，API Key 放环境变量。不要在代码或 YAML 里写真实密钥。

### 2.3 光模块 / 光芯片

| 原模板字段 | 能否直接公开获取 | 推荐信息源 | 实施方法 | LLM 角色 |
|---|---|---|---|---|
| 800G 最新报价变动 | 通常不具备稳定免费公开的连续报价 | TrendForce/LightCounting 公开新闻或摘要、厂商公开资料；完整价格序列可能需订阅 | 建立 `optical_price_observations`；记录产品规格、报价口径、币种、日期、来源；未取得明确报价不生成价格 | 从公开材料提取报价及口径；判断是否可比 |
| 1.6T 订单传闻/实锤 | 可获取部分公开披露，非公开订单通常不可得 | 上市公司公告、业绩会、IR 活动记录、客户认证公告、可信专业/行业媒体 | 事件阶段字段：研发→送样→客户验证→小批量→规模量产→批量交付；订单金额/数量仅在原文明确时提取 | 识别订单/送样/验证/量产阶段；将传闻标为 D |
| 海外大厂资本开支 | 多数可从财报/业绩会公开材料获取 | Microsoft、Amazon、Alphabet、Meta、NVIDIA IR；美国上市公司 SEC 10-Q/10-K/8-K | 建立季度 CapEx 数据表；区分实际资本开支、管理层指引、媒体估算；记录 fiscal period 和会计口径 | 从业绩会/公告解释增长原因、AI 数据中心关联；不可把媒体预测当公司实际支出 |
| 砍单/延期传闻 | 只能获取公开报道/公司确认的部分 | 公司公告、供应商公告、专业媒体具名报道 | 保存传闻状态、来源数量、首次/最近披露时间、是否被官方确认；没有公开证据不写“无砍单” | 多来源聚类、冲突识别、传闻/确认分类；不得计算“真实比例” |

光模块技术信息应优先跟踪厂商官网产品页、数据手册、技术白皮书和正式新闻稿。可把公开参数抽取成产品版本表，但不要把不同测试条件下的速率/功耗直接横向排名。

### 2.4 HBM / 存储

| 原模板字段 | 能否直接公开获取 | 推荐信息源 | 实施方法 | LLM 角色 |
|---|---|---|---|---|
| HBM3E 现货价格波动 | HBM 价格通常是合约/客户谈判性质；免费公开连续现货报价不足 | TrendForce / DRAMeXchange 公开新闻和摘要；厂商财报及公开指引 | 只有明确标注价格类型、规格、单位、时间的报价才入库；区分现货价、合约价、ASP、预测价 | 提取价格和口径，判断不同来源是否可比较 |
| 封测稼动率 | 企业实际稼动率通常不是稳定公开字段 | ASE、Amkor、长电科技、通富微电、华天科技等公司公告/财报/业绩会 | 直接披露的利用率才记数值；否则保存营收、产能、资本开支、扩产等代理变量，不能换算成真实稼动率 | 解释代理变量，明确“趋势推断”而非事实 |
| 国内新产能进度 | 部分可公开 | 公司公告、环评公示、项目备案、政府新闻、招标、中标、竣工/验收信息 | 建立项目阶段：规划→备案→开工→设备进场→试产→量产；记录公告时间和项目地点 | 从长文档提取项目、产能、投资额、预计时间和阶段 |
| HBM 产品迭代 | 可从厂商公开资料获取部分 | SK hynix、Samsung、Micron 官方新闻稿、产品/技术资料 | 记录 HBM3E/HBM4 代际、堆叠层数、带宽/容量等原文参数 | 提取参数并比较版本；保留原始单位 |

**稼动率代理指标必须单独命名**，例如 `utilization_signal`，不得写进 `utilization_rate_pct`。代理指标可包括：
- 公司直接披露的产能利用率（若有）。
- 营收、出货量、产量的连续变化。
- 新设备采购和扩产公告。
- 交付周期、订单积压的正式披露。
代理指标只能支持定性趋势，不能推算一个看似精确的百分比。

### 2.5 半导体设备 / 材料

| 原模板字段 | 能否直接公开获取 | 推荐信息源 | 实施方法 | LLM 角色 |
|---|---|---|---|---|
| 出口管制最新动态 | **可以，优先官方源** | 美国 BIS News & Updates、BIS Federal Register Notices、Federal Register API；中国商务部/海关总署等官方公告 | 抓取官方列表和规则正文，保存发布日期、生效日期、规则编号、产品/实体/国家范围 | 摘取受影响技术、产品、企业、国家、限制内容；区分拟议规则/最终规则/生效规则 |
| 国产设备招标落地金额 | **公告公开时可以** | 中国政府采购网、地方公共资源交易平台、政府/高校/研究院采购公告、上市公司公告 | 解析采购意向、招标预算、中标公告、合同公告、验收公告；分别存预算金额、中标金额、合同金额，不混加 | 从公告表格提取项目、采购方、供应商、设备、金额、日期 |
| 新凯来/同类设备行业消息 | 部分公开 | 企业官方新闻/展会材料、政府新闻、专利公开、招投标、产业媒体 | 实体别名词典 + 关键词检索；专利只作为技术活动线索，不代表产品量产 | 实体消歧、事件阶段、证据等级、产业链解释 |

中国政府采购网部分搜索页面有验证码/交互限制。**不得绕过验证码或反爬机制**。优先使用公开公告页面、官方 RSS/公开下载/可允许的检索方式；若无法稳定程序化访问，先保留官方链接和人工补录入口，不将该源标为 active。

### 2.6 AI SSD / 推理算力

| 原模板字段 | 能否直接公开获取 | 推荐信息源 | 实施方法 | LLM 角色 |
|---|---|---|---|---|
| 寅谱/瞬元参数对标 | 取决于是否有正式公开规格书/发布资料 | 企业官网、产品页、技术白皮书、展会演讲、专利、官方公众号/新闻稿 | 建立产品参数库；未知参数为 null，不用媒体猜测补齐 | 从 PDF/网页提取参数，识别测试条件、产品型号和版本 |
| 英韧/忆芯/群联主控迭代 | 大部分公开产品信息可采集 | InnoGrit、忆芯科技、Phison 官方产品页、数据手册和新闻稿 | 追踪主控型号、PCIe 代际、NVMe 版本、NAND 支持、顺序/随机性能、功耗、发布时间 | 参数提取、型号归一化、同条件对比 |
| 推理算力需求变化 | 没有统一直接指标 | 云厂商 CapEx、AI 服务收入/使用量披露、服务器/存储厂商财报、公开招标 | 仅汇总实际披露指标，建立季度/年度时间序列 | 解释存储、GPU、网络需求传导，明确推断链条 |

产品参数对比必须保存：产品型号、固件/版本、NAND 类型、容量、接口、测试平台、测试条件、原始单位、来源日期。条件不同则标记“不可直接比较”。

### 2.7 其他周报字段

| 周报字段 | 获取方式 | 推荐处理 |
|---|---|---|
| 本周宏观数据 | DIRECT + DERIVED | 从已存宏观时间序列计算周首/周末变化 |
| 美股/ A 股标的周涨跌 | DERIVED | 从真实日线计算；不同市场各自选首末有效交易日 |
| 国内算力政策落地条数 | DIRECT + LLM_EXTRACT | 官方政策来源去重后按本周发布日期计数 |
| 地方智算招标总规模 | DOCUMENT + LLM_EXTRACT + DERIVED | 仅汇总本周公开预算/中标/合同金额，三种金额分开统计 |
| 半导体大基金/国资动态 | DOCUMENT + LLM_EXTRACT | 官方公告、公司公告、基金/国资机构公开新闻 |
| 头部厂商长协落地 | DOCUMENT + LLM_EXTRACT | 仅正式披露；匿名传闻单独显示 |
| 国产替代验证节点 | DOCUMENT + LLM_EXTRACT | 从客户验证、送样、导入、量产公告抽取阶段 |
| 机器人触觉/精密制造 | DOCUMENT + LLM_EXTRACT | 官方产品、客户、量产、招标、订单事件；无数据则不填造 |

## 3. 建议新增的公开信息源清单

以下是优先调研入口。Cursor 接入前仍需实测 HTTP 状态、响应格式、发布时间字段、条款和更新频率；不要因为 URL 能打开就直接标记 active。

### 3.1 官方宏观/市场/公司披露

| 来源 | 官方入口 | 用途 | 建议状态 |
|---|---|---|---|
| FRED DGS2 | https://fred.stlouisfed.org/series/DGS2 | 美国 2Y | 当前已有 |
| FRED DGS10 | https://fred.stlouisfed.org/series/DGS10 | 美国 10Y | 当前已有 |
| FRED DTWEXBGS | https://fred.stlouisfed.org/series/DTWEXBGS | 美元广义指数，非 ICE DXY | 当前已有 |
| SEC EDGAR APIs | https://www.sec.gov/search-filings/edgar-application-programming-interfaces | 美股公司 submissions / XBRL companyfacts | 高优先级新增 |
| SEC data submissions | https://data.sec.gov/submissions/ | 公司 CIK 对应 filing 元数据 | 高优先级新增 |
| SEC companyfacts | https://data.sec.gov/api/xbrl/companyfacts/ | 财务指标 XBRL | 高优先级新增 |
| SEC Developer Resources | https://www.sec.gov/about/developer-resources | User-Agent、访问规则、RSS/开发说明 | 接入前必读 |
| MIIT 电子信息司政策文件 | https://www.miit.gov.cn/gyhxxhb/jgsj/dzxxsnew/zcwj/ | 中国半导体/电子信息政策 | 高优先级新增 |
| MIIT RSS 订阅入口 | https://www.miit.gov.cn/RRSdy/ | 发现官方 RSS | 先解析页面实际提供的 feed，不猜 feed URL |
| 中国政府采购网 | https://www.ccgp.gov.cn/ | 政府采购/中标信息 | 高价值；先验证可程序化访问限制 |
| 采购意向查询 | https://cgyx.ccgp.gov.cn/cgyx/pub/projSearch | 采购意向 | 页面可能有验证码，不得绕过 |
| 中国公共资源交易平台 | https://www.ggzy.gov.cn/ | 公共资源交易公告 | 逐省验证公开页面/条款 |
| 巨潮资讯 | https://www.cninfo.com.cn/ | A 股公司公告 | 当前 testing；实现前验证稳定接口/条款 |
| 上交所 | https://www.sse.com.cn/ | 上市公司公告 | 候选官方源 |
| 深交所 | https://www.szse.cn/ | 上市公司公告 | 候选官方源 |

SEC 的公开数据 API 可免费访问，不需要 API Key；请求必须带可识别的 User-Agent，并遵守 SEC Fair Access。公司 CIK 映射应通过 SEC 官方 company tickers/公司 submissions 数据维护，不能让 LLM 猜 CIK。

### 3.2 出口管制和政策

| 来源 | 官方入口 | 用途 |
|---|---|---|
| BIS News & Updates | https://www.bis.gov/news-updates | 出口管制新闻/政策 |
| BIS Federal Register Notices | https://www.bis.gov/regulations/federal-register-notices | BIS 规则、拟议规则、最终规则 |
| Federal Register API | https://www.federalregister.gov/developers/documentation/api/v1 | 按日期/机构/主题检索正式文件 |
| MIIT 电子信息司政策 | https://www.miit.gov.cn/gyhxxhb/jgsj/dzxxsnew/zcwj/ | 国内电子信息产业政策 |
| 中国商务部 | https://www.mofcom.gov.cn/ | 出口管制及贸易政策公告 |

### 3.3 专业/行业信息源

| 来源 | 官方入口 | 用途 | 边界 |
|---|---|---|---|
| WSTS Recent News | https://www.wsts.org/76/Recent-News-Release | 全球半导体市场规模/预测 | 公开新闻和摘要；不是日频报价 |
| SEMI Billings Report | https://www.semi.org/en/products-services/market-data/equipment/billings-report | 半导体设备账单趋势 | 该页面说明月度新闻稿已于 2022 年 2 月停止；更细数据可能收费，不要误设为免费月度 RSS |
| TrendForce Press Center | https://www.trendforce.com/presscenter | DRAM/HBM/光通信产业公开新闻和摘要 | 完整研究/价格数据可能收费 |
| DIGITIMES | https://www.digitimes.com/ | 亚洲供应链报道 | RSS/全文可访问性需实测，部分内容订阅 |
| EE Times | https://www.eetimes.com/ | 半导体/电子工程新闻 | 当前已有 RSS，逐 feed 监控 |
| Semiconductor Digest | https://www.semiconductor-digest.com/ | 制造/设备行业信息 | 当前已有 RSS，逐 feed 监控 |
| Electronics Weekly | https://www.electronicsweekly.com/ | 电子产业新闻 | 当前已有 RSS |
| IEEE Spectrum | https://spectrum.ieee.org/ | 技术趋势/工程背景 | 当前已有 RSS；不是订单数据源 |

### 3.4 公司 IR 和产品规格来源

对以下公司建立可配置的 IR/官方产品页清单，不要把全部网站硬编码到一个爬虫里：

- 云厂商/算力：Microsoft、Amazon、Alphabet、Meta、NVIDIA。
- 光模块/光通信：中际旭创、新易盛、光迅科技、Coherent、Lumentum 等。
- HBM/存储：SK hynix、Samsung、Micron。
- 封测：ASE、Amkor、长电科技、通富微电、华天科技。
- 设备：北方华创、中微公司、拓荆科技，以及新凯来可核验的官方发布。
- SSD 主控：Phison、InnoGrit、忆芯科技及其他已确认实体。

公司列表应配置 `entity_id`、官方名称、别名、IR URL、产品页 URL、上市代码/CIK（若适用）、跟踪主题。非上市公司没有 CIK 时，不得强行填充。

## 4. 采集实现设计（沿用现有架构）

### 4.1 不要重写现有 pipeline

保留现有 `Collector` 接口、`run_collect()`、SQLite persistence 和报告生成结构。新增 collector 按业务边界拆分：

- `sec_filings.py`：SEC submissions/filings/XBRL。
- `official_policy.py`：BIS、Federal Register、MIIT 等官方政策。
- `cn_filings.py`：巨潮/交易所公告（先做可用性验证）。
- `procurement.py`：政府采购、公共资源交易公告。
- `company_ir.py`：公司 IR 新闻稿/业绩材料索引。
- `product_specs.py`：官方产品页/规格书索引。
- `rss_news.py`：保留，但改为单 feed 隔离和 source health 记录。

每个 collector 统一返回原始文档或结构化 observation，不能在 collector 里直接调用 LLM 写日报。

### 4.2 原始文档存储

当前 `RawDocumentRow` 可继续用作 MVP，但需要增加或关联以下字段：
- `document_type`：press_release / filing / policy / procurement / product_spec / media_article / transcript。
- `event_date`：事件实际发生日（若材料明确）。
- `published_at`：来源发布时间。
- `fetched_at`：采集时间。
- `updated_at_source`：来源更新时间（若可得）。
- `source_id`、`source_category`、`source_tier`。
- `language`、`country`。
- `entity_ids`、`topic_ids`（可先 JSON）。
- `content_hash`。
- `raw_metadata_json`：原始响应中的重要元数据。
- `content_text` 或受限长度的 `content_excerpt`；注意版权和网站条款，不批量复制付费全文。
- `is_mock`。

结构化事实另建 `ExtractedFactRow` 或等价表，至少记录：
- `fact_id`、`document_id`、`field_name`、`value_numeric` / `value_text`。
- `unit`、`currency`、`period_start`、`period_end`、`as_of_date`。
- `product_model`、`entity_id`、`event_stage`。
- `evidence_excerpt`、`evidence_level`、`extraction_method`、`model_name`。
- `verification_status`：unverified / corroborated / official_confirmed / rejected。
- 原始来源 URL。

避免把所有产业信息都塞在 Event.summary 一段文本中。事件描述与可计算事实需要分开存储。

### 4.3 事件结构

事件至少需要：
- event_id
- canonical_title
- event_type
- event_date
- published_at
- first_seen_at
- last_seen_at
- entities
- topics
- product/technology
- event_stage
- direction
- impact_horizon
- evidence_level
- evidence[]
- status：new / ongoing / updated / corrected / contradicted / closed
- open_questions[]

同一事件多篇报道应聚合为一个 canonical event，保留多个 evidence，而不是日报重复计数。

修复 `_coerce_event()` 丢弃 event_date 的问题。事件日期无法从材料确认时应为 null，不能用发布时间替代事件发生日期。

### 4.4 RSS 和抓取可靠性

- 每个 RSS feed 单独 try/except；一个 feed 失败不影响其他 feed。
- 每个 feed 单独记录 status_code、last_success、last_error、item_count、latest_published_at。
- 解析 `published` 和 `updated`，优先 published；没有发布时间的条目仍可存档，但不进入“当日新增”统计，除非另有规则。
- 使用 URL canonicalization 和 content hash 去重。
- 采集标题/摘要/链接即可满足初版；如需正文，必须验证站点条款和访问许可。
- 不能只依赖 RSS。官方公告列表页和 API 应使用专门 collector。
- feed 配置需包含 source_id、publisher、source_category、language、country、topics、enabled、access_method、cost_tier、license_notes。

## 5. LLM 任务边界和提示词输入

### 5.1 适合 LLM 的任务

1. 从公告/新闻/业绩会材料中抽取事件、实体、产品、技术路线、订单阶段。
2. 从正式财报/业绩会中提取 CapEx 数字、期间、单位、管理层指引，并提供原文摘录。
3. 从采购公告 PDF/HTML 表格中抽取采购单位、设备、预算金额、中标金额、合同金额、供应商。
4. 从政策文件中提取受影响国家、企业、产品、技术、限制措施、生效日期。
5. 从产品规格书中抽取型号、接口、性能、功耗、容量和测试条件。
6. 将同一事件的不同来源聚类，识别重复报道、相互矛盾和证据升级。
7. 将本周事件与上周事件比较，判断新增、持续、强化、减弱、反转。
8. 对已验证事实做产业链影响分析，并将每个推断步骤标记为 verified / inferred / to_verify。
9. 将结构化证据包写成中文日报/周报文字。

### 5.2 不适合 LLM 的任务

- 获取行情和报价原始数值。
- 计算涨跌幅、均值、金额合计、事件计数。
- 猜测缺失的订单金额、客户、产能、稼动率。
- 根据股价涨跌反推产业订单或供需。
- 把“未检索到”表述成“没有发生”。
- 将匿名消息升级为官方事实。
- 将不同口径/单位/测试条件的数据直接比较。

### 5.3 LLM 结构化输出要求

每个抽取字段都需要带：
- value
- unit
- period / as_of_date
- source_document_id
- evidence_excerpt
- evidence_level
- extraction_confidence（仅代表抽取置信度，不代表事实可信度）
- verification_status
- is_inference

数值字段必须能定位到输入文档中的原文片段。若没有明确原文，value=null。不能只给模型一个新闻标题就要求它输出订单/金额/价格。

## 6. 日报与周报的正确生成顺序

### 6.1 日报

1. 分别取得 A 股和美股最近完整交易日。
2. 采集行情、宏观数据、官方公告、政策、RSS/专业媒体/行业媒体。
3. 对原始材料去重和时间过滤。
4. LLM 对新增材料进行事件与事实抽取。
5. 对数字字段做规则校验和证据回链。
6. Python 计算日涨跌、指数篮子、宏观最新值和事件数量。
7. 按报告字段映射组装结构化 evidence bundle。
8. LLM 仅对已验证 evidence bundle 写核心结论、产业链解释、催化观察。
9. 输出报告并附数据日期、缺失字段、来源索引和采集健康状态。

日报事件窗口应以各来源的 `published_at` 和可确认的 `event_date` 为准，不能简单取数据库最近创建的 30 条。旧事件可作为“持续跟踪”，不可当作“今日新增”。

### 6.2 周报

1. 周报使用 ISO week 的周一至周日作为报告区间。
2. 行情周变化使用该市场本周首个有效收盘与最后有效收盘，分别记录实际起止交易日。
3. 宏观数据用本周可用观测值计算首末变化；若只有一个观测值，明确写单点。
4. 产业事件按 `event_date` 优先、`published_at` 兜底筛选本周新增事件。
5. 将本周事件与前一周事件按 canonical event/entity/topic 对比，识别持续、强化、减弱、反转。
6. 招标金额按预算、中标、合同分别汇总，避免重复计算同一项目的不同公告阶段。
7. LLM 只对差异和产业影响进行解释，数值由 Python 计算。
8. 周报必须说明本周实际覆盖了多少个交易日、多少条新增事件、多少条持续事件、哪些数据源缺失。

修复当前 weekly.py 无日期过滤的 EventRow 查询；必须按本周时间范围和事件状态筛选，且有确定排序。

## 7. 优先实施顺序（按实际报告价值）

### P0：先修正现有实现，不新增复杂依赖

- [ ] 修复日报 US/CN market_as_of 使用同一 trade_date 的问题。
- [ ] 修复事件 event_date 被丢弃的问题。
- [ ] 日报事件只展示本期新增/持续事件，并严格区分。
- [ ] 周报事件按本周过滤、按时间排序；不得随机取前 50 条。
- [ ] RSS 单 feed 失败隔离。
- [ ] RSS feed 健康状态和每源采集数量。
- [ ] 行情统一复权/未复权字段口径。
- [ ] 所有数据记录 source_id、source_url、published/observation/trade date、fetched_at。
- [ ] 报告区分“暂无可靠公开数据”和“本期未发现新增可靠公开信息”。

### P1：让现有可获取字段完整可靠

- [ ] A 股/美股行情和指数/ETF 代理验证。
- [ ] 光模块篮子成分和权重规则明确。
- [ ] FRED 最新值、周变化、观测日期完整。
- [ ] 对现有 RSS 每个 feed 做实测；错误 feed 禁用或替换。
- [ ] 增加 MIIT 官方政策列表/RSS 发现和采集。
- [ ] 增加 BIS / Federal Register 官方政策采集。
- [ ] 增加 SEC submissions + filings 元数据采集。
- [ ] 从官方 IR/财报材料获取北美云厂商 CapEx。
- [ ] 报告自动显示数据源健康情况。

### P2：产业公告和采购事件

- [ ] 验证巨潮资讯/交易所公告的稳定、合法接入方式。
- [ ] 中国政府采购网和地方公共资源交易平台先做小范围可用性验证。
- [ ] 建立采购意向/招标/中标/合同/验收不同记录类型。
- [ ] 对官方公告 PDF/HTML 做文本和表格抽取。
- [ ] 对新凯来等实体建立别名词典和官方信息源列表。

### P3：产业产品与价格资料

- [ ] TrendForce / DRAMeXchange / LightCounting 公开内容监测。
- [ ] 800G/1.6T 报价记录表；无公开报价则保留缺失。
- [ ] HBM3E/HBM4 价格口径管理；无可靠报价不填。
- [ ] 光模块/主控/SSD 产品规格书抽取。
- [ ] 寅谱/瞬元实体及产品归属经人工确认后再建立产品表。
- [ ] 付费数据库仅作为未来可选项，不作为 MVP 依赖。

## 8. 数据源配置要求

更新 `config/sources.example.yaml` 时，每个源至少包括：

```yaml
source_id: miit_electronics_policy
name: MIIT Electronics Policy
source_category: official_policy
publisher: Ministry of Industry and Information Technology
access_method: rss_or_html
base_url: https://www.miit.gov.cn/gyhxxhb/jgsj/dzxxsnew/zcwj/
cost_tier: free
requires_api_key: false
availability_status: testing
enabled: false
evidence_tier_default: A
rate_limit_per_minute: 3
license_notes: "仅使用公开信息；遵守网站访问规则"
fallback_source_ids: []
topics: [semiconductor, ai_compute, equipment]
last_verified_at: null
```

注意：
- `availability_status: active` 只能在本机真实成功采集、字段通过校验后设置。
- 不能预设所有 RSS 都可用；当前 SEMI RSS 已标为 403/testing，保持 disabled 直到找到官方可用入口。
- SEMI Billings 页面明确说明月度新闻稿已停止，不要把它列为可用的免费月度数据 feed。
- TrendForce 等来源可以抓公开新闻/摘要，但完整价格序列不得假设免费。
- 中国政府采购页面出现验证码时，不得尝试绕过。
- 所有源必须有 fallback 或明确标记 no_fallback。

## 9. 测试和验收

### 9.1 Collector 测试

每个新增 collector 至少覆盖：
- 正常返回数据。
- 空结果。
- HTTP 403/404/429/5xx。
- 超时。
- 缺失发布时间。
- 日期时区转换。
- 重复文档。
- 字段结构变化。
- 一个源失败不影响其他源。
- 原始来源 URL 和时间字段完整保留。

### 9.2 报告验收

使用固定 fixture 构造：
- 一条公司正式披露的 1.6T 客户验证事件。
- 一条单一来源的砍单传闻。
- 一条 BIS 出口管制规则。
- 一条政府采购中标公告（预算和中标金额不同）。
- 一条产品规格书参数。
- 一组跨 A 股/美股日期不一致的行情。
- 一条上周持续事件，本周没有新进展。

预期：
- 事实和传闻分开展示。
- 1.6T 客户验证不被写成批量订单。
- 采购预算、中标、合同金额不重复相加。
- 产品参数保留测试条件。
- US/CN 行情 as-of 日期分别显示。
- 上周事件不会被写成“本日新增”。
- 无可靠报价的 800G/HBM 价格仍显示“暂无可靠公开数据”。
- LLM 关闭时，确定性数字和事件清单仍然可以生成。

### 9.3 最终验收标准

第一阶段不是要求所有产业指标都有数字，而是要求：
1. 所有可公开直接获取的字段有真实数据链路。
2. 所有公告/政策/新闻事件可追溯到原文。
3. 所有可计算指标由 Python 确定性计算。
4. 所有需要语义理解的字段由 LLM 从已采集材料提取。
5. 无公开数据的字段被明确识别，而不是由 LLM 填充。
6. 日报和周报严格按各自时间窗口生成。
7. 数据源状态经过实测，不以配置文件中的 enabled 代替真实可用性。

## 10. Cursor 本轮执行指令

本轮只做“日报/周报真实数据链路完善”，不要重构 UI，不要改品牌，不要引入多 Agent、微服务或付费数据库。

请按以下顺序工作：
1. 先阅读本规范和当前代码，给出文件级差距清单。
2. 实施 P0 修复并增加测试。
3. 实测 P1 已有源，形成 source health 报告；不要仅凭接口名称判断可用。
4. 增加 MIIT、BIS/Federal Register、SEC 官方数据采集器。
5. 对 CapEx 先用 SEC/公司 IR 公告材料实现，不要先爬新闻猜测。
6. P2/P3 只做可行性验证和数据模型设计，未经验证的来源保持 testing。
7. 每完成一个阶段运行 pytest，并提供真实采集结果样例（注明采集时间、数据日期、source_id）。
8. 更新 README 中 Phase 状态：只有通过真实端到端采集验收的功能才能标记 Done。

**本轮最终交付：**
- 可执行的 P0 修复。
- P1 官方/宏观/行情数据链路。
- 一份实测数据源状态表。
- 日报/周报字段覆盖矩阵（字段、数据方式、来源、是否成功、缺失原因）。
- 测试结果和一份真实数据生成的日报/周报样例。
