# 模型二：量价精筛模型（自执行指令）

- **版本管理**: 由 Git 分支与提交历史管理，文件名不再携带版本号
- **最近更新**: 2026-10-06（model2_quant_v36；接入已验收V10结构评分、冻结映射与118买点结构基础换算）
- **核心目标**: 在模型一基本面候选池中，寻找 VCP 蓄力结构和可交易触发，输出可复现、可回测、可供模型三/四复用的结构化量价结果。
- **核心哲学**: 基本面先过滤烂公司，模型二只判断资金行为和价格位置。脚本负责确定性计算，LLM 只做可选解释，不参与结构阶段或交易触发判定。
- **输入**: `pool/pool_<YYMMDD>.csv`，或命令行指定 `--code/--codes`
- **输出**: 全量运行提交 Quant 快照到策略数据库，JSON 和 CSV 按需导出。单股、多股与测试默认保留各自的 JSON。
- **配套脚本**: `scripts/quant_filter.py`
- **策略配置**: `strategies/02-quant.json`

正式发布以2026-09-30为新评分切换日：当日Quant、Bloom、Signal Plan及页面使用已验收V10结果，后续日常运行沿用同一冻结参数。更早的权威快照保留原评分口径，不因本次发布重算；9月30日旧文档修订及发布前备份保留供审计。

---

## 一、执行架构

模型二必须由脚本驱动，不能依赖对话上下文逐步执行。

```text
读取输入标的
→ 拉取/读取近 200 个交易日日线
→ 计算技术指标
→ 确定性识别 VCP 结构阶段、交易触发和结构风险事实
→ 计算 structure_score 与 structure_risk_score
→ 全量模式提交策略库，单股、多股和测试模式写 JSON
→ 可选调用 LLM 解释 Top N 或指定个股
```

### CLI

```bash
python3 scripts/quant_filter.py
python3 scripts/quant_filter.py --date 260707
python3 scripts/quant_filter.py --pool pool/pool_260703.csv
python3 scripts/quant_filter.py --code 300604 --name 长川科技
python3 scripts/quant_filter.py --codes 300604,300442
python3 scripts/quant_filter.py --code 300604 --with-llm
python3 scripts/quant_filter.py --code 300604 --json
```

`--date` 用于回测或复盘指定交易日，支持 `YYMMDD` 与 `YYYY-MM-DD` 两种格式；未指定时按共享数据层的预期最近交易日运行。脚本据此读取日期对应的 Pool 和统一日线库。

按代码或测试名单运行时，显式 `--name` 优先，随后使用估值索引、策略库中截至运行日的最新 Quant 名称、截至运行日的 Pool 名称，最后使用股票代码。全量运行使用当日或显式指定的 Pool 名单及名称。

### 职责边界

| 模块 | 职责 |
|------|------|
| 共享数据层 | 日线拉取、缓存、数据源降级、标准 OHLCV 结构 |
| 策略配置 | 阈值、权重、阶段参数、风险分数、触发信号参数 |
| 脚本 | 指标计算、结构识别算法、评分执行、排序、输出 |
| LLM | 可选解释、异常复核、观察建议 |
| 模型三 | 估值锚点，判断贵便宜 |
| 模型四 | 结合估值和持仓执行交易动作 |

当前暂停 Quant 的 LLM 文字解读，不发送解释请求；`--with-llm` / `--llm-top` 仅保留命令行兼容性，传入也跳过。输出 `llm.status=skipped`、`reason=disabled`。结构识别、评分和触发判定继续由脚本执行。本文其他可选 LLM 说明作为恢复后的接口约定。

### 策略配置边界

模型二策略参数统一放在：

```text
strategies/02-quant.json
```

配置文件必须包含：

```text
strategy_version
vcp
base_rules
contraction_rules
stage_rules
risk_rules
setup_rules
scores
classification
```

策略配置只承载“可调参数”，包括：

- VCP 观察窗口、摆动点窗口、回撤幅度和天数上下限。
- 结构有效期、pivot 距离、突破后延伸/回撤失效阈值。
- 收缩递减比例、量能递减/缩量/失败阈值。
- 阶段判定所需收缩轮数、紧致结构阈值。
- `PULLBACK_BUY` / `BREAKOUT_BUY` / `RETEST_BUY` 触发信号参数。
- 结构评分、量能评分、趋势评分、位置评分和风险分数。
- 触发信号对应的模型二建议仓位文本。

策略配置不承载：

- 日线指标计算公式。
- swing high / swing low 识别算法。
- VCP 收缩轮次扫描流程。
- 文件读写、缓存和 CLI 编排。
- 模型四/Bloom 的候选池保留、换出、持仓管理和最终交易建议。

每次调整模型二策略参数时，必须同步更新本指令卡说明，并递增或修改 `strategy_version`。模型二 CSV 和 JSON 必须写入 `strategy_version`，JSON `meta` 必须写入 `strategy_file`，便于历史复盘。

---

## 二、核心模型注释

> 这一节是交易模型的注释性说明，便于人工查看。脚本实现必须以本节定义为准。

### VCP 结构观察

VCP 结构观察用于识别观察对象，不是买点。

它寻找的是：股票已经有资金认可，随后进入波动收敛、成交量下降、抛压变轻的阶段。

```text
第一段上涨或修复：资金开始参与
第一次回撤：幅度较大但趋势未坏
第二次回撤：幅度变小，成交量下降
第三次整理：波动更窄，成交量更低
```

VCP 结构观察的交易含义：

- 不是长期趴着不动。
- 不是短期情绪过热。
- 筹码正在稳定。
- 后续需要等待 `PULLBACK_BUY` 或 `RETEST_BUY`。

> **收缩幅度测量口径**（model2_quant_v8 起）：VCP 收缩的转折点与振幅都使用**收盘价 Swing**。每轮回调从收盘价局部高点到后续收盘价局部低点计算：`close_pullback_pct = (end_close - start_close) / start_close`，且必须 `end_close < start_close`。日内最高/最低价不参与收缩轮次、递减判定或收盘修复；它们只用于 Pivot、失效位和影线风险审计。这样收缩的定位与测量口径一致，排除影线造成的伪收缩。

> **最右端候选收缩**（model2_quant_v23 起）：历史区间继续使用左右各 3 个交易日确认的收盘价 Swing；当最新低点右侧不足 3 个交易日时，只要起点满足左侧 Swing High、当前低点是该段最低收盘，且幅度、持续时间等标准收缩条件成立，就先以 `PROVISIONAL` 计入当前有效轮次和实时结构阶段。输出同时区分 `confirmed_contraction_count`、`provisional_contraction_count` 与 `effective_contraction_count`，并记录 `right_confirm_days / required_right_confirm_days`。后续出现更低收盘时，候选轮次向后延伸并重算；违反收缩阈值或结构约束时移除；右侧满 3 个交易日且低点未被刷新后自动升级为 `CONFIRMED`。历史回测审计可用确认数，实时观察与阶段判断使用有效数，禁止把候选状态伪装成已确认事实。

若同一收缩段的日内振幅比收盘振幅大 8pct 以上，标记 `INTRADAY_CLOSE_DIVERGENCE`：保留收盘结构，但降低买点评分并提示人工复核。

### PULLBACK_BUY：结构内缩量回踩低吸

`PULLBACK_BUY` 是 VCP 未突破前的低吸机会，适合轻仓试探。

```text
VCP 结构已经成立
股价缩量回踩 MA20/MA60/收敛下沿
前低不破
均线不明显下行
价格没有过热
```

`PULLBACK_BUY` 买的是风险收益比。价格较低，失效位清楚，但突破尚未确认，确定性低于 `RETEST_BUY`。

强势突破后新 VCP 例外：若旧 VCP 已被确认突破消耗、当前新 VCP 的全部收缩均发生在突破后，且前序突破附加参考有效，则允许一轮收缩的 `VCP_EARLY` 进入 `PULLBACK_BUY` 判断。该例外不改变普通 `VCP_EARLY`，并必须同时满足：

- 前序突破仍处于 HOT / RETEST / CONSOLIDATING，未失败、未过期；
- 前序突破冻结结构分不低于策略门槛；
- 当前新 VCP 至少一轮有效收缩，`volume_pattern in {decreasing, drying}`；
- 当前新结构低点高于旧 Pivot 的失效线；
- 继续满足原 PULLBACK 的缩量、最近收缩低点、均线斜率和风险硬条件；位置允许使用 MA20 / MA60，或当前新收缩低点形成的收敛下沿。使用新收缩低点时必须先站上确认缓冲，计划价格区不得与该确认价冲突。

它仍属于新 VCP 的 `PULLBACK_BUY`，旧 VCP 只作为附加参考；不得改写为 `RETEST_BUY`，也不得把旧收缩轮次重新计入当前结构。

仓位建议：

```text
20%-30%
```

### BREAKOUT_BUY：VCP 枢轴突破参与

`BREAKOUT_BUY` 是 VCP 成熟后收盘有效站上 pivot 的突破参与点。

```text
VCP_MATURE / VCP_TIGHT 结构已经成立
收盘价站上 structure_pivot × 1.01
当日量能恢复，至少不低于 vol_ma20 或 vol_ma5
突破日无明显长上影或放量滞涨
距离 MA20 不过度乖离，短期没有过热
```

`BREAKOUT_BUY` 买的是启动确认，确定性低于突破后回踩确认，但能避免强势股突破后不回踩导致完全踏空。

仓位建议：

```text
40%-50%
```

### RETEST_BUY：突破后回踩确认

`RETEST_BUY` 是 VCP 突破后的确认买点。

```text
先放量突破箱体上沿/收敛上沿/近 60 日高点
随后 1-15 个交易日内缩量回踩；按快速、标准、迟到窗口分层评价
回踩不有效跌破突破位
重新站回突破位或 MA10
```

`RETEST_BUY` 买的是确定性。价格通常高于 `PULLBACK_BUY`，但突破已经发生并经过回踩验证。

仓位建议：

```text
加至 60%-80%
```

### 交易触发仓位路径

以下是模型二量价侧的示意提示，不是自动加减仓程序：模块不读取账户或真实持仓，不能推断已买入。Dashboard 另按 Signal Plan 指令中的同日环境折算 A/B 条件提示；账户分母与组合风险预算仍待完善。

