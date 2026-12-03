# Huaxin Quant · 花心量化

中文 | [English](README.en.md)

[![版本](https://img.shields.io/github/v/tag/neilnee/huaxin-quant?sort=semver&label=release)](https://github.com/neilnee/huaxin-quant/tags)
[![工程检查](https://github.com/neilnee/huaxin-quant/actions/workflows/check.yml/badge.svg?branch=public%2Fmain)](https://github.com/neilnee/huaxin-quant/actions/workflows/check.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**面向 A 股日线研究与盘后复盘的本地量化工作台。** 从基本面和相对强度筛出候选，识别 VCP 量价结构，再把结构演变、买点、次日条件和市场环境串成可按交易日回查的研究记录。

## 主要功能

| 模块 | 可以研究什么 |
| --- | --- |
| **候选池与 VCP** | 基本面质量池和强势扩展池；查看推进、收缩、量能、支撑、Pivot，以及结构评分依据。 |
| **信号与次日计划** | 跨日跟踪结构形成、触发和失效；分开查看当日实际信号、下一交易日的回踩／突破／回踩确认条件及条件仓位提示。 |
| **市场与板块** | 宽基指数、全 A 广度、行业与概念相对强度、板块阶段及当日盘面主线。 |
| **资金观测** | 行业成交额迁移、主力与融资数据及实际数据日期；跟踪宽基 ETF 份额变化和净申赎。 |
| **复盘与输出** | 查看 VCP 首次入选、计划兑现、历史 5／10／20 日表现；按日发布本地 Dashboard 和结构化 AI 研读包。 |

新版 Dashboard 提供市场环境、资金观测、VCP 结构和信号发现四个主标签，支持按交易日回看、查看结构图及信号价位。回测与按需估值也各有展示入口。VCP 发布包保留页面所需的评分证据，完整计算记录可从本地策略库追溯。

## 快速开始

需要 **Python 3.11+**。完整盘后流程还需要按下文配置行情和金融数据适配器。

```bash
git clone https://github.com/neilnee/huaxin-quant.git
cd huaxin-quant
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python scripts/init_runtime.py
```

1. 按 [.env.example](.env.example) 配置东方财富妙想的 `MX_APIKEY` 和 Pool 选股适配脚本 `HUAXIN_XUANGU_SCRIPT`。默认使用 DeepSeek 生成正式盘后市场解读，需配置 `DEEPSEEK_API_KEY`。
2. 在交易日收盘后执行 `python scripts/daily.py`。可在另一个终端运行 `python scripts/monitor.py` 查看进度。指定日期用 `--date YYMMDD`。节假日运行和历史重跑边界见 [工作流](WORKFLOW.md)。
3. 通过完整性核验后，打开 [dashboard/index.html](dashboard/index.html) 查看生成结果。自动打开失败时，可在浏览器中手动打开本地文件。

### 可选 LLM 配置

默认用 DeepSeek。需要 Gemini 时，将 [llm.example.toml](llm.example.toml) 复制为运行目录下的 `llm.local.toml`，设置 `provider = "gemini"`、模型及本地密钥。Gemini 支持 `GEMINI_API_KEY`、`GOOGLE_API_KEY` 或 `gemini_key_file`。可在 `[daily_mainline]` 下单独指定主线归纳模型。

LLM 用于市场解读、主线归纳与按需估值。入池、结构、评分和信号由 Python 与版本化策略计算。资金观测、市场环境和财务提示为研究提供独立证据。

## 数据与可复现性

- 共享行情和策略状态使用 SQLite。Quant、Bloom 和 Signal Plan 的权威记录在 `cache/strategy/strategy_data.sqlite`，页面按日读取 `dashboard/data/<YYYYMM>/` 的展示包。
- Quant 结构使用运行日点时前复权。历史指定日运行可能涉及取数与状态写入，严格点时复盘需核对数据可用时点及历史快照口径。
- 密钥、本地配置、个人账本和生成数据保存在运行目录并由 Git 忽略。双目录运行及备份约定见 [架构设计](DESIGN.md) 与 [工作流](WORKFLOW.md)。

## 贡献

欢迎通过 Issue 提交可复现的问题或功能建议，附上交易日、模块、策略版本及脱敏日志。提交 PR 前运行 `python scripts/check.py`。规则改动请同时更新对应的指令卡、策略或代码。

- [文档索引](docs/README.md) · [架构设计](DESIGN.md) · [日常工作流](WORKFLOW.md) · [路线图](docs/IMPROVEMENT_ROADMAP.md)
- [MIT 许可证](LICENSE)

本项目用于研究、工程实验和复盘。信号、计划和估值仅供研究参考。
