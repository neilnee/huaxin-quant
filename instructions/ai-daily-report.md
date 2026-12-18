# 每日 AI 研读数据包（独立发布指令）

- **版本**：`huaxin_ai_daily_v1.1`（内部结构化校验口径）
- **目标**：把同日 Dashboard 已发布结论确定性汇总并完成校验，输出两份轻量 Markdown，供外部 AI（如网页版 Gemini / NotebookLM）直接索引与多日连贯研读。
- **配套脚本**：`scripts/daily_ai_report.py`、`scripts/ai_daily_markdown.py`
- **输出**：
  - `reports/ai_daily/<YYYYMM>/<YYYY-MM-DD>_market.md`（市场行情、主线、板块强度与板块资金）
  - `reports/ai_daily/<YYYYMM>/<YYYY-MM-DD>_stocks.md`（全部交易信号结论与全量 VCP 股票池状态结论）

## 一、执行方式

```bash
python3 scripts/daily_ai_report.py --date 260817
python3 scripts/daily_ai_report.py --date 2026-08-17
```

脚本必须支持指定日期、重复安全执行和原子覆盖。它只读取本地已发布数据，不联网、不调用 LLM、不运行或改写任何上游模块。

每日默认工作流在市场、资金、VCP、信号四类 Dashboard 数据包全部发布后调用本脚本，并在随后
执行的全流程完整性核验中检查同日两份 Markdown 报告存在且日期一致。独立命令继续保留，用于指定日期重建。不再向本地落盘旧版单文件大 JSON。

## 二、输入

指定日期必须同时存在以下 Dashboard 数据包：

```text
dashboard/data/<YYYYMM>/market_context_<YYMMDD>.js
dashboard/data/<YYYYMM>/capital_context_<YYMMDD>.js
dashboard/data/<YYYYMM>/vcp_context_<YYMMDD>.js
dashboard/data/<YYYYMM>/signals_context_<YYMMDD>.js
```

四个数据包的内部日期必须与请求日期一致。任一输入缺失、格式无效或日期不一致时必须失败，不得输出伪完整报告。

## 三、输出范围

固定包含：

1. `market_trend`：市场状态、持续天数、状态变化、评分、宽基、广度和已有市场解读。
2. `daily_hotspot`：已有当日主线、核心事件、板块、代表股和资讯证据。
3. `sector_strength_rankings`：申万一级、申万二级、概念、风格的当前排名表及这些排名项对应的代表股。
4. `sector_capital`：资金页汇总、阈值、候选板块及板块内代表股。
5. `vcp_structures`：VCP 页面全部当日活跃结构及详情，不受筛选或分页影响。
6. `trading_signals`：信号页面全部当日触发、次日计划及旁路证据。

交易信号在 AI 数据包中必须按交易场景绑定价格语义：

- 顶层不得保留无法判断归属的通用 `support_price`、`invalid_price`。
- 结构枢轴放入 `trade_price_semantics.structure`。
- BREAKOUT、PULLBACK、RETEST 的触发、支撑和失效价格分别保留在
  `trade_price_semantics.plans.<plan_type>`，并用 `matched_plan` 标明当前信号对应的方案。
- 这里只重组 Dashboard 已发布字段，不重新计算价格，不改变信号、计划或仓位结论。
- 每条信号增加稳定的 `record_role`、`signal_id`、`parent_structure_id`；每条 VCP 结构增加
  `structure_anchor` 和 `structure_id`。标识仅用于数据关联，不参与任何评分或交易判断。

固定排除：

- 板块历史变化矩阵、阶段轨迹和未进入当前排名表的板块详情。
- 回测、买点生命周期、投研估值、持仓、自选同步。
- HTML/CSS/JavaScript 展示属性、筛选状态、分页状态。
- 原始行情缓存、LLM prompt、推理过程、接口响应和本地绝对路径。
- 任何新增总结、判断、交易建议或二次 LLM 解读。

## 四、数据规范

- 内部汇总与校验沿用 `schema_version=huaxin_ai_daily_v1.1` 结构化口径，校验通过后由 `scripts/ai_daily_markdown.py` 确定性渲染为 UTF-8 双 Markdown 落盘（不再写出本地 JSON 副本）。本版本冻结后，新增兼容字段只升级次版本；删除字段或改变既有字段语义必须升级主版本。
- 股票代码保留为字符串；日期使用 `YYYY-MM-DD`；缺失展示值统一转为 `null`。
- 原始数字继续保持数字类型；禁止生成 `NaN` 或 `Infinity`。
- VCP 内嵌板块快照按明确字段表恢复数字和布尔类型；禁止对股票代码、日期、枚举等字符串做
  猜测式全局转换，已声明的机器字段遇到非法类型时必须失败。
- 已有 LLM 文字可以原样保留，但必须在 `field_provenance` 中标记为 `existing_llm_output`。
- 市场 LLM 文字必须附带确定性的 `llm_validation`。校验器仅比较可直接验证的结构化事实；
  冲突时输出 `WARNING`、`analysis_safe_to_use=false` 和冲突明细；通过时为 `true`，不适用时为
  `null`。校验器不改写原文，也不生成新的市场判断。
