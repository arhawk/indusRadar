> Repo mirror of Zhao Leo’s master V1.0 (Project store: `docs/architecture-master-v1.md`).
> Phase 0 docs: `docs/phase0/`.

# indusRadar 投研系统技术架构与开发实施总纲

**版本：V1.0**  
**系统定位：算力、半导体、光模块产业链投研情报与量化监测系统**  
**核心技术分工：Python 数据与计算引擎 + Jev 结构化判断引擎 + GPT 深度研究引擎**

---

# 1. 项目目标与设计原则

## 1.1 系统目标

构建一套能够自动完成以下工作的投研系统：

1. 自动采集市场行情、产业数据、公司公告、政策文件、行业新闻。
2. 对采集数据进行清洗、去重、时间标准化和来源追踪。
3. 使用 Python 计算所有可以通过明确公式获得的指标。
4. 使用 Jev 对大量非结构化信息进行标准化分类、证据分级和规则化判断。
5. 使用 GPT 对重要事件进行深度理解、产业链传导分析、预期差分析和研究总结。
6. 自动生成中文投研日报、周报和标的跟踪记录。
7. 所有关键结论都可以追溯到原始数据、来源、发布时间和处理过程。

系统不是简单的新闻摘要工具，而是一个由数据采集、结构化识别、量化计算、产业研究和报告生成组成的研究流水线。

## 1.2 核心设计原则

### 原则 A：事实、判断、推测严格分离

每一条信息必须能够区分：

- FACT：来源明确、可直接验证的事实。
- INFERENCE：根据多个事实推导出的分析结论。
- RUMOR：尚未获得充分证据的市场传闻。
- UNKNOWN：目前没有足够信息判断。
- CONFLICTED：多个来源对同一事项存在冲突。

不能因为 LLM 输出了一个结论，就将其升级为事实。

### 原则 B：数字由程序计算

股票收益率、指数、报价变化、招标金额、估值、比例和统计值全部由 Python 计算。

Jev 和 GPT 不允许自行编造或修改这些数字。

### 原则 C：Jev 负责标准化判断

Jev 主要处理边界明确、输出空间有限、可以建立分类标准和测试集的任务。

典型任务：

- 新闻事件分类。
- 证据类型分类。
- 事件进展阶段分类。
- 正负面影响分类。
- 产业链环节分类。
- 风险等级分类。
- 是否存在明确证据的判断。

### 原则 D：GPT 负责复杂理解

GPT 主要处理：

- 多条新闻之间的关系。
- 事件的上下文和产业影响。
- 产业链上下游传导。
- 预期差和逻辑变化。
- 多来源冲突解释。
- 日报、周报研究结论。

### 原则 E：未知不能被填充

缺少数据时必须明确标记：

- MISSING：未采集到。
- NOT_DISCLOSED：公司或机构未披露。
- NOT_AVAILABLE：当前没有可靠公开来源。
- SUSPENDED：数据源暂停披露。
- NOT_APPLICABLE：该指标不适用。
- PENDING：尚待确认。

禁止将缺失值自动填成 0、持平、正常或否。

---

# 2. 总体系统架构

## 2.1 逻辑架构

整个系统分为八层。

### 第一层：数据源层

负责提供原始信息。

数据源分为六类：

1. 市场行情：股票、ETF、指数、债券收益率、美元指数。
2. 产业价格：800G、1.6T、HBM、DRAM 等公开报价。
3. 官方披露：公司公告、财报、业绩会、政府政策文件。
4. 招标采购：政府采购网、公共资源交易平台、中标公告。
5. 行业新闻：专业媒体、行业媒体、技术媒体。
6. 企业技术资料：产品规格书、白皮书、专利、展会资料。

优先级：

官方文件 > 公司正式披露 > 管理层公开表态 > 专业媒体 > 行业媒体 > 一般媒体 > 未经证实的市场传闻。

注意：来源优先级是证据质量的参考，不代表内容一定真实，也不代表其产业影响一定重大。

### 第二层：采集层

负责：

- 定时采集。
- 数据源适配。
- 请求失败重试。
- 原始响应保存。
- 采集时间记录。
- 来源 URL 记录。
- 文件下载和正文提取。
- 数据更新检测。

每个数据源独立实现 Adapter，不允许将不同网站的采集逻辑混在一个大型函数中。

### 第三层：数据标准化层

负责：

- 时间格式统一。
- 时区处理。
- 股票代码标准化。
- 公司名称标准化。
- 新闻正文提取。
- 重复文章识别。
- 公告与新闻关联。
- 价格单位和币种统一。
- 数据完整性检查。

### 第四层：Python 量化计算层

负责：

- 股票和 ETF 收益率。
- 指数计算。
- 市场广度。
- 价格变化。
- 估值计算。
- 招标金额汇总。
- 周度统计。
- 风险规则中的数值部分。

### 第五层：Jev 结构化判断层

负责把文本或结构化特征映射到标准标签。

任务分为：

- Choice：多分类。
- Noul：二元判断。
- Score：等级或分数判断。

所有 Jev 任务必须有明确的输入字段、候选类别、输出格式和置信度处理规则。

### 第六层：GPT 深度研究层

负责：

- 重要事件深度分析。
- 产业链传导分析。
- 多来源交叉解释。
- 预期差判断。
- 产业逻辑变化。
- 风险情景分析。
- 日报与周报文字生成。

不要求 GPT 对每一条普通新闻都进行深度分析。

### 第七层：规则与质量控制层

负责：

- 数据质量校验。
- 证据等级约束。
- 模型结果校验。
- 冲突信息检测。
- 评分标准执行。
- 报告内容检查。
- 缺失数据标记。
- 重要结论来源检查。

### 第八层：报告与展示层

输出：

- 每日投研日报。
- 每周投研周报。
- 产业事件库。
- 标的跟踪记录。
- 历史指标数据库。
- 重要风险与催化清单。

## 2.2 推荐的数据流

数据采集  
→ 原始数据保存  
→ 标准化与去重  
→ Python 指标计算  
→ Jev 结构化判断  
→ 重要事件筛选  
→ GPT 深度研究  
→ 规则校验  
→ 日报/周报生成  
→ 历史结果存储。

重要：Jev 和 GPT 不应直接修改原始数据。所有模型输出都作为独立的分析记录保存。

---

# 3. Python、Jev、GPT 的职责边界