```text
PULLBACK_BUY 买入 20%-30%
→ 若直接突破且触发 BREAKOUT_BUY：加至 40%-50%
→ 若突破后回踩确认：RETEST_BUY 加至 60%-80%
→ 若跌破失效位：减仓或退出
```

---

## 三、数据与缓存

全量运行分批读取候选股行情、复权并计算，逐只保留原有历史范围及数据状态，全部批次完成后统一提交策略快照。

每只股票拉取近 200 个交易日：

```text
date, open, high, low, close, volume, turnover
```

日线数据统一通过 `scripts.data.market_data_service.MarketDataService` 获取，链路为：

```text
SQLite 日线库 → 缺口检测与补数 → 通达信 TDX/mootdx → 妙想 API 备用源 → 写回 SQLite
```

统一数据服务先按 `run_date` 从 `cache/market_data/market_data.sqlite` 读取所需窗口；仅当目标日缺失或历史不足时补取。主源失败、返回空数据或未覆盖目标日时，才使用妙想 API 备用源；两者均标准化为 OHLCV 后写回数据库并记录来源。

`daily_bars` 永远保存数据源返回的原始不复权 OHLCV，不允许用复权结果覆盖。模型二读取窗口后，必须另外同步通达信 `xdxr` 公司行为记录，并只使用 `除权日 <= run_date` 的事件实时计算时点前复权价格。前复权只变换 OHLC，成交量和成交额保持原始口径；市场状态等未显式申请复权的消费者继续读取原始价格。

公司行为与核验结果分别写入 `corporate_actions`、`adjustment_verifications`，不得改写 `daily_bars`。同一股票同一 `run_date` 的通达信记录只同步一次；新发现或内容变化、且会影响当前模型窗口的事件才触发 BaoStock 核验。核验只抽取除权日前一交易日、除权日及已有时的后一交易日，比较归一化复权因子，并同时检查 BaoStock 原始收盘价与本地原始收盘价。由于不同数据源的前复权锚点可能不同，不得直接比较两端绝对前复权价。

免费源对送转与极小额现金分红的复权因子可能存在交易所舍入差异：归一化因子相对误差不超过 `1%`、原始收盘价误差不超过 `0.15%` 视为通过；超过任一阈值才记为 `CONFLICT`。阈值调整时允许根据已保存的误差重新分类，不重复请求核验源。

免费核验适配器依赖 `baostock`（项目虚拟环境执行 `.venv/bin/pip install baostock`）。登录连接须设置 10 秒网络超时；登录失败后本轮不再重复连接。依赖缺失、超时或服务暂时不可用时记录 `PENDING`，不得回写或伪造核验成功。

已记录的 `CONFLICT` 不得永久沿用：下一有效交易日运行 Quant 时，对仍参与当前窗口复权的冲突事件逐个重新请求 BaoStock 核验，不受“只核验最新变更事件”的限制。同一事件同一 `run_date` 最多重验一次，已有当日有效行情作为交易日依据；历史日期不触发晚于该日期的冲突重验。通过后更新核验结果并立即恢复该股票本轮计算；仍超差则继续拦截。重验遇到超时、缺数据等失败时保留原冲突证据和拦截状态，记录失败原因与本次运行日期，下一交易日继续重试，不得降为 `PENDING` 绕过门禁。新核验也记录运行日期；旧记录无该字段时以原核验时间的日期作为重验基线。

若同一事件已由第三源核验通过，或符合下述双外部源一致裁决，且内容哈希一致、核验运行日期不晚于当前 `run_date`，则停止该事件的 BaoStock 冲突重验及 `PENDING` 异常重试，复用有效结果；保留两源原始证据。内容变化后不跳过新事件核验；历史日期不得使用未来运行的核验记录免除重试。

第三源使用东方财富历史日线（`eastmoney_qfq`），仅在已有 BaoStock 核验事件为 `CONFLICT` 或 `PENDING`（登录、查询失败或样本缺失）时按需补查；不为无核验记录的历史事件批量取数，BaoStock 正常通过时不调用第三源。第三源获取事件附近的不复权及前复权收盘价，沿用归一化因子误差 `1%`、原始收盘价误差 `0.15%` 门槛；缺少本地应有的样本、证券不符或非有限正价格均视为查询异常，不得通过。HTTP 每次超时10秒，不盲目重试；同一事件同一运行日期最多一次补查。

两源结果按 `verification_source` 分开落库，保留 BaoStock 冲突证据；第三源通过且公司行为内容哈希一致时，该事件有效状态为通过，可恢复当轮 Quant。BaoStock 通过优先使用 BaoStock；其未通过时，第三源有效冲突仍阻断，第三源异常则沿用 BaoStock 原状态（既有冲突不得降为待核验）。第三源已通过的同内容事件复用缓存；失败/冲突下一有效交易日可重试，同日复用。公司行为内容变更后旧第三源结果失效，必须重新核验。输出保留实际核验来源列表。第三源失败不伪造成功、不覆盖原始行情；该补查是核验旁路，不改变日线主备取数链路。

2026-10-30新增双外部源一致裁决：本地计算仍为默认。仅当同一事件的 BaoStock 与东方财富均已成功返回有效样本、两者都因因子偏差超过原门槛而与本地冲突、原始价格均通过核验，才比较两个外部源的归一化事件因子。外部因子相对偏差不超过独立配置的 `max_external_factor_diff_pct=0.01`（百分比）时，采用 BaoStock 的事件因子重新从原始行情复权；保留两个原始 `CONFLICT`，有效来源另标为 `external_consensus_qfq`。外部源不一致、异常、缺样本、事件内容变更或未来核验记录均不能据此放行；继续现有冲突提示和拦截。普通核验通过路径不变，不新增公告检索或因子接口请求。完整契约见[数据参考](market-data-ref.md)。

每次使用外部一致因子必须记录股票、事件日期、本地及两源因子、采用来源和原因；未解决冲突也须记录。Quant JSON、运行摘要、daily 最终提示与进度文件保留这些非阻断提示；成功采用不单独将流水线标为失败或降级。只替换价格因子，原始行情、通达信实派权益、回测持有期现金和股份计算均不改。数据适配版本使用独立 `factor_version` 管理，不改变VCP评分与买点策略版本，不自动重写旧策略结果。

```text
NO_ACTION  当前窗口无公司行为
VERIFIED   当前窗口应用的事件均已有有效核验通过（BaoStock 或按需第三源）
PENDING    通达信事件已应用，但免费核验源暂不可用或尚待核验
PARTIAL    只核验了当前批次最新事件，窗口内仍有历史事件未核验
CONFLICT   复权因子或原始价格超出容差；该标的本轮不得进入模型计算
```

输出必须记录 `price_mode=point_in_time_qfq`、复权状态、因子版本、已应用事件数和最近除权日。复盘历史日期时不得使用该日期之后的公司行为，避免未来信息污染。

模型二必须把本次 `run_date` 传入统一数据服务。未指定 `--date` 时，`run_date` 由共享数据层按 15:00 分隔线确定：15:00 前取前一交易日，15:00 后取当日，周末回退到周五。指定 `--date` 时，数据库覆盖校验、缺口补数和回源后数据截断都以该指定交易日为准。

通达信 mootdx 是主数据源；当通达信限流、返回空数据、结构异常、异常抛出或未覆盖目标交易日时，脚本才尝试妙想 API。若本地未配置 `MX_APIKEY`，则通达信失败会直接返回取数失败。通达信数据统一写入 SQLite；模型二判定不得依赖 `turnover`。

数据库只保存原始日线和独立公司行为记录，不保存复权日线或指标列；复权价格与指标每次实时计算，避免锚点或规则变化后旧结果污染。数据库命中必须同时满足：

```text
按股票代码与 as_of_date 查询 SQLite，返回窗口不含 as_of_date 之后的行情
目标日覆盖与历史窗口长度满足数据服务要求；不足时进入补数/失败处理
```

若数据库中目标标的未覆盖运行日，脚本必须补数；若回源返回了目标交易日之后的数据，数据层必须先截断到 `<= as_of_date` 再写入，防止复盘指定日期时混入未来 K 线。

---

## 四、指标体系

### 均线与趋势

```text
MA5, MA10, MA20, MA60, MA120
MA20_slope, MA60_slope, MA120_slope
```

斜率用最近 N 日均线做线性回归，转成每日百分比。

### 波动收敛

```text
range_10 = (high_10 - low_10) / low_10 × 100
range_20
range_60
ATR14_pct
```

VCP 关注：

```text
range_10 < range_20 < range_60
ATR14_pct 处于下降或低位
最近回撤小于前一次回撤
```

### 量能

```text
vol_ma5, vol_ma20, vol_ma60
量比 = volume / vol_ma5.shift(1)
volume_dry_up = vol_ma5 / vol_ma20
volume_dry_up_60 = vol_ma10 / vol_ma60
```

### 价格位置

```text
distance_ma20
distance_ma60
distance_high_60
distance_low_60
chg_5
chg_20
chg_60
```

### 风险识别

```text
过热：短期涨幅过大、距离 MA20 过远
长上影：放量冲高回落
放量滞涨：量放大但价格不涨
趋势破坏：MA20 明显下行或跌破关键支撑
假突破：突破后跌回箱体
```

---

## 五、模型二输出契约与确定性规则

模型二只负责量价结构发现，不负责最终入池、估值过滤、持仓管理或交易风控。模型四负责将模型二输出与估值、持仓、批次和人工标记合并，形成最终跟踪和交易建议。

模型二输出分为四类：

| 字段 | 职责 |
|------|------|
| `structure_type` | 当前主要量价形态类型 |
| `structure_stage` | 形态发展阶段，只描述结构，不代表买点 |
| `setup_signal` | 当日是否触发交易形态 |
| `action_hint` | 模型二基于量价侧给出的动作提示，不考虑估值和持仓 |
| `dashboard/data/<YYYYMM>/signals_context_<YYMMDD>.js` | 只读信号发现页面数据包，展示当日触发与次日计划，不改变模型二判定；发布器 `--all` 必须覆盖已存在的完整模型二历史日期 |