- 确定性状态、评分和指标分别标记为 `deterministic_rule` 或 `calculated_metric`。
- `content_index` 的数量必须与实际数组一致。
- `data_quality` 必须保留源模块状态、错误和降级信息；渲染为 Markdown 时必须在报告顶部明确分列三项状态（市场数据与解读校验、资金观测状态及请求预算、Quant 复权冲突拦截提示），不得以市场解读校验通过概括整份报告质量。
- Quant 的 `adjustment_warnings`（采用双外部一致因子或未解决复权冲突）须进入数据质量提示；保留原始事件及两源因子供追溯，不改变任何信号或计划。
- `YYYY-MM-DD_market.md` 必须完整呈现防误读的关键口径：
  - 市场状态区显式给出候选状态与确认状态、触发分项（`matched`）、最近 3 个交易日状态命中记录（若本地市场状态库可用），以及市场量能档位、叠加标签与“是否参与市场状态判定（否，仅观察叠加）”。
  - 板块资金表必须将“近 5 日同向日数”与“连续天数”分列，不得再使用含糊的“持续 N 天”；显式列出映射质量、主力实际数据日、近 3 日有效样本数与缺日、当日主力净流入占比与有效样本均值（分列不混写，明确区分“当日转正”与“多日转正”）；映射为 `weak/unavailable` 时明确标“映射不可用”，不引用该层大单幅度；区分系统拥挤预警（`crowded_warning` 是/否）与描述性的 60 日成交份额历史分位。
  - 申万一级、申万二级 20 日强度排名表附带确定性的日度滚动归因列（`近5日/滚出5日 RS5`），对照当日 5 日相对全 A 收益与 20 个交易日前滚出窗口的 5 日相对全 A 收益，并注明中位数不可直接相加、仅作近似归因。
- `YYYY-MM-DD_stocks.md` 必须先给带分子、分母和日期的汇总统计，再给明细表：
  - 交易信号区先汇总总数、蓄力/突破/回踩各自 `分子/分母 = 百分比`（突破单列当日新突破 `breakout_date == 报告日` 占比）以及板块通过率（`通过数/总信号 = 百分比`）；明细表须含申万一级/二级两级行业、结构锚点、信号类型、突破日、板块通过标志及原因。
  - 交易信号区后附带确定性的「近期突破生态」轻量摘要（以 `signal_type=BREAKOUT` 且 `breakout_date == 信号日` 为事件，含重新突破、收盘起算未扣费、按版本隔离）：列出当日新突破/存量延续/转回踩/跌回枢轴计数，以及近 10 个交易日事件截至当日的 T+1/T+3/T+5 守位率、正收益比、收益中位数、相对全 A 中位数、最差样本与待观察数（并标明是否跨除权）。
  - VCP 池容区必须明确写清 `展示池总数 = 活跃结构数 + 突破后跟踪数`（不可将展示池整体视作待突破结构），并将当日 Bloom 新进事件数与展示池成员变化明确区隔，不得混算或解释为资金净流入；同时附带「较昨日 VCP 生命周期迁移」紧凑摘要（按真实代码核对保留/新入/移出及关键阶段流转）与「申万一级行业结构密度」紧凑表（保留 Quant 实际扫描母体及同日行业有效样本分母）。
  - 上述日度脉搏统计均由本地权威 SQLite 只读确定性计算，零外部请求；若隔离测试环境缺少对应 SQLite，须优雅降级跳过而不阻断日报主流程。
- VCP 状态计数必须携带 `count_basis`、`mutually_exclusive` 和 `total`。Bloom 来源计数的口径是
  合并历史跟踪状态与当日 Quant 结果后的完整生命周期快照，不得与当日 `input_total`、
  `result_total` 或页面 `display_total` 直接比较。页面状态计数必须由实际输出的
  `vcp_structures.items` 重新计数，不盲信历史 Dashboard summary。
- `dictionaries.enums` 必须解释报告中用于决策分层的主要枚举，包括记录角色、信号类型、
  VCP/Bloom 阶段、来源池、观察决策、仓位状态及板块策略层级。
- 成交量不得使用全局默认单位。`dictionaries.units_by_path` 必须按路径声明：信号、Plan量能阈值、
  VCP标准/扩展收缩段的绝对成交量均为“手”，每手100股；`volume_activity`、`volume_ratio_*`、
  `volume_dry_up`、`volume_vs_*` 等为无量纲比率。
- `trading_signals.items[].trade_price_semantics` 是 AI 与下游消费交易价格的 canonical 语义层；
  `plan_inputs` 和嵌套 `formula_ref` 仅作为原始模型依据与计算溯源，发生歧义时不得覆盖 canonical 层。

## 五、验收

- 内部结构化校验全部通过后，原子写出 `YYYY-MM-DD_market.md` 与 `YYYY-MM-DD_stocks.md`，且不包含本地绝对路径。
- 市场排名仅含当前四类排名表，不含 `sector_history` 或 `sector_rank_matrix`。
- 资金候选、VCP 标的、信号数量与同日 Dashboard 数据包一致。
- 每条信号不得在顶层出现无场景归属的 `support_price`、`invalid_price`，当前方案必须能由
  `trade_price_semantics.matched_plan` 定位。