| 工作 | Python | Jev | GPT |
|---|---|---|---|
| 行情采集 | 主责 | 不参与 | 不参与 |
| 新闻采集 | 主责 | 不参与 | 不参与 |
| 数据清洗 | 主责 | 不参与 | 不参与 |
| 新闻分类 | 辅助 | 主责 | 复杂情况复核 |
| 证据类型识别 | 辅助 | 主责 | 复杂情况复核 |
| 事件状态识别 | 辅助 | 主责 | 复杂情况复核 |
| 股票收益率 | 主责 | 不参与 | 不参与 |
| 自定义指数 | 主责 | 不参与 | 不参与 |
| 市场情绪统计 | 主责 | 可做分类 | 解释原因 |
| 风险评分 | 规则计算 | 分类辅助 | 解释和复核 |
| 产业链影响 | 数据支持 | 初步标签 | 主责 |
| 预期差分析 | 提供历史数据 | 不作为主责 | 主责 |
| 产业逻辑变化 | 提供历史记录 | 辅助分类 | 主责 |
| 报告生成 | 数据组织 | 结构化结果 | 主责 |

## 3.1 Jev 的定位

Jev 不是第二个 GPT，也不是传统的行情计算引擎。

Jev 应当成为系统中的标准化判断服务：

输入一条新闻或一个事件的结构化特征，输出固定类别、判断等级、理由标签和可供后续程序使用的结果。

Jev 任务必须遵守：

1. 分类标签固定。
2. 每个标签有清晰定义。
3. 不允许模型自行创造新类别。
4. 不确定时允许 UNKNOWN。
5. 输出必须符合 Schema。
6. 保留模型版本、任务版本和输入记录。
7. 定期使用人工标注数据评估准确率。

具体 Jev API、模型配置、Choice/Score/Noul 的调用参数，以项目实际安装版本和官方接口为准。需要封装统一的 `JevAdapter`，不允许业务代码直接依赖未经验证的模型调用细节。

## 3.2 GPT 的定位

GPT 不负责重复做所有分类工作。

只对以下内容进行深度分析：

- 重要公司公告。
- 重大订单与客户验证。
- 重大资本开支变化。
- 重大政策与出口管制。
- 产业链重要技术迭代。
- 多来源冲突信息。
- 高风险事件。
- 可能改变投资逻辑的事件。

普通新闻只需完成采集、去重、Jev 分类和基本记录。

---

# 4. 统一证据体系

这是整个系统最重要的设计之一。

不能只设置一个“可信度分数”，必须把证据来源、事件确定性、影响程度分开。

## 4.1 证据来源等级 Evidence Grade

| 等级 | 名称 | 定义 | 示例 |
|---|---|---|---|
| E1 | 官方直接证据 | 公司、政府或监管机构正式披露 | 公司公告、政府文件、正式合同 |
| E2 | 官方间接证据 | 正式公开信息，但未直接确认目标事件 | 财报指引、管理层业绩会表态 |
| E3 | 可靠媒体证据 | 有明确来源、采访或多方验证的专业报道 | 专业财经媒体、产业媒体 |
| E4 | 单一媒体或间接传闻 | 单一来源报道，缺少独立验证 | 单家媒体供应链消息 |
| E5 | 未验证信息 | 来源不清、匿名传闻、无法追溯 | 社交平台传言、无出处截图 |

注意：

- E1 表示来源类型可靠，不代表所有推论都成立。
- E5 不意味着内容必然为假，只意味着当前证据不足。
- 同一新闻被十家媒体转载，不代表有十个独立来源。
- 同一原始消息的转载、引用和改写必须建立来源关联，不能重复计数。

## 4.2 事件确定性 Event Status

证据来源等级和事件确定性必须独立保存。

| 状态 | 定义 |
|---|---|
| CONFIRMED | 事件已获得足够直接证据确认 |
| PARTIALLY_CONFIRMED | 部分事实得到确认，但关键细节仍不明确 |
| REPORTED | 有可靠媒体报道，但未获得直接确认 |
| RUMORED | 主要来自市场传闻 |
| DENIED | 有明确主体正式否认 |
| CONFLICTED | 多个可靠来源存在冲突 |
| UNKNOWN | 目前无法判断 |

例子：

某媒体报道某厂商获得 1.6T 订单：

- 证据等级：E3。
- 事件状态：REPORTED。
- 订单金额：UNKNOWN。
- 客户名称：UNKNOWN。

不能因为报道来自专业媒体，就直接把它标记成 CONFIRMED。

## 4.3 影响程度 Impact Level

| 等级 | 定义 |
|---|---|
| I0 | 没有明确产业影响 |
| I1 | 轻微影响，局部信息变化 |
| I2 | 对单一公司或细分环节有一定影响 |
| I3 | 对细分赛道有明显影响 |
| I4 | 对多个产业链环节产生重要影响 |
| I5 | 可能改变产业趋势或核心投资逻辑 |

影响程度必须由事件内容、涉及公司、金额、时间、产业链位置和历史背景共同判断。

不能把证据等级直接映射成影响程度。

例如：

- 一份正式的小额设备采购公告可能是 E1，但影响程度只有 I1。
- 一条关于重大客户验证的可靠媒体报道可能是 E3，但潜在影响程度达到 I4。

## 4.4 证据完整度 Evidence Completeness

建议增加一个独立字段：

- C0：没有有效证据。
- C1：只有单一来源。
- C2：多个来源，但来源存在关联。
- C3：多个相互独立的来源。
- C4：存在直接证据，并有其他来源交叉印证。

这个字段用于判断信息是否经过交叉验证，不用于替代 E1–E5。

## 4.5 Jev 需要承担的证据任务

Jev 至少需要完成：

1. 识别来源类型。
2. 识别是否属于官方披露。
3. 判断是否有直接证据。
4. 判断事件是否已经确认。
5. 判断是否属于传闻。
6. 判断是否存在来源冲突。
7. 识别来源是否可能为同一消息的转载。
8. 输出证据等级和证据完整度建议。

但必须注意：Jev 只能根据已提供的来源信息和文本进行分类，不能自行验证网站真实性或证明事件真实发生。

原始 URL、发布时间、发布主体、文件原文等必须由采集层提供。

---

# 5. Jev 任务体系设计

建议建立独立的 Jev Task Registry。每个任务拥有独立配置、版本、标签体系和测试集。

## 5.1 J01：新闻主题分类 Choice

目标：确定一条信息属于什么产业主题。

分类标签：

- MACRO：宏观经济。
- MONETARY：货币政策。
- GEOPOLITICS：地缘政治。
- EXPORT_CONTROL：出口管制。
- AI_CAPEX：AI 资本开支。
- OPTICAL_MODULE：光模块。
- OPTICAL_CHIP：光芯片。
- HBM：高带宽存储。
- MEMORY：存储。
- ADVANCED_PACKAGING：先进封装。
- SEMICONDUCTOR_EQUIPMENT：半导体设备。
- SEMICONDUCTOR_MATERIAL：半导体材料。
- AI_SSD：AI SSD。
- INFERENCE_COMPUTE：推理算力。
- ASIC：专用芯片。
- ROBOTICS：机器人。
- COMPANY：公司经营。
- OTHER：其他。