### 0.1 structure_type：形态类型

| structure_type | 说明 |
|----------------|------|
| `VCP` | 波动收缩结构，包括正在形成、成熟、紧致、突破后或重建中的 VCP 相关结构 |
| `TREND` | 趋势较强但未形成标准 VCP 收缩轮次，只观察趋势 |
| `NONE` | 没有有效量价结构 |
| `DATA_ISSUE` | 行情数据不足或异常，无法判断 |

### 0.2 structure_stage：结构阶段

| structure_stage | 说明 |
|-----------------|------|
| `VCP_EARLY` | 识别到 1 轮有效收缩，VCP 刚开始形成 |
| `VCP_FORMING` | 至少 2 轮有效收缩，后一轮小于或接近前一轮 |
| `VCP_MATURE` | 至少 3 轮有效收缩，幅度整体递减 |
| `VCP_TIGHT` | VCP_MATURE 且最后一轮收缩较窄，价格接近 pivot |
| `TREND_WATCH` | 趋势强但未形成有效 VCP 收缩轮次 |
| `POST_BREAKOUT` | 历史 VCP 已明显突破并延伸，旧结构不再作为当前 VCP 观察结构 |
| `TREND_REBUILD` | 历史结构突破后深回撤，需等待重新形成 |
| `STRUCTURE_INVALID` | 结构已破坏或过期，不适合按当前结构交易 |
| `NONE` | 没有可识别结构 |
| `DATA_ISSUE` | 数据不足或异常 |

结构阶段只回答“形态发展到哪里”，不回答“今天能不能买”。例如 `VCP_TIGHT` 说明结构已经紧致、接近变盘窗口，但如果没有缩量回踩或突破后回踩确认，`setup_signal` 仍应为 `NONE`。

各阶段含义：

```text
VCP_EARLY
- 仅识别到第一轮有效收缩。
- 说明资金结构可能刚开始沉淀，但样本不足，不能证明收缩递减。
- 模型四可低优先级记录，不应作为交易依据。

VCP_FORMING
- 至少两轮有效收缩，后一轮小于或接近前一轮。
- 说明波动开始变窄，筹码可能进入整理过程。
- 进入观察池，等待第三轮收缩、量能改善或回踩触发。

VCP_MATURE
- 至少三轮有效收缩，收缩幅度整体递减。
- 说明 VCP 结构较完整，形态质量已经值得重点跟踪。
- 仍不是买点，需要等待 PULLBACK_BUY 或 RETEST_BUY。

VCP_TIGHT
- VCP_MATURE 之后，最后一轮收缩较窄，价格接近 pivot。
- 说明结构已经进入紧致区，后续容易出现突破或方向选择。
- 高优先级观察；若同时出现缩量回踩，可触发 PULLBACK_BUY。

TREND_WATCH
- 趋势较强，但没有形成标准多轮 VCP 收缩。
- 说明股票强，但不按 VCP 买点处理。
- 模型四可以观察趋势，不应直接按 VCP 交易触发处理。

POST_BREAKOUT
- 历史 VCP 已明显突破并延伸，旧结构已走完。
- 说明不适合追高，后续要么等待回踩确认，要么等待新结构。
- 模型四对未持仓标的应避免追买；对持仓标的可转入趋势止盈管理。

TREND_REBUILD
- 旧结构突破后又深回撤，或结构失效后重新整理。
- 说明旧 VCP 不再有效，需要重新形成收缩组。
- 模型四应等待重建，不应沿用旧支撑或旧 pivot 做买入依据。
```

### 0.3 setup_signal：交易触发

| setup_signal | 说明 |
|--------------|------|
| `NONE` | 没有交易触发 |
| `PULLBACK_BUY` | VCP 结构内缩量回踩买点，适合轻仓试探 |
| `BREAKOUT_BUY` | VCP 成熟后枢轴突破参与点，适合半仓参与 |
| `RETEST_BUY` | 突破后回踩确认买点，确认度高于 PULLBACK_BUY |

`setup_signal` 必须建立在 `structure_stage` 之上。它不是独立形态，而是“结构阶段 + 当日量价触发条件”的结果。
模型二使用四段式买点评分：硬条件只判断买点形态是否成立；`setup_pattern_score` 表示类型分与动作质量分之和；`setup_score` 是买点对应阶段的结构质量、类型分、动作质量和当日风险修正后的最终买点分。Signal Plan 只负责预告条件，不参与评分来源判定。

```text
setup_signal = structure_stage + trigger_conditions
setup_pattern_score = action_type_base + action_quality_score
setup_score = stage_base + setup_pattern_score + risk_adjust
setup_quality = setup_signal + setup_score
```

触发定义：

```text
NONE
- 没有出现可交易触发。
- 可能是好结构但未到买点，例如 VCP_MATURE / VCP_TIGHT 只是观察。
- 也可能是结构失效、趋势观察、数据不足。

PULLBACK_BUY
- 结构内缩量回踩买点。
- 前提阶段：VCP_FORMING / VCP_MATURE / VCP_TIGHT。
- 硬条件：回踩 MA20 / MA60 / 收敛下沿，具备基础缩量，最近收缩低点不破，MA20 斜率未明显走坏，无放量长上影，无趋势硬风险。
- 最近收缩低点的企稳确认必须使用该收缩低点日的收盘价 `end_close`：最新收盘需高于 `end_close × 1.02`。不得使用日内最低价 `low_price` 作为企稳确认锚点，避免最右端候选收缩在低点形成当天用自身下影线完成自我确认。`low_price` 继续用于盘中破位与失效价风险边界。
- 评分项：买点类型基础分、回踩位置、缩量质量、前低确认。
- 缩量确认：`volume_dry_up < 0.80`，或收缩段均量逐轮递减且当前 1-3 日量能仍处于最近收缩段低量区。单日地量只能作为确认，不得单独触发买点。
- 交易含义：低吸试探，风险收益比优先，确定性低于 RETEST_BUY。
- 模型二量价侧建议：BUY_LIGHT，参考仓位 20%-30%。

BREAKOUT_BUY
- VCP 枢轴突破参与点。
- 前提形态：当前存在有效 VCP 结构；两轮以上至少为 `VCP_FORMING`，单轮仅允许已确认且达到更严格质量门槛的 `VCP_EARLY`。
- 硬条件：按有效收缩轮次复用“突破后生命周期”中的同一分级门槛；成交量必须同时达到对应的 `vol_ma20` 与 `vol_ma5` 要求，突破日须为强收盘且无明显长上影/放量滞涨，并且无趋势硬风险。
- 单轮结构：收盘至少站上 Pivot 2%，量能至少为 MA20 的 1.30 倍且为 MA5 的 1.20 倍，结构量能须为 `drying/decreasing`，买点总分至少 65。
- 两轮及以上：收盘至少站上 Pivot 1%，量能不得低于 MA20 和 MA5，买点总分至少 55。
- 初始突破边界：最新收盘不得高于 `structure_pivot × 1.08`，否则视为突破后延伸，不再触发 `BREAKOUT_BUY`。
- 评分项：买点类型基础分、突破幅度、突破量能、K线确认。
- 交易含义：突破正在发生，可以参与但尚未经过回踩验证，确定性低于 RETEST_BUY。
- 模型二量价侧建议：BUY_BREAKOUT，参考仓位 40%-50%。

RETEST_BUY
- 突破后回踩确认买点。
- 前提形态：当前存在有效 VCP 结构，`structure_stage` 至少为 `VCP_FORMING`。
- 排除条件：`structure_valid=false`、`POST_BREAKOUT`、`TREND_REBUILD`、`TREND_WATCH`、`NONE`、`DATA_ISSUE`，以及趋势硬风险标记（`DOWNTREND`、`DEEP_FALL`）均不得触发 `RETEST_BUY`；短期过热只影响 `setup_score`。
- 硬条件：先有效突破关键位（突破日不能是放量长上影），随后缩量回踩，回踩不有效跌破突破位，最新收盘重新站回突破位或 MA10，无趋势硬风险。
- 评分项：买点类型基础分、回踩位置、回踩量能、重新确认。
- 交易含义：突破已经发生并经回踩确认，确定性高于 PULLBACK_BUY。
- 模型二量价侧建议：BUY_STANDARD；A 级参考仓位 60%-80%，B 级参考仓位 40%-50%，C 级轻仓或观察。
```

最终买点分公式：

```text
setup_score = stage_base
            + action_type_base
            + action_quality_score
            + risk_adjust
```

交易含义：结构阶段决定买点基础上限，买点类型决定天然确认度，动作质量决定当天执行质量，风险标识负责加分或降级。

模型二只判断量价触发是否成立；模型三估值是否支持、模型四是否实际给买入建议，需要在模型四中决定。

### 0.4 action_hint：量价侧动作提示

| action_hint | 说明 |
|-------------|------|
| `WATCH` | 只观察，不给买入动作 |
| `BUY_LIGHT` | 缩量回踩触发，量价侧允许轻仓试探 |
| `BUY_BREAKOUT` | 枢轴突破触发，量价侧允许半仓参与 |
| `BUY_STANDARD` | 突破回踩确认，量价侧允许标准仓位 |
| `AVOID_CHASE` | 结构已突破延伸或位置过热，不追高 |
| `WAIT_REBUILD` | 旧结构失效，等待重新形成 |
| `REJECT` | 不进入模型二有效结构 |
| `DATA_SKIP` | 数据不足，跳过 |

`action_hint` 是模型二基于量价侧的动作提示，不考虑估值锚点、当前持仓、批次成本和人工标记。