- 信号 `record_role` 必须与 `signal_kind` 一致，`signal_id` 在当日报告内唯一；存在结构锚点时，
  `parent_structure_id` 必须能关联同日 VCP `structure_id` 或 Plan 自带的结构锚点。
- VCP 内嵌板块的数字、布尔机器字段必须保持 JSON 原生类型。
- 状态计数 `total` 必须等于各状态计数之和；互斥口径必须明确标记为 `true`。
- 当全部宽基已站上 MA20 时，市场 LLM 文字若仍要求“更多宽基重回/站上 MA20”，
  `llm_validation` 必须给出冲突告警且 `analysis_safe_to_use=false`。
- `dictionaries.units_by_path` 必须覆盖报告中的全部绝对成交量字段，不得再声明“默认按股”。
- 代表股只来自当前排名板块或资金候选板块。
- 同日重复执行可以安全覆盖同一路径。

## 六、可选云端协作同步（Google Drive）

- **默认关闭**：同步属于外部协作能力，仅当本地运行实例 `.env` 显式设置 `ENABLE_GDRIVE_SYNC=true` 时，由 `scripts/daily.py` 在全流程核验后调用 `scripts/sync_gdrive.py`；也可随时独立执行。
- **凭证隔离**：脚本复用本机 `gws` CLI 与用户个人 OAuth 凭证（存于仓库外 `~/.config/gws/`）。源码、配置模板与文档不得包含任何个人 OAuth 密钥、邮箱、GCP 项目编号或个人云盘目录 ID。
- **前置权限检查**：每次同步前先检查 `gws` 可用性、本地 OAuth 凭证状态及轻量 Drive API 探活。若检测到未安装、未登录、授权过期（如 OAuth 测试模式 7 天失效）或权限不足，直接返回退出码 `2` 并给出续权提示，不执行盲传。
- **目录与幂等规则**：按 `<GDRIVE_ROOT_FOLDER>/ai_daily/<YYYYMM>/`（默认根目录 `Huaxin_Quant`，可在 `.env` 通过 `GDRIVE_ROOT_FOLDER` 覆盖）与本地 `reports/ai_daily/<YYYYMM>/` 保持完全一致，默认同步本地 `YYYY-MM-DD_market.md` 与 `YYYY-MM-DD_stocks.md` 两份文件。按文件名与 MD5 查重，内容一致跳过、变更原地更新（保留原 `fileId`）、不存在则上传；启用 `--catch-up` 时自动补齐同月缺失日报；显式传入 `--include-weekly` 时一并同步同月已生成的 `YYYY-WXX_weekly.md` 周度统计包（`daily.py` 默认不传该开关）。
- **非阻断降级**：在 `daily.py` 中，任何 `gdrive_sync` 异常均标记为 `degraded`，不得导致主流程失败或影响本地报告产物。

## 七、周度按需固定样本汇总包（`scripts/weekly_review.py`）

- **定位**：承接《司南·观潮》等周度复盘所需的跨周固定样本统计，与每日双 Markdown 分离，避免周一至周四在云端沉淀重叠半成品。
- **执行方式**：
  ```bash
  .venv/bin/python scripts/weekly_review.py --date 2026-12-18
  ```
- **输出路径**：`reports/ai_daily/<YYYYMM>/<YYYY-WXX>_weekly.md`（按 ISO 自然周编号命名；同周内重跑原子覆盖同一文件，不自动纳入 `daily.py` 每日云盘同步，按需生成与同步）。
- **数据边界**：纯只读读取本地权威库（`market_data.sqlite`、`market_regime.sqlite`、`strategy_data.sqlite`）及已发布 `market/data/market_context_<YYMMDD>.json` 与 Dashboard 上下文，零外部请求、不改写任何策略或历史旧周档。
- **固定内容**：
  1. **周内逐日核对表**：确认/候选市场状态、广度分、5日/20日成交额比、VCP 展示池拆分、信号分布、当日新突破与板块通过率。
  2. **跨周突破事件结算（D2 完整版）**：本周与前两周固定样本事件的 T+1/T+3/T+5/T+10 汇总及逐事件明细，未走完窗口标“待观察”，按策略版本隔离并标注是否跨除权。
  3. **双窗口 VCP 生命周期迁移矩阵（D3 完整版）**：严格区分“上周五→本周五”与“周一→周五”，列出代码留存/新入/移出、Bloom 新进事件与回流、完整阶段迁移矩阵、晋级率、失效率与平均停留天数。
  4. **行业结构密度、周度转化与排名归因（D4/D5 完整版）**：申万一级密度、蓄力转突破、突破后存续、剔除前三大核心股后的上涨覆盖，以及 20 日排名变化与滚入/滚出 5 日对照。
  5. **事件主线留存与强势概念重合分析（D6）**：固定事件日名单的 T+1/T+3/T+5 相对表现与核心股留存；强势概念成分重合率、前三大代表股重复率、去重独立强势股数及剔除共同核心股后的表现。