输出：

- primary_topic
- secondary_topics[]
- classification_confidence
- evidence_spans[]
- unknown_reason

允许一条新闻有多个次级主题，但主主题只能有一个。

## 5.2 J02：事件类型分类 Choice

分类标签：

- ORDER：订单。
- CUSTOMER_VALIDATION：客户验证。
- CUSTOMER_CHANGE：客户变化。
- CAPEX：资本开支。
- PRODUCT_RELEASE：产品发布。
- TECHNOLOGY_ITERATION：技术迭代。
- CAPACITY_EXPANSION：产能扩张。
- CAPACITY_RAMP：产能爬坡。
- TENDER：招标。
- BID_WINNING：中标。
- CONTRACT：合同。
- PRICE_CHANGE：价格变化。
- CUT_ORDER：砍单。
- DELAY：延期。
- REGULATION：政策监管。
- EXPORT_RESTRICTION：出口限制。
- FINANCIAL_RESULT：财报。
- MANAGEMENT_GUIDANCE：管理层指引。
- PATENT：专利。
- OTHER：其他。

输出：

- event_type
- secondary_event_types[]
- event_summary
- evidence_spans[]

## 5.3 J03：证据等级分类 Choice

输出：

- evidence_grade：E1–E5。
- event_status：CONFIRMED 等状态。
- evidence_completeness：C0–C4。
- source_type。
- direct_evidence：YES / NO / UNKNOWN。
- independent_source_count：只能由程序根据来源关系统计。
- classification_reason。

特别要求：

Jev 不得根据文章语气、标题中的“重磅”“独家”等营销用语提高证据等级。

## 5.4 J04：事件进展阶段 Choice

主要适用于订单、产品验证、扩产、设备导入等事件。

分类：

- ANNOUNCED：宣布。
- PLANNED：计划。
- APPROVED：审批通过。
- UNDER_CONSTRUCTION：建设中。
- EQUIPMENT_INSTALLED：设备进场或安装。
- TESTING：测试。
- CUSTOMER_VALIDATION：客户验证。
- PILOT_PRODUCTION：试产。
- MASS_PRODUCTION：量产。
- DELIVERED：交付。
- COMPLETED：完成。
- CANCELLED：取消。
- DELAYED：延期。
- UNKNOWN：未知。

需要为不同事件类型配置适用阶段，不能要求所有新闻都套用同一流程。

## 5.5 J05：影响方向 Choice

针对产业链环节分别判断：

- STRONG_POSITIVE：强正面。
- POSITIVE：正面。
- NEUTRAL：中性。
- NEGATIVE：负面。
- STRONG_NEGATIVE：强负面。
- UNKNOWN：无法判断。

输出：

- target_company。
- industry_segment。
- impact_direction。
- impact_reason。
- time_horizon：SHORT / MEDIUM / LONG。
- direct_or_indirect：DIRECT / INDIRECT。
- evidence_spans[]。

同一事件对不同产业链环节可以有不同影响方向。

## 5.6 J06：事件重要性 Score

分值 0–10。

建议评分维度：

| 维度 | 权重建议 |
|---|---:|
| 产业链影响范围 | 25% |
| 事件对供需的影响 | 25% |
| 对公司经营的影响 | 20% |
| 对未来产业趋势的影响 | 20% |
| 信息时效性 | 10% |

输出：

- importance_score。
- dimension_scores。
- score_reason。
- evidence_refs[]。

评分应允许 UNKNOWN，不得对缺少证据的维度默认打中间分。

## 5.7 J07：风险事件分类 Choice

标签：

- GEOPOLITICAL_RISK。
- EXPORT_CONTROL_RISK。
- ORDER_DECLINE_RISK。
- CUSTOMER_CONCENTRATION_RISK。
- CAPACITY_OVEREXPANSION_RISK。
- TECHNOLOGY_SUBSTITUTION_RISK。
- PRICE_DECLINE_RISK。
- LIQUIDITY_RISK。
- COMPETITION_RISK。
- POLICY_RISK。
- EXECUTION_RISK。
- OTHER。

输出：

- risk_type。
- affected_entities[]。
- affected_segments[]。
- risk_direction。
- evidence_grade。
- event_status。

## 5.8 J08：风险等级 Score

输出 0–10。

风险评分建议维度：

- 发生概率。
- 潜在影响程度。
- 影响范围。
- 持续时间。
- 可逆性。

需要将“风险发生概率”和“风险损失程度”分开保存，不能只输出一个总分。

风险评分公式由 Python 根据经确认的评分规则汇总，Jev 负责分类或给出各维度初步判断。

## 5.9 J09：事件是否存在明确证据 Noul

用于回答：

- 是否存在正式订单证据？
- 是否存在客户验证证据？
- 是否存在明确砍单证据？
- 是否存在产能投产证据？
- 是否存在正式出口管制文件？
- 是否存在正式中标公告？

输出必须包含：

- YES。
- NO。
- UNKNOWN。

不能只允许 YES / NO。没有找到证据不等于事件不存在。

## 5.10 J10：公司与产业链实体识别 Choice

识别：

- 公司名称。
- 产品名称。
- 客户名称。
- 供应商名称。
- 产业链环节。
- 关联事件。
- 关联项目。

公司别名、简称、证券代码统一交给 Python 实体映射表处理。

Jev 可以提出实体识别结果，但不能直接创建未经审核的公司主数据。

---

# 6. 每日投研日报指标定义与输出

以下指标以原始日报模板为业务基础。

## 6.1 当日核心结论

### 盘面情绪

处理方式：

- Python：计算指数收益率、样本上涨比例、中位数收益率、成交量变化。
- Jev：Choice，分类为偏多、中性、偏空。
- GPT：解释情绪变化的主要原因。

输出字段：

- market_sentiment。
- sentiment_score。
- median_return。
- advance_ratio。
- decline_ratio。
- leading_segments[]。
- lagging_segments[]。
- explanation。
- data_completeness。

### 核心驱动

处理方式：

- Jev：Choice，分类为流动性、地缘、订单、政策、财报、技术、资金面等。
- GPT：识别最重要的驱动，并解释作用路径。

输出字段：

- primary_driver。
- secondary_drivers[]。
- supporting_events[]。
- driver_confidence。

### 最大超预期点与最大利空点

GPT 主责。

输出：