```text
WATCH
- 结构值得观察，但没有交易触发。
- 常见于 VCP_EARLY / VCP_FORMING / VCP_MATURE / VCP_TIGHT。
- 模型四可加入观察池，并根据 structure_score 排序。

BUY_LIGHT
- setup_signal=PULLBACK_BUY。
- 说明量价侧出现结构内缩量回踩，适合小仓位试探。
- 模型四仍需检查估值安全边际和账户已有仓位。

BUY_BREAKOUT
- setup_signal=BREAKOUT_BUY。
- 说明量价侧出现 VCP 枢轴突破，但尚未经过回踩确认。
- 模型四可在估值支持时给出半仓参与建议；若已持有 PULLBACK_BUY 仓位，则可考虑加至 40%-50%。

BUY_STANDARD
- setup_signal=RETEST_BUY。
- 说明量价侧出现突破后回踩确认，买点确定性更高。
- 模型四可在估值支持时给出标准仓位建议；若已持仓，则可能转化为加仓或继续持有。

AVOID_CHASE
- 结构已经突破延伸、位置过高或短期过热。
- 对未持仓标的表示不追买；对持仓标的不是卖出结论，只提示模型四转入风控/止盈观察。

WAIT_REBUILD
- 旧结构失效或深回撤，需要等待新一轮 VCP 形成。
- 模型四不应沿用旧结构买点。

REJECT
- 没有有效结构，不进入模型二有效结构输出。

DATA_SKIP
- 数据不足或异常，无法判断。
```

### 0.5 模型二与模型四边界

模型二输出的是“形态事实”和“量价侧提示”：

```text
structure_type / structure_stage / setup_signal
structure_score / structure_risk_flags / structure_risk_score
setup_pattern_score / setup_score / setup_quality / setup_reasons / setup_misses
support_price / invalid_price / breakout_level
```

模型四负责：

```text
是否进入跟踪池
是否需要估值
模型三安全边际是否足够
未持仓是否可以买
已持仓是否加仓、减仓、止损或止盈
最终报告渲染和交易建议
```

### VCP 结构过程监控

历史收缩段趋势资格（v32）：原始收缩识别完成后、结构选组之前，按每段
起点（收盘摆动高点）的收盘价与**该日起点 MA120**比较。低于 MA120 的段
作为趋势中断依据。以最后一个不合格段的结束日为分界，它及之前的所有段
不参与结构选组、枢纽、计数、扩展加分或突破判断，只保留起点在分界之后的段。
不得跳过不合格段拼接两侧结构，也不得因右侧段被排除而回选更老的结构。
后来的站回均线不能重新激活分界之前的段；尚无分界后收缩时允许没有标准 VCP。
等于均线时保留，不要求段内低点或每个交易日都在均线上，不追加斜率门槛。
已确认段与右端暂定段使用同一规则。MA120 尚未形成时沿用现有缺失兼容口径，
保留但注明未验证，不将其描述为已通过历史趋势验证。
原始 `contractions` 保留审计字段 `historical_trend_eligible`、
`historical_trend_reason`（AT_OR_ABOVE_MA120 / BELOW_MA120 / MA120_UNAVAILABLE /
BEFORE_TREND_RESET）、`historical_trend_boundary_date`（最后不合格段结束日，无则 null）、
`historical_trend_anchor_date`、`historical_trend_anchor_close`、`historical_trend_ma120`；
`contraction_group` 等有效结构字段只消费过滤后的段。当前交易日的下述基础及背景判断不变。

基础条件：

```text
有效交易日 >= 80
close > MA60 或 MA20 >= MA60
MA60_slope >= -0.03%/日
近 120 日最大回撤不超过 35%
```

趋势背景过滤器（VCP 要求上升趋势前提）：

```text
close < MA120 → 触发 BELOW_MA120 风险标记（+20 风险分）
  ├─ 收缩低点停止下移 → 结构降级（MATURE→FORMING, FORMING→EARLY），不拒绝
  └─ 收缩低点持续下移 → 硬拒绝（趋势背景不成立，不纳入 VCP）
close >= MA120 → 不受影响
```

MA120 作为长线趋势锚点，确保 VCP 整理发生在上升趋势背景下，
而非下跌趋势中的反弹或筑底。

VCP 不再使用 `range_10/range_20/range_60` 等截面指标做 `6选3` 判定。VCP 的主判定改为识别形成过程：

```text
右侧修复或上涨后
→ 出现第 1 轮收缩
→ 出现第 2 轮更小的收缩
→ 出现第 3 轮更小的收缩
→ 量能逐轮下降或最后一轮明显缩量
→ 股价靠近 pivot / 前高附近窄幅整理
```

### 1.1 收缩轮次识别

在最近 80-120 个交易日中识别收盘价局部高点和后续收盘价局部低点。一轮 contraction 定义为：

```text
从收盘价局部高点回撤到后续收盘价局部低点
回撤幅度 >= 4%
持续时间 3-45 个交易日，按包含首尾的 K 线数量计算
低点后有一定修复，不能是单边下跌未止
```

每轮 contraction 记录：

```text
start_date / end_date
start_close / end_close / close_pullback_pct（VCP 判定口径）
intraday_high / intraday_low / intraday_pullback_pct（审计口径）
high_price / low_price（兼容字段，等同于 intraday_high / intraday_low）
pullback_pct（兼容字段，等同于 close_pullback_pct）
duration_days
avg_volume
recovery_pct
confirmation_status（CONFIRMED / PROVISIONAL）
right_confirm_days / required_right_confirm_days
```

`duration_days = low_idx - high_idx + 1`，与 `avg_volume` 的取样区间一致，均包含局部高点日和局部低点日。

### 1.1.1 扩展收缩类型

标准 contraction 继续是结构骨架；已确认与最右端候选标准 contraction 都参与实时
`effective_contraction_count`（兼容字段 `contraction_count`）、收缩递减和
`VCP_EARLY / VCP_FORMING / VCP_MATURE / VCP_TIGHT` 阶段判定，历史审计使用
`confirmed_contraction_count`。模型二在标准结构之外识别两类
扩展收缩，用于评价同阶段结构的供求质量：

| 类型 | 成立条件 | 用途 |
|------|----------|------|
| `CONFIRMED_RESET_CONTRACTION` | 旧结构至少包含 2 轮近似递减的标准收缩；其突破失败日落在随后一段不超过 25% 的标准收缩内；再后出现新标准收缩，且后段振幅不超过重置段的 90%、段均量不超过 80%、低点不低于重置段低点、间隔不超过 25 日 | 确认旧 VCP 内受控洗盘后供给继续收敛，结构分 +6 |
| `TERMINAL_MICRO_CONTRACTION` | 当前标准结构之后出现 2-5 日、至少 1.5% 且小于 4% 的短回撤；段均量不超过最近标准收缩的 85%，整体 `volume_dry_up <= 0.85`，回撤后修复至少 3%，且当前位于 Pivot 的 -15% 至 +1% | 确认末端抛压衰竭，结构分 +6 |

扩展收缩必须遵守以下边界：

```text
不计入 contraction_count
不参与标准收缩递减比较
不改变 structure_stage
不能使 VCP_EARLY 获得 FORMING/MATURE 的买点权限
不能抵消风险标记、结构失效或买点硬否决
两项可叠加，structure_score 扩展加分合计最多 12 分
```

`CONFIRMED_RESET_CONTRACTION` 只有在旧结构已经达到 `VCP_FORMING` 的最低轮次和递减要求、重置段
收盘回撤不超过 25%，并由后续标准收缩完成确认后才成立；单轮回撤后的反弹失败、超过上限的深跌、
跌停或放量下跌都不是正向结构。该上限只约束扩展标签，不改变标准 contraction 的全局 35% 上限。
`TERMINAL_MICRO_CONTRACTION` 必须依附于当前有效标准 contraction group，不能凭普通小幅
震荡独立建立 VCP。两类扩展段仅在当前标的已经通过趋势基础并形成有效 VCP 阶段时输出和加分；
`NONE / TREND_WATCH / POST_BREAKOUT / TREND_REBUILD / STRUCTURE_INVALID` 均不得获得扩展分；进入任一
`POST_BREAKOUT_*` 生命周期后不再重复计算当前扩展分，突破买点仍使用突破前一日冻结的结构分。

输出保留 `contraction_extension_tags`、`contraction_extension_score` 和 `contraction_extensions`，用于逐段
审计识别类型、时间、振幅、量能比例、旧结构轮次和确认关系。

### 1.2 收缩递减

核心条件：

```text
abs(C2.pullback) <= abs(C1.pullback) * 0.90   # 明显递减
abs(C3.pullback) <= abs(C2.pullback) * 0.90
```

允许轻微容差：

```text
abs(Cn.pullback) <= abs(Cn-1.pullback) * 1.05
```

满足容差但未明显递减时，不剔除，但降低阶段和评分。

### 1.3 当前有效性

模型二只识别**当前正在形成**的 VCP，不追认已经走完或已经被大幅突破的历史结构。收缩轮次必须组成一个当前有效的 contraction group。

当前 VCP 结构组不能机械取最近三轮 contraction。脚本必须枚举最近候选组，并优先选择更符合当前主结构的 group：

```text
收缩幅度递减或接近递减
量能逐轮下降或近期 drying
当前价格接近 structure_pivot
最后一轮收缩距离当前更近
组内轮次足够，但早期噪声回调不得污染主收缩序列
```

收缩先按时间切分为独立 cluster：相邻两段之间超过 **25 个交易日**，即视为新的底部结构。当前 VCP 只从最新 cluster 选择，组内首尾跨度最多 **60 个交易日**。旧 cluster 仍保留在 `contractions` 供审计，但不得参与当前 `contraction_group` 的轮次、递减判定、阶段和买点评分。

### 突破后生命周期

原 VCP 的正式 `price_breakout` 必须在最后一轮收缩后同时满足按有效收缩轮次分级的价格、量能和 K 线质量门槛。普通价格越过 Pivot 但未达到对应质量门槛时，继续保持原 `PRE_BREAKOUT` 结构，不消费 contraction group，也不启动突破后失败或过期生命周期。

- **一轮有效收缩**：该轮必须为 `CONFIRMED`，收盘站上 `structure_pivot × 1.02`，成交量同时不低于 `vol_ma20 × 1.30` 与 `vol_ma5 × 1.20`，结构量能为 `drying/decreasing`，且突破日为强收盘、无明显长上影。高质量单轮允许形成正式突破，但 `BREAKOUT_BUY` 总分门槛提高到 65。
- **两轮及以上有效收缩**：最右端实时候选可以为 `PROVISIONAL`，收盘站上 `structure_pivot × 1.01`，成交量必须同时不低于 `vol_ma20` 与 `vol_ma5`，且突破日收盘质量合格、无明显长上影。`BREAKOUT_BUY` 总分门槛保持 55。

