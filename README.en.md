# Huaxin Quant

[中文](README.md) | English

[![Release](https://img.shields.io/github/v/tag/neilnee/huaxin-quant?sort=semver&label=release)](https://github.com/neilnee/huaxin-quant/tags)
[![Engineering checks](https://github.com/neilnee/huaxin-quant/actions/workflows/check.yml/badge.svg?branch=public%2Fmain)](https://github.com/neilnee/huaxin-quant/actions/workflows/check.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**A local workspace for daily-bar research and post-market review of Chinese A-shares.** Screen for candidates using fundamentals and relative strength, inspect volatility contraction patterns (VCP), and follow each setup through its development, triggers, next-session conditions, and market context.

## Features

| Module | What you can research |
| --- | --- |
| **Screening and VCP** | A fundamentals-based core pool and a relative-strength expansion pool. Inspect advances, contractions, volume, support, pivots, and the evidence behind structure scores. |
| **Signals and next-session plans** | Track setup formation, triggers, and invalidation across trading sessions. Review actual signals alongside conditional pullback, breakout, and retest plans and position-sizing guidance. |
| **Market and sectors** | Review broad indexes, market breadth, industry and theme strength, sector phases, and the day's leading theme. |
| **Capital flows** | Follow turnover shifts across industries, major-order and margin activity with their source dates, and changes in broad-index ETF units and net creations or redemptions. |
| **Review and exports** | Evaluate first-time VCP selections, plan realization, and historical 5-, 10-, and 20-session outcomes. Generate a local dashboard and a structured daily research packet. |

The redesigned dashboard has four primary tabs for market, capital flows, VCP, and signals. Use the trading-day calendar to review structure charts and signal price levels. Backtesting and on-demand valuation have separate views. Compact VCP display packets retain the scoring evidence used by the dashboard, with full calculations available in the local strategy database.

## Quick start

Use **Python 3.11+**. The complete daily pipeline also requires the market and financial data adapters described below.

```bash
git clone https://github.com/neilnee/huaxin-quant.git
cd huaxin-quant
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python scripts/init_runtime.py
```

1. Follow [.env.example](.env.example) to configure the East Money Miaoxiang API key (`MX_APIKEY`) and Pool screening adapter (`HUAXIN_XUANGU_SCRIPT`). The default DeepSeek configuration uses `DEEPSEEK_API_KEY` for published market commentary.
2. After the market closes, run `python scripts/daily.py`. Run `python scripts/monitor.py` in another terminal to view progress. Use `--date YYMMDD` to target a trading date. See the [workflow guide](WORKFLOW.md) for holidays and historical reruns.
3. Once the pipeline passes its integrity checks, open [dashboard/index.html](dashboard/index.html) locally in your browser.

### Optional LLM configuration

DeepSeek is the default. To use Gemini, copy [llm.example.toml](llm.example.toml) to `llm.local.toml` in the runtime directory and set `provider = "gemini"`, the model, and a local credential. Gemini accepts `GEMINI_API_KEY`, `GOOGLE_API_KEY`, or `gemini_key_file`. The `[daily_mainline]` section can specify a separate model for the daily theme summary.

LLMs are used for market commentary, daily theme summaries, and on-demand valuation. Python and versioned strategies compute pool membership, structures, scores, and signals. Market context, capital flows, and financial data provide independent research evidence.

## Data and reproducibility

- Shared market data and strategy state use SQLite. The authoritative Quant, Bloom, and Signal Plan records live in `cache/strategy/strategy_data.sqlite`. The dashboard reads date-specific display packets from `dashboard/data/<YYYYMM>/`.
- Quant uses forward-adjusted prices as of the run date. Historical reruns can fetch data and update state, so strict point-in-time research requires checking data availability and the underlying historical snapshots.
- Credentials, local configuration, personal ledgers, and generated data stay in the runtime directory and are ignored by Git. See the [design](DESIGN.md) and [workflow guide](WORKFLOW.md) for the two-directory setup and backups.

## Contributing

Open an issue for reproducible bugs or feature requests. Include the trading date, affected module, strategy version, and redacted logs when available. Run `python scripts/check.py` before opening a pull request. For rule changes, update the relevant instruction card together with the strategy or implementation.

- [Documentation](docs/README.md) · [Design](DESIGN.md) · [Workflow](WORKFLOW.md) · [Roadmap](docs/IMPROVEMENT_ROADMAP.md)
- [MIT license](LICENSE)

Huaxin Quant is for research, engineering experiments, and review. Its signals, plans, and valuations are for research purposes.