- event_id。
- previous_expectation。
- actual_development。
- expectation_gap。
- affected_segments[]。
- evidence_grade。
- event_status。
- explanation。

如果没有足够证据识别预期差，必须输出“暂无可靠证据判断”，不能强行生成。

## 6.2 市场核心数据

### 纳指、NVDA、SOX、SMH

直接采集收盘价，Python 计算：

\[
R_t=(P_t/P_{t-1}-1)\times100\%
\]

输出：

- symbol。
- close。
- previous_close。
- return_1d。
- return_5d。
- trade_date。
- exchange_timezone。
- source。
- data_status。

必须区分实际收盘价、实时价格和代理指数。

### AI 算力板块情绪

Python 使用固定样本股票池计算：

- 样本中位数收益率。
- 上涨比例。
- 下跌比例。
- 平均收益率。
- 极端涨跌股票数量。

Jev Choice 输出：

- STRONG。
- NEUTRAL。
- WEAK。
- UNKNOWN。

阈值必须放入配置文件，不允许由模型临时决定。

### 美债 2Y / 10Y

直接采集。

Python 计算：

- 当前收益率。
- 日变化。
- 周变化。
- 2Y–10Y 利差。

输出必须包含数据日期和来源。注意不同市场交易日和数据发布时间。

### 美元指数

直接采集。

必须标记：

- 指数定义。
- 数据源。
- 是否为 ICE DXY。
- 是否为代理指标。

不能把 Yahoo 的美元指数代理与其他美元指数序列混为同一个指标。

### 半导体 ETF 与指数

纳入：

- 512480。
- 159995。
- SOX。
- SMH。

直接采集收盘价，Python 计算收益率。

输出：

- close。
- return_1d。
- return_5d。
- return_20d。
- trade_date。
- source。

跨市场比较时必须标记交易日期和时区，不得默认同一自然日数据完全同步。

### 光模块自定义指数

采用固定成分股、固定权重或等权规则。

等权日收益率：

\[
R_t=\frac{1}{N}\sum_{i=1}^{N}r_{i,t}
\]

指数递推：

\[
I_t=I_{t-1}(1+R_t)
\]

输出：

- index_value。
- return_1d。
- return_5d。
- return_20d。
- constituent_returns[]。
- constituent_coverage。
- index_methodology_version。

缺少成分股价格时，不允许将缺失收益率视为 0。需要根据覆盖率规则标记 COMPLETE / PARTIAL / UNAVAILABLE。

### AI 算力自定义指数

与光模块指数使用相同计算引擎，但使用独立成分股配置。

输出：

- index_value。
- return_1d。
- return_5d。
- return_20d。
- constituent_returns[]。
- weights。
- constituent_coverage。
- methodology_version。

### 北向资金

采集：

- 北向成交额。
- 沪股通成交额。
- 深股通成交额。
- 净流入/净流出披露状态。

输出：

- total_turnover。
- shanghai_turnover。
- shenzhen_turnover。
- net_flow。
- net_flow_status。

如果净流入不再披露：

- net_flow = null。
- net_flow_status = NOT_DISCLOSED。

不得利用成交额、股价或其他代理数据反推净流入。

## 6.3 产业当日真实数据

### 800G 最新报价变动

数据来源：

- 行业公开报价。
- 厂商公开资料。
- 研究机构公开摘要。

**MVP 落地（2026-12）：** `config/optical_metrics.yaml` + `optical_price_observations` 表；`OpticalQuoteCollector` / RSS / IR 原文中**仅当出现明确 ASP/报价数字**才入库；同 `(product_spec, channel, volume_bucket)` 才算变化率。无免费连续序列 → `NOT_AVAILABLE`（见 `docs/OPTICAL_METRICS_MVP_TEST_REPORT.md`）。

Python 输出：

- product_type。
- specification。
- price。
- currency。
- unit。
- quote_date。
- previous_quote。
- price_change。
- price_change_pct。
- source。
- quote_quality。

必须区分不同规格、交付条件、采购规模和报价口径。

不同供应商、不同规格的报价不能直接求平均。

### 1.6T 订单传闻/实锤

Jev：

- J02：事件分类。
- J03：证据等级。
- J04：事件进展。
- J09：是否有直接订单证据。
- J06：事件重要性。

GPT：

- 判断订单对产业链的意义。
- 分析客户、供应商和交付节奏。
- 识别信息与历史订单的关系。

输出：

- company。
- customer。
- product。
- order_status。
- order_amount。
- order_quantity。
- delivery_period。
- evidence_grade。
- event_status。
- evidence_completeness。
- unknown_fields[]。
- analysis。

没有明确披露的金额、数量和客户名称必须为 null。

### 海外大厂资本开支

跟踪：

- Microsoft。
- Amazon。
- Google。
- Meta。

直接采集：

- 财报。
- 业绩会文字稿。
- 官方资本开支指引。
- 公开投资计划。

Python 计算：

- 资本开支同比。
- 资本开支环比。
- 历史趋势。

Jev：

- CAPEX 事件分类。
- 增加/持平/减少/未明确分类。
- 资本开支用途分类。

GPT：

- 判断资本开支变化的主要原因。
- 分析训练、推理、数据中心和网络基础设施之间的关系。
- 分析光模块、HBM、服务器、AI SSD 等环节的潜在影响。

输出：

- company。
- capex_value。
- currency。
- period。
- yoy_change。
- qoq_change。
- management_guidance。
- capex_purpose。
- evidence_grade。
- analysis。

### 砍单/延期传闻

Jev：

- J02：CUT_ORDER / DELAY。
- J03：证据等级。
- J09：是否存在明确证据。
- J05：影响方向。

输出：

- affected_company。
- affected_customer。
- affected_product。
- event_type。
- event_status。
- evidence_grade。
- evidence_completeness。
- estimated_scope。
- confirmed_scope。
- source_refs[]。

没有确认的比例不能生成。媒体提及“部分订单延期”不能自动转化为“砍单比例”。

### HBM3E 价格变化

直接采集公开报价。

Python 计算：

- 最新报价。
- 前期报价。
- 价格变化。
- 环比变化。
- 同比变化（有可靠历史数据时）。

输出：

- product_spec。
- price。
- unit。
- currency。
- quote_date。
- price_change。
- price_change_pct。
- source。

### 封测稼动率

优先获取企业正式披露的数据。

如果没有直接披露：

- 不生成虚构的稼动率百分比。
- 可以分别记录产能、收入、订单、设备利用情况等可验证数据。
- GPT 可以提出趋势性推断，但必须标记为 INFERENCE。
- Jev 可以分类为利用率上升、下降、稳定或 UNKNOWN，但前提是输入中存在足够证据。