突破质量判定必须由结构生命周期、突破消费边界和 `BREAKOUT_BUY` 复用同一实现。不得出现生命周期已认定突破、买点层却因同日量价质量不足而否定突破的双重口径。正式突破后的失败线、最大回撤、回踩窗口和不可逆规则保持不变。

突破生命周期必须同时冻结 `structure_breakout_score`：使用突破日前最后一个交易日可见数据，对本次突破所对应的原 VCP 按既有 `structure_score` 规则评分。该值与 BREAKOUT/RETEST 的 `setup_structure_score` 使用同一突破前时间锚点；突破后不得随当日重新扫描出的结构阶段、位置或量能变化而改写。若历史数据无法重建该锚点则留空，不得用当日 `structure_score` 冒充。

| post_breakout_state | 含义 | 买点权限 |
|---|---|---|
| `PRE_BREAKOUT` | 尚未发生价格突破 | PULLBACK / BREAKOUT |
| `POST_BREAKOUT_HOT` | 突破后快速上冲 | 不追高 |
| `POST_BREAKOUT_RETEST` | 突破后 15 日内受控回踩 Pivot | 仅 RETEST |
| `POST_BREAKOUT_CONSOLIDATING` | 突破后 16-20 日仍未深度失守 | 观察新 base，不沿用旧买点 |
| `POST_BREAKOUT_FAILED` | 突破后任一收盘跌破 Pivot × 0.97，或任一时点突破后回撤过深 | WAIT_REBUILD |
| `POST_BREAKOUT_EXPIRED` | 突破后超过 20 日，旧买点窗口结束 | WAIT_REBUILD |

硬边界：一旦进入任何 `POST_BREAKOUT_*` 状态，原 `contraction_group` 永久禁止 `PULLBACK_BUY` 与重复 `BREAKOUT_BUY`。`POST_BREAKOUT_FAILED` 由突破日至当前日的完整路径判定，不是当日状态：命中任一失效事件后不可因后续反弹恢复为 `RETEST` 或重新成为 `VCP_FORMING`。当状态失败或过期后，旧结构仅保留审计；之后必须从失效日后开始形成新的 contraction group，才能重新产生 PULLBACK / BREAKOUT。

候选组还必须遵守突破消耗边界：若候选组的前缀已经在后一轮收缩开始前按上述分级门槛确认正式 `price_breakout`，该前缀已被突破消耗，候选组不得再把突破后的收缩拼回旧 VCP。一轮高质量收缩也允许形成消费边界；未达到质量门槛的普通 Pivot 越界不得切断前后收缩。

“质量合格的价格突破边界”不自动等于“有效 VCP 突破”。消费边界首先必须通过同一分轮次质量门槛；即使旧组趋势资格不足，质量合格的边界仍可切断前后收缩，避免后验行情把下降趋势中的旧波动拼入新 VCP。只有再使用突破日前最后一个交易日的数据重跑完整 VCP 判定，满足 `has_structure=true`、当前有效组与产生 Pivot 的组一致，才允许进入有效 VCP 的突破后生命周期、附加分或专用回踩计划。两轮及以上要求突破前阶段至少为 `VCP_FORMING`；一轮只允许 `CONFIRMED` 的高质量 `VCP_EARLY`。不得使用突破日之后的数据反向改善前序结构资格。

模型二另外运行不授予买点权限的右侧重建发现旁路。该旁路的失败边界必须遵守同一资格：只有突破前已通过上述完整 VCP 判定的旧组，才有资格约束旁路的新结构选组；枚举候选组时产生的单轮收缩、趋势观察组、被拒绝组或其他未取得有效 VCP 突破资格的组合，不得误伤无关的新结构。正式交易主路径继续保留原有保守失败边界，避免规则升级直接恢复旧组或新增买点。

有效旧 VCP 的失败仍然不可逆，永久关闭该旧组、旧 Pivot 及跨越失败边界混用旧收缩的候选组。发现旁路可以独立识别失败后或无资格旧组之外的新收缩，但统一输出 `TREND_REBUILD / WAIT_REBUILD`；不得因为旁路发现新结构而恢复旧结构或新结构的 PULLBACK、BREAKOUT、RETEST 权限。只有正式交易主路径按原规则确认标准新 VCP 后，才恢复正常买点评价。

发现旁路不得参与任何历史评分锚点重建。突破前 VCP 资格、`setup_structure_score` 与冻结的 `structure_breakout_score` 必须关闭该旁路后按正式交易主路径重算，避免研究标签反向改写旧结构质量或影响突破后跟踪排序。

### 失败后的低量重建观察

有效旧 VCP 失败后，或不具备有效 VCP 资格但此前存在明确放量启动时，若右侧尚不足以形成标准 VCP、但已经出现低量稳定平台，模型二应输出研究级重建观察，不得只展示旧结构失败或普通风险排除：

```text
structure_stage = TREND_REBUILD
setup_signal = NONE
action_hint = WAIT_REBUILD
prior_breakout_context_tag = 放量启动后低量重建
```

观察来源必须二选一：有效旧 VCP 的失败生命周期；或最近回看窗口内至少上涨规定幅度、峰值量达到此前基准均量倍数的独立放量启动。若已经识别到右侧候选收缩，其量能必须为 `drying/decreasing`，`mixed/failed` 不得仅凭放宽后的候选组进入重建观察。若尚无候选收缩，则必须同时满足：启动或失败后至少经过配置要求的连续交易日；最近窗口收盘振幅受控、当前收盘相对启动后最低收盘已有最小企稳幅度；最近窗口均量相对启动峰值量显著下降；当前价相对启动后最高收盘的回撤未超过上限；启动后的最低收盘已经经过足够交易日确认。该状态只扩大研究可见性，不形成正式 contraction group，不计入结构分加分，不生成任何买点或买点计划。达到标准新 VCP 门槛后，自动退出该观察状态并按新结构正常评价。

通过上述资格后，突破后的收缩从新结构重新计数；旧 VCP 继续按原 Pivot 负责 `RETEST_BUY`，新 VCP 独立负责后续 `PULLBACK_BUY` / `BREAKOUT_BUY`，两条路径不得混用收缩轮次。

若当前新 VCP 形成于一轮仍未失败的强势突破整理中，输出前序突破附加参考：

- `prior_breakout_bonus_score`：前序 VCP 突破日前冻结的 `structure_score`；仅展示，不累加进当前 `structure_score`，也不参与阶段或买点硬条件。
- `prior_breakout_bonus_reasons`：附加参考成立原因，至少说明前序突破日期、原 Pivot 和“突破后强势整理形成新 VCP”。
- `prior_breakout_context_tag`：有效前序 VCP 突破固定为“之前已有突破并强势整理”；若仅命中下述放量启动上下文则使用“放量启动后强势整理”，供页面按需展示。

前序突破必须来自至少两轮有效收缩，发生在当前新 VCP 第一轮开始前，且截至当前仍处于 `POST_BREAKOUT_HOT`、`POST_BREAKOUT_RETEST` 或 `POST_BREAKOUT_CONSOLIDATING`。失败、过期、无法重建突破前结构分或当前结构仍混用旧收缩时，均不得生成附加参考。

若旧组不具备有效 VCP 突破资格，但当前有效 VCP 之前出现明确的放量启动，随后保持小幅回撤、显著缩量并形成当前收缩，则复用既有附加信息字段输出 `prior_breakout_context_tag=放量启动后强势整理`。该标签只提高机会辨识度：`prior_breakout_bonus_score` 必须为空，不得恢复旧结构分，不得进入旧 Pivot 的 `RETEST_BUY` 或强势突破后单轮 VCP 专用 `PULLBACK_BUY`。

放量启动上下文使用当前 VCP 第一轮起点之前的既有量价数据判定：近 10 个交易日从最低收盘到峰值收盘至少上涨 12%，峰值成交量至少为此前 20 日均量的 1.5 倍；峰值位于当前收缩起点附近，当前收盘较启动后最高价回撤不超过 12%，当前成交量较启动峰值至少缩减 45%，当前收缩的收盘回撤不超过 12%，且量能状态为 `drying/decreasing`。所有条件均只用于附加说明，不改变当前结构阶段、结构分和买点权限。

#### 推进证据与正式评分

原收缩组确定后输出`impulse_evidence`。正式V10按60条主窗、放量资格及同峰70%覆盖选择推进，按活动阶段计算Q/R/F并参与结构评分；不改变标准收缩识别、选组、阶段或原强启动上下文标签。无原组不另造结构，无合格推进贡献0；必要数据不完整则阻断该标的评分及买点。

锚点仅使用各阶段首轮起点及以前的数据；耗尽/重建须遵守原右侧确认时间，固定同阶段B/H、不混用旧轮次或未来行情。成交量按整日收盘方向分类，不解释为买卖资金流；一字上涨日保留价格推进，按既定规则剔除量能样本。算法与正式映射见[正式评分参考](02-quant-score-ref.md)，基础字段与阶段时间语义见[推进证据参考](02-quant-impulse-ref.md)。权威JSON/SQLite及CSV保存证据，旧记录不回填。

#### 推进评分隔离研究与旧报告

隔离入口仍为`scripts/audit_impulse_score.py`、研究配置仍为`02-quant-trial.json`；它显式关闭模块内正式评分后重放研究参数，避免V10重复计算/重复归一。正式运行只加载独立的生产参数文件，两者共用纯计算算法，输出用途与版本分别声明。

历史v35与研究版本的规则、全量标定和比较方法见[试算参考](02-quant-score-trial-ref.md)，旧报告保留原版本。源码/参数指纹已变化时不得绕过校验复用旧基线；恢复旧正式策略比较必须使用原冻结源码。研究输出只写新目录，不覆盖权威策略记录，不按后续收益或恢复提示数量调参。

隔离验证使用原日权威Quant组与本地点时前复权行情，输出至单独目录；需核对有序锚点、前后时间边界、平台停留、下跌日峰量、深回吐后恢复和各窗口差异，并比较原字段。不得以新字段改变原日记录。

相邻收缩轮次允许轻微扩张，但明显扩张会打断旧 VCP 组，后一轮应视为新结构的起点：