输出：

- utilization_value。
- utilization_status。
- evidence_grade。
- supporting_indicators[]。
- inference_level。
- analysis。

### 国内新产能进度

Jev：

- J02：产能扩张事件分类。
- J04：项目阶段分类。
- J03：证据等级。

Python：

- 统计项目数量。
- 汇总公开投资金额。
- 统计项目进展变化。

输出：

- company。
- project_name。
- location。
- planned_capacity。
- investment_amount。
- project_stage。
- milestone_date。
- evidence_grade。
- source_refs[]。

### 出口管制最新动态

采集：

- BIS。
- Federal Register。
- 中国商务部。
- 其他相关监管机构正式文件。

Jev：

- 政策事件分类。
- 管制类型分类。
- 涉及对象识别。
- 事件阶段识别。

GPT：

- 分析影响的产品、技术、企业和产业链。
- 判断是否为新增限制、扩大限制或执行细则。
- 分析国内替代和供应链变化。

输出：

- policy_title。
- issuing_authority。
- publish_date。
- effective_date。
- restricted_entities[]。
- restricted_products[]。
- restriction_type。
- geographic_scope。
- evidence_grade。
- impact_segments[]。
- analysis。

### 国产设备招标落地金额

直接采集中标和合同公告。

Python：

- 提取金额。
- 统一币种。
- 按公司、设备类别、地区、时间汇总。
- 去除重复公告。

Jev：

- 判断是否为招标、中标、合同签署、项目验收。
- 分类设备类型。

输出：

- purchaser。
- supplier。
- equipment_type。
- project_name。
- amount。
- currency。
- announcement_date。
- event_stage。
- evidence_grade。
- source_refs[]。

### 新凯来及同类设备行业消息

Jev：

- 识别新闻主题。
- 识别技术、产品、招聘、专利、招标、展会等事件。
- 判断证据等级。

GPT：

- 分析信息是否构成真实产业进展。
- 判断与国产替代、设备自主化的关系。
- 区分宣传性消息与实际商业化进展。

输出：

- company。
- event_type。
- product_or_technology。
- event_status。
- evidence_grade。
- impact_level。
- analysis。

### AI SSD、推理算力、主控厂商迭代

涉及：

- 寅谱。
- 瞬元。
- 英韧。
- 忆芯。
- 群联。
- 其他相关厂商。

直接采集：

- 产品官网。
- 技术白皮书。
- 规格书。
- 新闻稿。
- 专利。
- 展会资料。

Python：

- 参数归一化。
- 性能指标对比。
- 产品规格表。
- 同代产品差异计算。

Jev：

- 产品发布事件分类。
- 技术迭代类型分类。
- 产品应用场景分类。
- 商业化阶段分类。

GPT：

- 分析技术路线差异。
- 判断性能、成本、功耗、延迟、可靠性等指标的产业意义。
- 判断是否构成架构级差异，还是常规参数升级。

输出：

- company。
- product。
- generation。
- architecture。
- interface。
- capacity。
- bandwidth。
- latency。
- power。
- performance_metrics[]。
- commercial_stage。
- evidence_grade。
- comparison_result。
- analysis。

参数必须保留原始单位和来源，不能将不同测试条件下的性能数据直接比较。

## 6.4 一级组合标的跟踪

标的池由配置文件管理，不允许在代码中散落硬编码。

初始标的池按照现有模板维护：

新凯来、寅谱、算苗、东方泛芯、熹联、他山、九州一轨、华威科、晶正、珠海华芯。

每个标的每日输出：

- new_positive_signals[]。
- new_negative_signals[]。
- valuation_change。
- order_change。
- customer_change。
- capacity_change。
- technology_change。
- risk_change。
- evidence_refs[]。
- analysis。
- portfolio_status。

Jev：

- 正负面信号分类。
- 事件类型分类。
- 证据等级分类。
- 影响方向分类。
- 重要性评分。

GPT：

- 汇总重要变化。
- 判断是否改变原有投资逻辑。
- 解释变化原因。

配置状态：

- HOLD。
- WATCH。
- ADD_WATCH。
- REDUCE_WATCH。
- DEFER。

系统只能提供研究建议，不能自动执行交易。

---

# 7. 地缘风险与宏观风险评分体系

## 7.1 风险评分架构

不建议直接让 GPT 或 Jev 输出一个没有过程的 0–10 分。

采用三层：

1. Python 采集量化特征。
2. Jev 判断风险类别和各维度等级。
3. Python 根据固定评分规则计算最终分数。
4. GPT 解释评分变化。

## 7.2 海外切割风险

Jev 识别：

- 出口管制扩大。
- 实体清单增加。
- 技术限制扩大。
- 供应链断供。
- 关键设备和材料限制。

输出：

- restriction_scope。
- affected_technology。
- affected_company。
- severity_level。
- event_status。
- evidence_grade。

Python 汇总为 0–10 分。

## 7.3 美联储流动性风险

Python 指标：

- 美国 2Y 收益率变化。
- 美国 10Y 收益率变化。
- 美元指数变化。
- 利差变化。
- 可获得的流动性指标。

Jev 对政策新闻进行分类。

GPT 分析货币政策与 AI 产业估值、融资成本的关系。

## 7.4 海外砍单风险

Jev：

- 订单变化分类。
- 证据等级分类。
- 客户变化分类。
- 风险事件识别。

Python：

- 汇总已确认的订单变化金额和数量。
- 计算受影响业务占比（仅在有可靠分母时）。

GPT：

- 判断对供应商收入、产能和订单可见度的影响。

## 7.5 国内对冲政策力度

Jev：

- 识别政策主题。
- 识别政策执行阶段。
- 识别涉及行业和企业。

Python：

- 统计政策数量。
- 统计公开项目金额。
- 统计招标和合同落地金额。

GPT：

- 判断政策是否从规划进入实际执行。
- 判断对国产替代的实际作用。

注意：政策数量不能直接代表政策力度。

---

# 8. 周报系统设计

周报不是重新采集一套数据，而是复用日报数据、事件库和历史数据。

## 8.1 全局宏观数据

指标：

- 美债收益率周变动。
- 美元指数周变动。
- 美联储表态和会议要点。
- 英伟达及北美云厂商走势。
- 海外 AI 订单情绪。
- 国内算力政策落地条数。
- 地方智算招标总规模。
- 半导体大基金和国资动态。
- 国内对冲力度评分。

处理：

- Python：计算周收益率、政策数量、招标金额。
- Jev：政策、会议和资本开支分类。
- GPT：分析宏观趋势和对产业链的影响。

## 8.2 光模块与光芯片

指标：