```text
abs(Cn.pullback) > abs(Cn-1.pullback) * 1.50
且 abs(Cn.pullback) - abs(Cn-1.pullback) >= 5pct
```

交易含义：VCP 的核心是波动和抛压逐步收敛。若窄幅整理后突然出现大一级别回撤，说明旧收敛结构被破坏，不能为了凑满三段而把它和前面的窄收缩归为同一组。小幅扩张只降低结构质量，不直接重置。

对每个候选 contraction group 计算：

```text
structure_pivot = group 内 high_price 最大值
market_pivot = 最近 60 日高点
structure_age_days = 当前交易日距离最后一轮 contraction end 的交易日数
post_structure_gain = 最后一轮低点后最高价 / structure_pivot - 1
post_structure_drawdown = 当前价 / 最后一轮低点后最高价 - 1
```

当前有效性规则：

```text
structure_age_days <= 45
当前价距离 structure_pivot 不低于 -18%
market_pivot <= structure_pivot * 1.10
post_structure_gain <= 25%
post_structure_drawdown >= -18%
```

若不满足，说明该结构已经过期、已经突破完成，或突破后又进入重建阶段，不再作为当前 VCP 观察结构。

### 1.3.1 突破前旧组破位（保守失效守卫）

为避免历史上收缩较漂亮、但随后已被破坏的旧组继续被选为当前 VCP，脚本对所有候选组增加以下保守否决条件；突破后组仍同时受突破后硬失效规则约束：

```text
最后一轮收缩结束后的 30 个交易日内：
连续至少 2 个交易日收盘 < 最后一轮收缩低点 × 0.97
且该窗口内至少一个收盘 < 最后一轮收缩低点 × 0.92
```

上述条件必须同时满足。它不因单日盘中下影、轻微收盘跌破或正常回踩而失效；命中后标记 `post_group_support_break`，旧组不得再用于阶段、评分或买点，需从破位后的新低开始重建收缩组。阈值由 `strategies/02-quant.json` 的 `vcp.post_group_reset` 统一配置。

若旧组失效后脚本改选其他候选，而该候选本身未形成有效 VCP 阶段，则不得仅因 `POST_BREAKOUT_RETEST` 生命周期被抬升为 `WATCH`，应保持 `REJECT`。该保护只阻止“否决旧组后意外放宽”，不改变破位后正常形成的早期/形成中 VCP，亦不改变既有的突破后状态管理。

失效原因：

| invalid_reason | 说明 |
|----------------|------|
| structure_too_old | 最后一轮收缩距当前太久 |
| far_below_structure_pivot | 当前价距离结构 pivot 过远 |
| post_structure_extended | 结构后涨幅过大，旧 VCP 已完成 |
| post_structure_drawdown | 突破后曾出现硬失效或结构后再度深回撤，需要重新形成 |
| post_group_support_break | 旧组随后出现连续且深度收盘跌破最后收缩低点 |

### 1.3.2 短期深跌隔离与趋势重建

标准 contraction 保留原始扫描和审计口径；在当前 VCP 选组前，脚本独立扫描完整价格路径中的
`DESTRUCTIVE_RESET`。只有以下条件同时满足才建立深跌边界：

```text
主要收盘高点至低点不超过 15 个交易日
主要高点至低点的收盘跌幅至少 30%
低点收盘 < 高点前 20 日最低收盘 × 0.97
低点收盘低于当日 MA60
```

主要高点必须取深跌窗口内的最高收盘，不得使用 contraction 自身较晚的局部反弹高点。命中后以低点日
建立 `reset_boundary_idx`。只有深跌区间确实覆盖至少一段原始 contraction、原策略选出的当前组至少有
2 轮近似递减收缩且仍处于 `PRE_BREAKOUT`、当前组起点不晚于低点后 25 个交易日，并且当前价未跌破
MA120时，隔离层才介入当前结构；与当前组无关的历史深跌、只有一轮的 `VCP_EARLY` 或已进入突破后
生命周期的结构保持原路径。激活后按位置标记原始收缩：

| 标记 | 处理 |
|------|------|
| `PRE_RESET` | 仅保留历史审计，不参与当前 VCP 选组 |
| `OVERLAPS_DESTRUCTIVE_RESET` | 横跨深跌边界，禁止计入 VCP 轮次、阶段、Pivot 和评分 |
| `POST_RESET_REBUILD` | 位于低点之后，仅作为重建候选；重建门槛完成前不得计入正式轮次 |
| `POST_RESET_ELIGIBLE` | 重建门槛完成后，可按原规则参与新的 VCP 选组 |

趋势重建门槛必须同时满足：低点后至少 5 个交易日、MA20 不低于 MA60、MA60 十日斜率不低于 0，且
最近至少 3 个交易日连续收盘高于各自 MA60。门槛未完成时固定输出 `TREND_REBUILD`，正式
`contraction_count / effective_contraction_count` 为 0，不得输出扩展收缩或任何买点；低点后的候选段通过
`rebuild_contraction_count / rebuild_contraction_group` 保留审计。门槛完成后，只从低点之后重新计数，
深跌前及横跨深跌的段永久不得复用。

该隔离层不修改 Swing、标准 contraction 的 4%-35% 全局口径、正常 VCP 的阶段和评分规则；未命中
`DESTRUCTIVE_RESET` 的标的必须保持原结果不变。参数由 `vcp.destructive_reset` 统一配置。

### 1.4 量能确认

量能作为质量分，不作为唯一硬门槛：

```text
C2.avg_volume < C1.avg_volume
C3.avg_volume < C2.avg_volume
最后一轮 volume_dry_up < 0.85
vol_ma20 < vol_ma60
```

量能状态：

| volume_pattern | 说明 |
|----------------|------|
| decreasing | contraction 期间均量逐轮下降 |
| drying | 最后一轮或近期明显缩量 |
| mixed | 量能不稳定 |
| failed | 回撤放量，质量差 |

### 1.5 VCP 结构成熟度

| structure_stage | 说明 |
|-----------------|------|
| VCP_EARLY | 识别到 1 轮有效收缩，VCP 刚开始形成 |
| VCP_FORMING | 至少 2 轮收缩，后一轮小于或接近前一轮 |
| VCP_MATURE | 至少 3 轮收缩，幅度明显递减 |
| VCP_TIGHT | VCP_MATURE 且最后一轮收缩较窄，价格接近 pivot |
| TREND_WATCH | 趋势强但未形成有效收缩轮次，不归入 VCP |
| POST_BREAKOUT | 历史 VCP 已明显突破，不再作为当前 VCP 观察结构 |
| TREND_REBUILD | 历史结构突破后深回撤，需要重新形成 |

### PULLBACK_BUY：结构内缩量回踩

必须先有 `VCP_FORMING`、`VCP_MATURE` 或 `VCP_TIGHT`。普通 `VCP_EARLY` 只观察；仅满足“强势突破后新 VCP”专用门槛时允许进入 `PULLBACK_BUY` 判断。

且 `post_breakout_state = PRE_BREAKOUT`。已经突破的旧 VCP 即使价格回到 MA20 或旧 Pivot 附近，也不得重新触发 PULLBACK。

```text
volume_dry_up < 0.80
或：收缩段 avg_volume 逐轮下降，且最近 1-3 日均量 <= 最近收缩段 avg_volume × 1.10
distance_ma20 在 [-4%, +3%]，或 distance_ma60 在 [-5%, +5%]
close > 最近一轮 contraction end_close × 1.02
MA20_slope >= -0.03%/日
无放量长阴
setup_score >= 55
```

### BREAKOUT_BUY：VCP 枢轴突破

默认必须先有 `VCP_FORMING`、`VCP_MATURE` 或 `VCP_TIGHT`。只有单轮已确认且通过上述更高突破质量门槛的 `VCP_EARLY`，才允许触发 `BREAKOUT_BUY`。

且 `post_breakout_state = PRE_BREAKOUT`；已发生价格突破的原结构不允许重复触发 BREAKOUT。

```text
structure_valid = true
close > structure_pivot × 1.01
close <= structure_pivot × 1.08
两轮及以上：当日成交量同时 >= vol_ma20 × 1.0 与 vol_ma5 × 1.0
单轮已确认：close > pivot × 1.02，且成交量同时 >= vol_ma20 × 1.30 与 vol_ma5 × 1.20
无明显长上影
无放量滞涨
无 DOWNTREND / DEEP_FALL
setup_score >= 55
```

且 `post_breakout_state = POST_BREAKOUT_RETEST`。RETEST 统一使用结构层记录的原 Pivot、突破日和突破后天数，不再另行从 60 日高点扫描一个可能与当前 VCP 无关的突破。

### RETEST_BUY：突破后回踩确认

突破识别：

```text
breakout_level = 最近 60 日箱体上沿/突破前高
突破日收盘价 > breakout_level × 1.01
突破日成交量 > vol_ma20 × 1.0
突破日无明显长上影
```

回踩确认：

```text
突破日当天不属于回踩；突破后 1-15 个交易日内按统一时间窗判断
回踩低点在 breakout_level × 0.97 至 breakout_level × 1.005 区间内
回踩期缩量
最新收盘重新站回 breakout_level 或 MA10
setup_score >= 55
```

时间窗口不设置额外的最少等待日数，只排除突破当天；最大允许天数为硬边界：

| `setup_timing` | 突破后交易日 | 处理 |
|---|---:|---|
| `FAST` | 1-2 日 | 允许触发，仅标记快速回踩，不限制 `setup_quality` |
| `STANDARD` | 3-10 日 | 标准回踩窗口，不增加时间质量上限 |
| `LATE` | 11-15 日 | 允许触发，但因旧突破确认衰减，`setup_quality` 最高为 C |
| `OUTSIDE` | 0 日或超过 15 日 | 不触发 `RETEST_BUY` |

`FAST` 不因确认时间短而降级：价格位置、缩量、重新确认、突破质量和突破前 VCP 质量已经共同评价买点，满足高质量条件时可以达到 A。`LATE` 的时间上限与结构量能上限共同生效，取更弱者，例如 `LATE + mixed` 最高 C。只要仍处于允许窗口且每日量价条件成立，`RETEST_BUY` 可以连续出现；这是当日机会提示，不读取持仓、不推断加仓，也不等同于实际交易动作。