- 800G/1.6T 周度报价变化。
- 头部厂商长协落地情况。
- 北美客户砍单/延期情况。
- 熹联、珠海华芯及行业路线迭代。
- 本周地缘风险影响。

处理：

- Python：价格周变化、可验证订单金额汇总。
- Jev：订单、长协、砍单、技术路线和证据等级。
- GPT：产业影响与供应链分析。

没有可靠分母时，不输出砍单比例。

## 8.3 HBM 与先进封测

指标：

- HBM 价格环比。
- 国内封测厂稼动率变化。
- 新产能落地进度。
- 国产替代验证节点。

处理：

- Python：报价、公开产能和项目进展汇总。
- Jev：项目阶段和验证阶段分类。
- GPT：供需变化和国产替代进度分析。

## 8.4 半导体设备

指标：

- 本周设备招标金额。
- 国产替代导入比例变化。
- 海外管制新增条款。
- 行业产能建设进度。

处理：

- Python：招标金额和项目统计。
- Jev：招标阶段、设备类型、政策分类。
- GPT：国产设备导入和供应链风险分析。

国产替代比例必须有明确分母和统计口径，不能用招标数量直接代替。

## 8.5 AI 推理与存储算力

指标：

- AI SSD 本周迭代。
- 专用 ASIC 行业进展。
- 推理算力需求变化。
- 瞬元、英韧、忆芯、群联等产品对标。

处理：

- Python：规格参数、价格和性能指标对比。
- Jev：产品迭代、商业化阶段、应用场景分类。
- GPT：架构差异、性能成本和市场空间分析。

## 8.6 机器人触觉与精密制造

指标：

- 行业订单周度变化。
- 北美生态依赖风险。
- 量产和良率最新数据。

处理：

- Python：已披露订单、产能和良率数据统计。
- Jev：订单、客户、产品验证和量产阶段分类。
- GPT：供应链依赖与产业影响分析。

未公开良率不得推断为具体百分比。

## 8.7 二级标的周度跟踪

指标：

- 涨跌幅。
- 成交量。
- 资金流向。
- 催化和利空。
- 下周支撑压力位。
- 配置评级。

处理：

- Python：价格、成交量、收益率和可获得的资金指标。
- Jev：催化和利空事件分类。
- GPT：分析走势、产业事件和估值背景。

支撑压力位如果需要自动生成，必须单独定义技术指标和算法，不能让 GPT 凭空生成价格点位。

## 8.8 一级组合优先级重排

类别：

- 现金底盘。
- 战略卡位。
- 博弈观察。
- 延后观望。

Jev：

- 识别本周正面、负面信号。
- 识别风险变化。
- 识别事件重要性。

GPT：

- 综合技术进展、订单、客户、产能、估值和风险。
- 解释优先级变化。
- 输出调整理由。

人工确认最终配置。

## 8.9 三大情景压力测试

情景：

1. 温和情景：地缘缓和。
2. 中度情景：分层切割。
3. 硬切割情景：极端脱钩。

不能只由 LLM 给出组合收益预期。

需要：

- Python 建立情景参数。
- Python 计算各标的收入、成本、估值或风险敞口变化。
- GPT 解释传导路径。
- 人工确认关键假设。

所有情景结果必须明确标记为假设推演，不是预测事实。

## 8.10 周度风险量化汇总

指标：

- 流动性风险。
- 海外订单风险。
- 国产替代进度不及预期风险。
- 一级募资冷却风险。

Jev 负责事件和风险分类，Python 负责量化规则，GPT 负责解释风险变化。

## 8.11 产业认知迭代

GPT 主责：

- 本周与上周认知变化。
- 原有逻辑是否被证实。
- 原有逻辑是否被证伪。
- 新增产业事实。
- 需要修正的假设。
- 仍待验证的问题。

输出必须关联历史报告和事件 ID，不能只生成一段没有依据的感想。

---

# 9. 固定备注池与研究假设管理

原模板中的固定备注池包括：

1. 地缘切割为分层渐进，非一键归零。
2. 未来赛道胜负：本土刚需闭环与海外收入弹性。
3. 一级配置原则：现金流底盘、重资产 IDM 稼动率、北美高依赖标的风险。
4. AI SSD 与 GPU 的关系及推理成本逻辑。
5. 设备赛道自主底座逻辑。

这些内容必须作为 `Research Thesis Registry` 管理，而不是直接写进模型提示词当作事实。

每条研究假设包含：

- thesis_id。
- thesis_title。
- thesis_statement。
- created_at。
- updated_at。
- status：ACTIVE / UNDER_REVIEW / REJECTED / CONFIRMED。
- supporting_events[]。
- opposing_events[]。
- supporting_evidence[]。
- opposing_evidence[]。
- confidence。
- owner_notes。

GPT 每周将新证据与既有假设进行比较，输出：

- CONFIRMED：得到更多证据支持。
- WEAKENED：支持程度下降。
- INVALIDATED：核心前提被证伪。
- UNCHANGED：没有明显变化。
- NEEDS_REVIEW：出现重大冲突。

不能因为研究假设写在固定备注池中，就让模型默认它一定正确。

---

# 10. 数据库设计

第一阶段建议使用 SQLite，保持 Python 单体应用架构。

核心表：

## 10.1 raw_documents

保存原始文档。

字段：

- id。
- source_id。
- source_name。
- source_url。
- title。
- published_at。
- fetched_at。
- content。
- content_hash。
- document_type。
- language。
- raw_metadata。

## 10.2 sources

数据源配置。

字段：

- source_id。
- source_name。
- source_type。
- source_url。
- reliability_tier。
- enabled。
- collection_frequency。
- parser_type。
- configuration。

## 10.3 entities

公司、产品、客户、供应商、产业链环节。

字段：

- entity_id。
- canonical_name。
- aliases。
- entity_type。
- industry_segment。
- ticker。
- status。

## 10.4 events

统一产业事件表。

字段：

- event_id。
- event_title。
- event_summary。
- event_type。
- primary_topic。
- affected_entities。
- affected_segments。
- first_seen_at。
- last_updated_at。
- event_status。
- evidence_grade。
- evidence_completeness。
- impact_level。
- impact_direction。
- importance_score。

## 10.5 event_evidence

事件证据关联表。

字段：

- id。
- event_id。
- document_id。
- evidence_role。
- evidence_grade。
- evidence_excerpt。
- source_relationship。
- created_at。

一个事件可以有多条证据。

## 10.6 jev_results

保存 Jev 每次判断。

字段：

- id。
- document_id。
- event_id。
- task_id。
- task_version。
- model_name。
- model_version。
- input_hash。
- result_json。
- confidence。
- created_at。
- validation_status。