### RETEST 的结构量能准入与卖压阻断

RETEST 必须同时确认“当前回踩缩量”和“VCP 各收缩段没有明显供给扩张”：

| structure volume_pattern | 处理 |
|---|---|
| `decreasing` / `drying` | 保持原 RETEST 评分 |
| `mixed` | RETEST 可触发，但最高质量为 B |
| `failed` | 禁止 RETEST，输出 `WAIT_REBUILD` |

最新确认日还会检查 `FAILED_RETEST_SELLING`。仅对已满足其他 RETEST 前提的标的，当以下条件同时成立时硬阻断 RETEST：

```text
close < open
当日跌幅达到 max(板块阈值, min(ATR14_pct × 2, 涨跌停幅度 × 75%))
当日量 >= 前 5 日均量 × 1.20（前 5 日不含当天）
且当日量 >= 突破日量 × 0.80，或 >= 突破后前 5 日均量 × 1.35
```

板块基础跌幅阈值：主板 7%、创业板/科创板 10%、北交所 15%。该信号是 `setup_risk_flags`，只否决 `RETEST_BUY`，不改变 VCP 结构、PULLBACK_BUY 或 BREAKOUT_BUY 的规则。

---

## 六、评分与风险事实

### 6.0 setup_score 买点评分

买点评分公式：

```text
setup_score = setup_structure_base
            + action_type_base
            + action_quality_score
            + risk_adjust
```

结构基础分：

```text
setup_structure_base = clamp(round(setup_structure_score / 118 × 100 × 0.60), 0, 60)
```

`setup_structure_score` 不固定读取触发日的当前结构，而按买点生命周期选择时间锚点：

| setup_signal | 结构评分锚点 |
|--------------|--------------|
| `PULLBACK_BUY` | 当日仍未突破的当前 VCP |
| `BREAKOUT_BUY` | 突破日之前最后一个交易日的 VCP |
| `RETEST_BUY` | 原突破日之前最后一个交易日的 VCP |

突破行为会自然改变位置、缩量和阶段指标，因此突破日及突破后的当前 `structure_score` 只继续描述“今天看到的结构状态”，不得用于反向降低原 VCP 的突破或回踩买点质量。输出必须保留 `setup_structure_score`、`setup_structure_anchor_date`、`setup_action_score` 和评分组件，供回测与 Dashboard 审计。旧数据或独立单元调用无法构造评分锚点时，才允许按 `stage_base` 兼容回退。

买点类型基础分：

| setup_signal | action_type_base |
|--------------|------------------|
| `PULLBACK_BUY` | 6 |
| `BREAKOUT_BUY` | 10 |
| `RETEST_BUY` | 15 |

动作质量分为 0-15 分，三类买点分别评分。`PULLBACK_BUY` 和 `BREAKOUT_BUY` 直接使用当日动作质量；`RETEST_BUY` 使用：

```text
action_quality_score = round(突破动作质量 × 0.40 + 回踩动作质量 × 0.60)
```

这样回踩质量同时验证原 VCP、突破动作和回踩确认，但不额外扩张总分上限。

`PULLBACK_BUY`：

| 维度 | 分数 |
|------|------|
| 位置质量 | `distance_ma20 ∈ [0%, +2%]` 得 5；`[-3%, 0%)` 或 `(+2%, +3%]` 得 2；只靠近 MA60 得 2；其他 0 |
| 量能质量 | `volume_dry_up < 0.80` 得 5；收缩段低量确认得 4；`volume_dry_up < 0.90` 得 2；其他 0 |
| 确认质量 | `close > last_low * 1.05` 且 `MA20_slope >= 0` 得 5；`close > last_low * 1.02` 且 `MA20_slope >= -0.03` 得 2；其他 0 |

`BREAKOUT_BUY`：

| 维度 | 分数 |
|------|------|
| 突破幅度 | `close / pivot ∈ [1.02, 1.05]` 得 5；`[1.01, 1.02)` 或 `(1.05, 1.08]` 得 2；其他 0 |
| 量能质量 | `volume > vol_ma20 * 1.5` 得 5；`> 1.2` 得 3；`> 1.0` 得 1；其他 0 |
| K 线确认 | 收盘接近日高、实体强、无明显上影得 5；站上 pivot 且无长上影得 2；其他 0 |

首次突破日即使生命周期已经被标为 `POST_BREAKOUT_HOT`，只要 `breakout_days = 0`，仍按一次 `BREAKOUT_BUY` 评估；从下一交易日起继续禁止旧结构重复发出突破买点。

`RETEST_BUY`：

| 维度 | 分数 |
|------|------|
| 回踩位置 | `pullback_low / breakout_level ∈ [0.99, 1.003]` 得 5；`[0.97, 0.99)` 或 `(1.003, 1.005]` 得 2；其他 0 |
| 回踩量能 | 回踩期均量 `< 突破日量 * 0.70` 得 5；`< 0.85` 得 3；`< 1.0` 得 1；其他 0 |
| 重新确认 | `close >= breakout_level` 且收盘强得 5；`close >= breakout_level` 或 `close >= MA10` 得 2；其他 0 |

风险修正分：

```text
risk_adjust = clamp(sum(flag_adjustments), -20, +10)
无风险标识 = +10
```

| risk_flag | 修正 |
|-----------|------|
| `EXTENDED_FROM_MA20` | -5 |
| `MA20_DECLINE` | -6 |
| `BELOW_MA120` | -6 |
| `FAR_ABOVE_MA20` | -8 |
| `LONG_UPPER_SHADOW` | -10 |
| `VOLUME_STALL` | -10 |
| `OVERHEAT_CHG5` | -12 |
| `OVERHEAT_CHG20` | -12 |
| `DOWNTREND` | -20 |
| `DEEP_FALL` | -20 |

买点等级：

| setup_quality | setup_score |
|---------------|-------------|
| A | `>= 80` |
| B | `65-79` |
| C | `55-64` |
| D | `< 55` |

`setup_signal` 只有在硬条件成立且 `setup_score >= 55` 时触发。

```text
structure_score = clamp(stage_score + volume_score + impulse_score
                        + trend_score + position_score, 0, 100)
                + contraction_extension_score
                + contraction_quality_score
```

`structure_score` 只评价结构形态质量，分数越高，说明 VCP 越标准、越紧致、量能越健康、趋势越配合、位置越合理。它不直接决定最终买卖，模型四需结合估值、持仓和风险管理使用。

### 6.1 structure_score 评分明细

正式V10基础预算为阶段40、整理量能20、推进30、趋势5、位置5，合计100；基础截断后另加扩展预算12和优质序列6，统一买点换算预算118，当前实际最高115。四档VCP阶段直接赋15/25/35/40，推进按价量质量与成果保留计算；均线与价格不再主导结构分。

参数、公式、历史评分锚点、缺失阻断及输出语义见[正式评分参考](02-quant-score-ref.md)。主配置选择`02-quant-score-v10.json`，其中包含修复后9/15的333样本冻结映射；不读取研究目录、不日常重标定。原`02-quant.json.scores`提供量能/趋势/位置的原始条件及风险上限，并保留旧评分兼容分支；其中旧阶段表不作为V10四档阶段分。

### 6.2 structure_risk_score 风险评分

结构风险不折进 `structure_score`，单独输出：

```text
structure_risk_score
structure_risk_flags
```

模型二风险只描述量价结构事实，如过热、距离均线过远、长上影、放量滞涨、假突破、结构过期、突破后延伸等。模型四负责解释这些风险对未持仓和已持仓分别意味着什么。

`structure_risk_score` 由风险标记累加后限制在 `0~100`：

| risk_flag | 阈值 | 风险分 | 含义 |
|-----------|------|--------|------|
| `OVERHEAT_CHG5` | `chg_5 > 20%` | +25 | 5 日涨幅过热 |
| `OVERHEAT_CHG20` | `chg_20 > 50%` | +25 | 20 日涨幅过热 |
| `FAR_ABOVE_MA20` | `distance_ma20 > 15%` | +15 | 明显远离 MA20 |
| `EXTENDED_FROM_MA20` | `distance_ma20 > 10%` | +8 | 偏离 MA20，追高风险上升 |
| `LONG_UPPER_SHADOW` | 上影线占日内振幅 >45% 且量比 >1.5 | +18 | 放量冲高回落 |
| `VOLUME_STALL` | 量比 >1.5 且实体涨幅 <1% | +15 | 放量滞涨 |
| `DOWNTREND` | `MA20 < MA60` 且收盘低于 MA60 | +35 | 趋势破坏 |
| `MA20_DECLINE` | `MA20_slope < -0.10` | +15 | MA20 明显下行 |
| `DEEP_FALL` | 距 60 日高点 < -30% 且 20 日跌幅 < -15% | +35 | 深度下跌，结构风险高 |
| `BELOW_MA120` | `close < MA120` | +20 | 价格低于长线均线，趋势背景存疑 |

硬风险标记：

```text
OVERHEAT_CHG5
OVERHEAT_CHG20
DOWNTREND
DEEP_FALL
```

触发硬风险时，模型二不会把风险直接扣进 `structure_score`，而是通过 `structure_risk_score`、`structure_risk_flags` 和 `action_hint` 告诉模型四：结构事实可能仍存在，但当前不适合追买或需要等待重建。

### 6.3 模型四使用建议

模型四/Bloom 消费这两个分数时，应保持语义分离：

| 组合 | 含义 | Bloom 候选池处理建议 |
|------|------|----------------------|
| 高 `structure_score` + 低 `structure_risk_score` | 结构好且风险低 | 重点观察或等待触发 |
| 高 `structure_score` + 高 `structure_risk_score` | 结构好但位置/量价风险高 | 保留观察，避免追买，等待风险释放 |
| 低 `structure_score` + 低 `structure_risk_score` | 可能还在早期或无明显结构 | 低优先级观察或不进入 |
| 低 `structure_score` + 高 `structure_risk_score` | 结构弱且风险高 | 不进入或移出观察 |

具体阈值和权重的权威来源是 `strategies/02-quant.json`。本节用于解释当前策略口径；修改配置时必须同步更新本节。

---

## 七、输出字段

CSV 和 JSON 至少包含：

```text
股票代码
股票名称

structure_type
structure_stage
setup_signal
action_hint
suggested_position
model2_include

structure_score
structure_breakout_score
structure_risk_score
structure_risk_flags
setup_pattern_score
setup_score
setup_quality
setup_reasons
setup_misses

support_price
invalid_price
breakout_level
contraction_count
confirmed_contraction_count
provisional_contraction_count
effective_contraction_count
contraction_confirmation_status
contraction_pcts
contraction_days
contraction_extension_tags
contraction_extension_score
contraction_extensions
volume_pattern
pivot_price
structure_pivot
market_pivot
pivot_distance
last_contraction_low
structure_age_days
structure_valid
structure_invalid_reason
post_structure_gain
post_structure_drawdown
vcp_quality
close
MA20 / MA60 / MA120
MA20_slope / MA60_slope
range_10 / range_20 / range_60
volume
vol_ma5 / vol_ma20 / vol_ma60
vol_ratio
volume_dry_up
distance_ma20 / distance_ma60 / distance_high_60
setup_plan_inputs
reason
run_date
strategy_version
```

顶层 `support_price`、`invalid_price`、`breakout_level` 只描述当前最终 `setup_signal` 对应的买点；必须从选中的 `setup_detail` 读取，不得按 RETEST / BREAKOUT / PULLBACK 候选的固定优先级跨类型借值。`setup_signal=NONE` 时不输出其他候选买点的价格；RETEST 卖压硬阻断可保留其自身价格供失败原因审计。

`setup_plan_inputs` 为模型四 Signal Plan 使用的结构化中间阈值，不参与模型二自身排序和买点判定。模型二必须先按原逻辑完成 `setup_signal` 与 `setup_score` 判定，再把判定过程中已经计算出的阈值透出：

```text
setup_plan_inputs.pullback:
  anchor
  support_price
  invalid_price
  ma20_price_low / ma20_price_high
  ma60_price_low / ma60_price_high
  last_low_required_price
  volume_dry_up_threshold
  volume_floor_threshold
  fixed_window_volume_threshold
  ideal_volume_max
  segment_volume_threshold
  current_low_volume_days
  volume_confirmation

setup_plan_inputs.breakout:
  pivot
  trigger_price
  max_price
  ideal_price_low / ideal_price_high
  volume_min
  volume_ma20_threshold
  volume_ma5_threshold
  ideal_volume_min
  invalid_price

setup_plan_inputs.retest:
  recent_breakout
  recent_breakout_date
  recent_breakout_level
  recent_breakout_volume
  days_after_breakout
  price_low / price_high
  ideal_price_low / ideal_price_high
  volume_threshold
  ideal_volume_max
  confirm_price
  invalid_price
```

这些字段只是把模型二现有买点逻辑的中间事实暴露给模型四；新增或修改这些字段不得改变模型二的 `structure_stage`、`setup_signal`、`setup_score`、`action_hint`。

全量模式使用 `--output-json <路径>` 显式导出 JSON。执行计算时，用 `--csv` 导出到相应模式的默认 CSV 路径，或用 `--quant <路径>` 指定路径。精选 CSV 只包含 `model2_include` 为真的标的；追加 `--include-reject` 导出全部已处理标的。单独使用 `--include-reject` 仍按历史行为导出到默认路径。按日期从策略库导出使用 `scripts/strategy_publish.py quant --date <YYMMDD>`，追加 `--csv-only` 可导出精选 CSV。

输出文件命名规则：

| 运行模式 | 按需导出的 CSV 默认路径 | JSON |
|----------|-----|------|
| 全量 | `quant/quant_<YYMMDD>.csv` | 显式指定路径或从策略库导出 |
| 测试 | `quant/quant_<YYMMDD>_test.csv` | `cache/quant_runs/quant_<YYMMDD>_test.json` |
| 单股 | `quant/single_<code>_<YYMMDD>.csv` | `cache/quant_runs/<code>_<YYMMDD>.json` |
| 多股 | `quant/multi_<YYMMDD>.csv` | `cache/quant_runs/multi_<YYMMDD>.json` |

只有全量模式允许覆盖 `cache/quant_runs/quant_<YYMMDD>.json`。测试、单股、多股模式不得覆盖全量 JSON，避免 Bloom 消费到测试结果。

全量模式必须先把完整 `results` 写入 `cache/strategy/strategy_data.sqlite`，再按显式请求导出 JSON、CSV 或输出到终端。未请求 CSV 时，`meta.csv_path` 为空。存储与迁移规则见 `instructions/strategy-data.md`。

`--output-json` 在全量模式只改变导出行为，研究回放需用独立运行实例和策略库。

单股模式必须打印终端摘要，并同样写入 JSON。

---

## 八、DeepSeek LLM 可选解释

`--with-llm` 仅做解释，不做判定。

脚本从环境变量或本地 `.env` 读取配置：

```text
DEEPSEEK_API_KEY=...
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

本地 `.env` 不进入 Git。默认模型使用 `deepseek-flash`，对应 DeepSeek-V4.1-Flash；旧名称 `deepseek-v4-flash` 只作为官方临时兼容别名，不作为项目默认值。

DeepSeek 调用使用 OpenAI 兼容的 Chat Completions 接口，并启用 JSON Output：

```text
POST https://api.deepseek.com/chat/completions
response_format = {"type": "json_object"}
```

LLM 输入是脚本生成的结构化结果；输出必须为 JSON：

```json
{
  "code": "300604",
    "pattern_review": "强趋势偏高，暂未形成标准 VCP",
  "risk_notes": ["距离 MA20 偏远"],
  "watch_points": ["等待缩量回踩 MA20", "观察是否形成收敛区间"],
  "confidence": "medium"
}
```

若 LLM 失败：

```text
主流程继续
全量照常提交策略库，各模式照常输出已请求的文件
llm_status = failed
```

---

## 九、Bloom 信号层

模型一、模型二完成后，运行 Bloom 信号层，把模型二结果沉淀为候选信号生命周期、估值候选和人类可读 Bloom 报告。

入口：

```bash
python3 scripts/bloom.py
python3 scripts/bloom.py --date 260703
```

输入：

```text
cache/quant_runs/quant_<YYMMDD>.json
bloom/state/bloom_state.csv（如存在，用于状态延续）
bloom/state/bloom_events.jsonl（如存在，用于去重追加）
strategies/04-bloom.json
```

输出：

```text
bloom/bloom_<YYMMDD>.md
bloom/state/bloom_state.csv
bloom/state/bloom_events.jsonl
bloom/state/bloom_input_<YYMMDD>.json
```

职责边界：

| 模块 | 职责 |
|------|------|
| `scripts/bloom.py` | 确定性汇总、状态 diff、事件追加、当前状态表更新、生成 Bloom 结构化输入和 Markdown |
| `strategies/04-bloom.json` | 状态映射、风险阈值、保留天数、输出数量等策略参数 |

Bloom 是模型四内部的信号层，只消费模型二结果：

- 不重新识别 VCP。
- 不改写模型二 `structure_stage` / `setup_signal`。
- 不读取模型三估值。
- 不读取持仓。
- 不输出最终买入、卖出或仓位建议。

状态映射：

| 脚本状态 | bloom 状态 | 含义 |
|----------|------------|------|
| `structure_stage=VCP_EARLY` | `EARLY` | 早期结构，低优先级观察 |
| `structure_stage=VCP_FORMING` | `FORMING` | 结构形成中，正常观察 |
| `structure_stage=VCP_TIGHT` / `VCP_MATURE` | `MATURE` | 结构更完整或更紧致 |
| `setup_signal=PULLBACK_BUY` / `RETEST_BUY` | `TRIGGERED` | 模型二候选触发 |
| 高风险分或硬风险 | `RISK_BLOCKED` | 结构存在，但当前风险阻断 |
| `POST_BREAKOUT` / 临时出局 | `COOLDOWN` | 保留观察，不立即删除 |
| `TREND_REBUILD` / `structure_valid=false` | `INVALID` | 结构失效，等待重建 |
| `DATA_ISSUE` / API 缺失 | `DATA_ISSUE` | 数据不足或接口异常 |
| 连续无效达到规则 | `EXIT` | 移出 Bloom 池 |

信号类型：

```text
NEW_ENTRY
UPGRADE
DOWNGRADE
SETUP_TRIGGER
RISK_BLOCK
COOLDOWN
EXIT
DATA_HOLD
CONTINUED
```

Bloom 详细规则见 `instructions/signal-bloom.md`。

---

## 十、验收标准

- 长川科技这类强基本面但技术偏高的标的，应识别为观察状态或 `AVOID_CHASE`，而不是 `PULLBACK_BUY` / `RETEST_BUY`。
- `PULLBACK_BUY` 必须依赖有效 VCP 结构，不能变成下跌趋势抄底。
- `RETEST_BUY` 必须是突破后的回踩确认，不能变成突破当天追涨。
- 过热、放量滞涨、长上影等风险必须进入 `structure_risk_flags`。
- 脚本可批量运行，也可 `--code` 单股运行。
- 所有核心判断可从 JSON 中复盘，按需导出的 CSV 可查看入选明细。

待优化项见 [改进路线图](../docs/IMPROVEMENT_ROADMAP.md)。历史版本由 Git 追溯，复盘记录见 `dev_logs/`。

V10正式接入的验收范围与衔接记录见[接入方案](../docs/QUANT_V10_INTEGRATION_PLAN.md)。正式评分参数来自`02-quant-score-v10.json`，当前结构与历史锚点统一使用冻结参数；研究与正式记录分开，历史权威输出不回写。

## 已知待改进边界（2026-09-08）

volume_pattern_for_contractions 当前先判断近期 drying，再判断段均量 failed，因此可能出现段均量扩大而输出 drying 的情况。分离段均量和近期量能是 [路线图 R2](../docs/IMPROVEMENT_ROADMAP.md) 的待实现任务；本次只记录现状，不改变分数、阶段或买点权限。

setup_signal/实际 A–D 与回测 Plan 兑现/A–REGULAR 是不同契约，详见 [backtest.md](backtest.md)。不能用当前 Plan 回测替代全部模型二信号的效果评价。