## 10.7 gpt_analyses

保存 GPT 深度分析。

字段：

- id。
- event_id。
- analysis_type。
- prompt_version。
- model_name。
- analysis_json。
- evidence_refs。
- created_at。

## 10.8 market_data

保存行情数据。

字段：

- id。
- symbol。
- trade_date。
- close。
- previous_close。
- return_1d。
- return_5d。
- return_20d。
- currency。
- source。
- fetched_at。
- data_status。

## 10.9 index_definitions

自定义指数配置。

字段：

- index_id。
- index_name。
- methodology。
- constituents。
- weights。
- base_value。
- effective_date。
- methodology_version。

## 10.10 calculated_metrics

保存计算结果。

字段：

- id。
- metric_name。
- metric_date。
- metric_value。
- unit。
- calculation_method。
- methodology_version。
- input_refs。
- data_status。

## 10.11 reports

保存日报和周报。

字段：

- report_id。
- report_type。
- report_date。
- version。
- content_path。
- generation_status。
- created_at。

## 10.12 research_theses

保存固定研究假设。

字段：

- thesis_id。
- title。
- statement。
- status。
- confidence。
- created_at。
- updated_at。

---

# 11. 统一模型输出 Schema

所有 Jev 任务必须使用统一结构，具体字段可按任务扩展。

示例：

```json
{
  "task_id": "J03_EVIDENCE_CLASSIFICATION",
  "task_version": "1.0",
  "input_id": "DOC_000001",
  "result": {
    "evidence_grade": "E3",
    "event_status": "REPORTED",
    "evidence_completeness": "C1",
    "direct_evidence": "NO",
    "reason": "由专业媒体报道，但未找到公司正式公告",
    "evidence_spans": [
      {
        "text": "文章中描述的相关订单信息",
        "start": 120,
        "end": 145
      }
    ]
  },
  "confidence": 0.86,
  "unknown_fields": [
    "order_amount",
    "customer_name"
  ],
  "validation_status": "PENDING_REVIEW"
}
```

要求：

1. 所有枚举值必须在配置文件中定义。
2. 所有模型结果必须经过 JSON Schema 校验。
3. 无法判断时返回 UNKNOWN。
4. 数值字段没有可靠证据时返回 null。
5. 不允许将模型解释性文本作为唯一证据。
6. `confidence` 是模型对自身分类的置信程度，不是事实真实性概率。
7. 保存模型版本和任务版本，方便后续回测。

GPT 输出也必须使用结构化 JSON，尤其是事件影响分析和风险分析。

---

# 12. 数据质量与模型质量控制

## 12.1 数据质量

每个数据指标必须具备：

- 数据来源。
- 数据日期。
- 采集时间。
- 数据单位。
- 数据状态。
- 计算方法。
- 历史输入记录。

质量状态：

- COMPLETE。
- PARTIAL。
- MISSING。
- INVALID。
- NOT_DISCLOSED。
- NOT_AVAILABLE。

## 12.2 模型质量

Jev 每个任务必须建立独立测试集。

至少评估：

- Accuracy。
- Precision。
- Recall。
- F1。
- 混淆矩阵。
- UNKNOWN 识别情况。
- 不同证据等级的误判情况。

高风险类别尤其需要控制误报：

- 订单实锤。
- 客户验证。
- 砍单。
- 延期。
- 正式投产。
- 出口管制。

不能仅看总体准确率。

## 12.3 重要事件人工复核

以下情况进入人工复核队列：

- E4/E5 但重要性评分较高。
- E1/E2 与其他来源存在冲突。
- Jev 输出 UNKNOWN。
- 多个 Jev 任务之间结论矛盾。
- 重大订单、客户、产能和政策事件。
- 可能改变组合配置逻辑的事件。

---

# 13. 项目目录建议

```text
indusRadar/
├── config/
│   ├── sources.yaml
│   ├── market_symbols.yaml
│   ├── index_definitions.yaml
│   ├── company_watchlist.yaml
│   ├── industry_taxonomy.yaml
│   ├── evidence_grading.yaml
│   ├── risk_scoring.yaml
│   └── jev_tasks.yaml
│
├── data/
│   ├── raw/
│   ├── processed/
│   ├── reports/
│   └── indusradar.db
│
├── src/
│   └── indusradar/
│       ├── collectors/
│       ├── adapters/
│       ├── normalizers/
│       ├── deduplication/
│       ├── entities/
│       ├── events/
│       ├── metrics/
│       ├── indices/
│       ├── jev/
│       ├── gpt/
│       ├── rules/
│       ├── reports/
│       ├── scheduler/
│       └── database/
│
├── tests/
│   ├── collectors/
│   ├── metrics/
│   ├── indices/
│   ├── jev/
│   ├── events/
│   ├── reports/
│   └── fixtures/
│
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DATA_DICTIONARY.md
│   ├── JEV_TASK_REGISTRY.md
│   ├── EVIDENCE_GRADING.md
│   ├── METRIC_DEFINITIONS.md
│   └── IMPLEMENTATION_PLAN.md
│
└── pyproject.toml
```

---

# 14. 开发阶段与 Cursor 实施任务

不要一次性要求 Cursor 开发所有功能。建议按阶段实施，每个阶段通过测试后再进入下一阶段。

## Phase 0：检查现有项目

任务：

1. 检查现有代码、数据库和配置。
2. 检查 PR #1 的行情采集能力，优先复用。
3. 检查现有日报生成流程。
4. 检查现有数据源配置。
5. 检查是否已有光模块指数计算逻辑。
6. 检查 Jev 的实际安装方式、版本、API 和模型接口。
7. 输出当前架构与本总纲的差异。

禁止在没有检查现有代码前直接重写项目。

交付：

- CURRENT_ARCHITECTURE.md。
- IMPLEMENTATION_GAP.md。
- REUSE_PLAN.md。

## Phase 1：基础数据与量化引擎

任务：

1. 完善行情采集。
2. 建立统一市场数据表。
3. 建立数据状态。
4. 实现收益率计算。
5. 实现自定义指数计算。
6. 实现 AI 算力情绪统计。
7. 实现北向成交额采集和披露状态。
8. 建立历史数据回填能力。

验收：

- 已有行情源能够正常复用。
- 缺失数据不会被填成 0。
- 指数计算可通过独立单元测试。
- 跨市场日期和时区正确。
- 每个结果能够追溯到输入数据。

## Phase 2：新闻与公告采集

任务：

1. 建立统一新闻采集接口。
2. 建立官方公告采集接口。
3. 建立政策文件采集接口。
4. 建立招标采购采集接口。
5. 实现正文提取。
6. 实现 URL 和内容哈希去重。
7. 建立来源关系。
8. 保存原始文本。

验收：

- 每条文章有来源 URL。
- 每条文章有发布时间和采集时间。
- 重复转载可以关联到同一原始事件。
- 原文可被重新读取。

## Phase 3：Jev 判断引擎

任务：

1. 建立 JevAdapter。
2. 建立任务注册表。
3. 建立 Choice / Score / Noul 统一接口。
4. 实现 J01–J10。
5. 建立 JSON Schema 校验。
6. 建立 UNKNOWN 处理。
7. 建立模型调用日志。
8. 建立人工复核队列。
9. 建立测试集和评估脚本。

验收：

- 每个任务可单独调用。
- 每个任务有固定标签定义。
- 无法判断时返回 UNKNOWN。
- 输出格式通过 Schema。
- 能记录任务版本和模型版本。
- 模型失败不会导致整条采集流水线失败。

## Phase 4：事件库与 GPT 深度分析

任务：

1. 将新闻分类结果转成事件。
2. 将多篇新闻关联到同一事件。
3. 将证据与事件关联。
4. 生成事件摘要。
5. 对重要事件调用 GPT。
6. 输出产业链影响。
7. 输出预期差分析。
8. 输出风险解释。
9. 保存历史分析版本。

验收：

- 一个事件可以关联多篇文章。
- 同一消息的转载不会被重复统计。
- GPT 每条关键结论可以引用证据。
- 无证据时允许输出未知。
- 新证据出现后可以更新事件状态。

## Phase 5：每日投研日报

任务：

1. 完成市场核心数据模块。
2. 完成产业真实数据模块。
3. 完成一级组合跟踪。
4. 完成风险评分。
5. 完成明日催化清单。
6. 自动生成中文 Markdown 日报。
7. 支持历史日期重新生成。

验收：

- 每日数据自动更新。
- 关键数字可追溯。
- 缺失指标有明确状态。
- 模型结论与原始证据分离。
- 报告可重复生成。

## Phase 6：周报

任务：

1. 复用日报数据。
2. 生成周度价格与指数变化。
3. 汇总周度产业事件。
4. 生成细分赛道周报。
5. 更新一级组合优先级。
6. 生成情景压力测试。
7. 生成产业认知迭代。

验收：

- 周报数据可以回溯到每日记录。
- 不重复采集已有数据。
- 重要事件有历史变化记录。
- 情景推演明确标记假设。

---

# 15. 系统运行调度建议

## 每日流程

### A 股收盘后

1. 获取 A 股 ETF 和股票收盘数据。
2. 计算 A 股相关指数。
3. 更新光模块和 AI 算力自定义指数。
4. 获取北向成交额及披露状态。
5. 采集当天公告、招标和行业新闻。
6. 执行 Jev 分类。
7. 筛选重要事件。

### 美股收盘后

1. 获取纳指、NVDA、SOX、SMH 等行情。
2. 获取美债和美元指数最新可用数据。
3. 更新 AI 算力样本情绪。
4. 更新海外资本开支事件。
5. 执行 Jev 分类和必要的 GPT 深度分析。
6. 完成日报生成。

必须使用各市场自己的交易日历，不能假设 A 股与美股在同一时间完成收盘。

## 每周流程

1. 汇总最近一周日报。
2. 汇总产业事件变化。
3. 更新报价和招标数据。
4. 计算周度行情。
5. 更新研究假设。
6. 更新风险评分。
7. 生成周报。

---

# 16. 成本控制策略

系统不应该对所有文章调用 GPT。

推荐采用分级处理：

| 信息类型 | 处理方式 |
|---|---|
| 普通行情 | Python |
| 普通新闻 | Jev 分类 |
| 低重要性重复新闻 | 去重后不再调用 GPT |
| 高质量官方公告 | Jev + 必要的 GPT |
| 重大订单和客户验证 | Jev + GPT |
| 高风险政策事件 | Jev + GPT |
| 多来源冲突 | Jev + GPT |
| 重要性较高但证据不足 | 进入人工复核 |

重要性评分和证据等级应共同决定是否升级到 GPT。

例如：

- E1 + I4：优先深度分析。
- E3 + I5：优先深度分析，但明确未确认状态。
- E5 + I1：通常只存档，不做深度分析。
- E5 + I5：进入重点核查，不得直接作为事实写入报告。

---

# 17. 最终日报与周报输出规范

每个指标统一输出四部分：

1. 当前结果。
2. 数据状态。
3. 证据来源。
4. 分析解释。

建议日报采用以下结构：

```text
一、当日核心结论
- 盘面情绪
- 核心驱动
- 最大超预期点
- 最大利空点

二、市场核心数据
- 美股算力端
- A股赛道指数
- AI算力情绪
- 光模块指数
- 北向资金

三、产业当日真实数据
- 光模块
- HBM/存储
- 半导体设备/材料
- AI SSD/推理算力

四、一级组合标的跟踪
- 正面信号
- 负面信号
- 订单/客户/产能/估值变化
- 配置观察

五、地缘与宏观风险
- 海外切割
- 美联储流动性
- 海外砍单
- 国内政策对冲

六、明日重点催化与观察清单
```

每条重要事件建议采用：

```text
事件名称：
涉及公司：
产业链环节：
事件类型：
事件状态：
证据等级：
证据完整度：
影响方向：
影响程度：
事件重要性：
已确认事实：
尚未确认信息：
原始来源：
产业影响分析：
```

周报复用同一套事件和指标定义，不另建一套冲突的标签体系。

---

# 18. 最终实施要求

Cursor 开发时必须遵守：

1. 先检查现有项目，不要无条件重写。
2. 优先复用已有行情采集和指数计算。
3. 所有指标必须有数据字典。
4. 所有 Jev 任务必须有标签定义和版本号。
5. 所有 GPT 结论必须关联事件和证据。
6. 事实、推断、传闻和未知必须分开。
7. 所有计算必须有单元测试。
8. 所有模型输出必须经过 Schema 校验。
9. 不允许模型补全缺失市场数据。
10. 不允许把没有公开证据的订单、稼动率、良率、价格和客户关系写成事实。
11. 不允许把转载数量当作独立来源数量。
12. 所有报告支持历史日期重建。
13. 所有重要结论都必须可追溯。
14. 研究假设必须允许被新证据修正或证伪。
15. 模型 API 不可用时，数据采集与 Python 计算仍然可以正常运行。

**最终目标：让 Python 保证数字正确，让 Jev 保证重复判断标准化，让 GPT 提供真正有价值的产业研究，让证据系统保证所有结论可追溯。** 
加入Jev，弹出env.让我配置Jev API_key