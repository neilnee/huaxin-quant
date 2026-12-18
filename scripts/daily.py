#!/usr/bin/env python3
"""
Daily pipeline: 数据更新 → Pool → Quant → Bloom → Signal Plan → 信号财务提示
→ 完整资金观测 → 页面发布（含信号股资金补查）→ AI研读数据包
→ 完整性核验 → 打开面板 → 东方财富自选同步 → Google Drive 同步（可选）。

Launches each stage via subprocess, writes step-level progress to a shared
JSON file consumed by monitor.py. This script is non-interactive and designed
to run in the background.

Usage:
  python3 scripts/daily.py                        # full pipeline
  python3 scripts/daily.py --date 260709          # specific date
  python3 scripts/daily.py --skip-pool            # reuse existing pool
  python3 scripts/daily.py --force-refresh        # force refresh cached data

Background + monitor:
  python3 scripts/daily.py &                      # start in background
  python3 scripts/monitor.py                      # watch progress (foreground)
"""

import argparse
import atexit
import json
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.shared import PROJECT_ROOT, default_pipeline_date
from scripts.progress_utils import ProgressTracker
from scripts.io_utils import FileLock, LockBusyError
from scripts.data.strategy_data_store import (
    connect as connect_strategy_db,
    document_dates,
    pool_tracking_pending_count,
    require_quant_document,
)

PROGRESS_DIR = Path(PROJECT_ROOT) / ".tmp"
DAILY_LOCK_PATH = PROGRESS_DIR / "locks" / "daily.lock"


def normalize_date_arg(value):
    if not value:
        return None
    raw = value.strip()
    if re.fullmatch(r"\d{6}", raw):
        return raw
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return datetime.strptime(raw, "%Y-%m-%d").strftime("%y%m%d")
    raise ValueError("date must be YYMMDD or YYYY-MM-DD")


def _load_dotenv():
    env_path = Path(PROJECT_ROOT) / ".env"
    if not env_path.exists():
        return
    with open(env_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def _env_flag(name):
    """Return True only for explicit, conventional true values."""
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _progress_path(date_yy):
    return PROGRESS_DIR / f"daily_progress_{date_yy}.json"


# ── stage runners ──

def _stage_timeout_seconds() -> float:
    return float(os.environ.get("HUAXIN_STAGE_TIMEOUT_SECONDS", "21600"))


def run_stage_process(command, *, cwd, timeout):
    if not hasattr(os, "wait4"):
        return subprocess.run(command, cwd=cwd, timeout=timeout)
    process = subprocess.Popen(command, cwd=cwd)
    deadline = time.monotonic() + timeout
    try:
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            time.sleep(min(remaining, 0.05))
    except BaseException as exc:
        try:
            os.kill(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        if isinstance(exc, subprocess.TimeoutExpired):
            exc.resource_usage = usage
        raise
    process.returncode = os.waitstatus_to_exitcode(status)
    result = subprocess.CompletedProcess(command, process.returncode)
    result.resource_usage = usage
    return result


def run_stage(command, *, timeout=None):
    """Run one stage with a finite lifetime and a stable timeout exit code."""
    effective_timeout = _stage_timeout_seconds() if timeout is None else timeout
    started = time.monotonic()
    try:
        result = run_stage_process(command, cwd=PROJECT_ROOT, timeout=effective_timeout)
    except subprocess.TimeoutExpired as exc:
        print(f"[daily] ✗ 阶段超时（{effective_timeout:g}s）: {' '.join(map(str, command))}")
        result = subprocess.CompletedProcess(command, 124)
        result.resource_usage = getattr(exc, "resource_usage", None)
    elapsed = time.monotonic() - started
    usage = getattr(result, "resource_usage", None)
    resources = ""
    if usage is not None:
        rss_mib = usage.ru_maxrss / (1024 ** 2 if sys.platform == "darwin" else 1024)
        resources = f"，峰值 RSS {rss_mib:.1f} MiB，块读 {usage.ru_inblock}，块写 {usage.ru_oublock}"
    print(f"[daily] 子命令耗时 {elapsed:.2f}s，退出码 {result.returncode}{resources}: {' '.join(map(str, command))}", flush=True)
    return result


def run_command_with_retries(command, *, attempts=2, label="步骤"):
    """仅用于可重入步骤的有限重试。

    Pool / Quant / Bloom / Signal Plan 会维护跨日状态，不得调用此函数盲目重试。
    """
    result = None
    for attempt in range(1, attempts + 1):
        result = run_stage(command)
        if result.returncode == 0:
            return result
        if attempt < attempts:
            print(f"[daily] ⚠ {label}失败 (exit {result.returncode})，将重试 {attempts - attempt} 次")
    return result


def run_market_update(date_yy):
    iso = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    return run_command_with_retries(
        [sys.executable, "scripts/market_regime.py", "update", "--date", iso],
        label="市场数据更新",
    )


def run_pool(date_yy, force_refresh=False):
    from datetime import datetime as _dt
    iso = _dt.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    cmd = [sys.executable, "scripts/run_pool.py", "--date", iso]
    if force_refresh:
        cmd.append("--force-refresh")
    return run_stage(cmd)


def run_quant(date_yy, pool_path, progress_path):
    cmd = [
        sys.executable, "scripts/quant_filter.py",
        "--date", date_yy,
        "--pool", str(pool_path),
        "--progress-file", str(progress_path),
    ]
    return run_stage(cmd)


def load_quant_adjustment_warnings(date_yy):
    expected = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    with connect_strategy_db() as conn:
        payload = require_quant_document(conn, expected)
    return (payload.get("stats") or {}).get("adjustment_warnings", [])


def print_quant_adjustment_warnings(warnings):
    if warnings:
        print(f"[daily] 复权提示（{len(warnings)}项）：")
        for item in warnings:
            print(f"  ⚠ {item['code']} {item['name']} {item['ex_date']}: {item['reason']}")


def run_bloom(date_yy, progress_path):
    return run_stage(
        [sys.executable, "scripts/bloom.py", "--date", date_yy,
         "--progress-file", str(progress_path), "--skip-dashboard-publish"],
    )


def run_signal_plan(date_yy, progress_path):
    return run_stage(
        [sys.executable, "scripts/signal_plan.py", "--date", date_yy,
         "--progress-file", str(progress_path)],
    )


def run_signal_fundamentals(date_yy):
    return run_stage(
        [sys.executable, "scripts/signal_fundamentals.py", "--date", date_yy],
    )


def run_capital_observer(date_yy):
    iso = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    return run_command_with_retries(
        [sys.executable, "scripts/capital_observer.py", "run", "--date", iso, "--fetch"],
        label="资金观测",
    )


def load_capital_observer_meta(date_yy):
    path = Path(PROJECT_ROOT) / "capital" / f"capital_observer_{date_yy}.json"
    if not path.exists():
        raise FileNotFoundError(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    meta = payload.get("meta") or {}
    expected_date = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    if meta.get("trade_date") != expected_date:
        raise ValueError(f"资金观测日期不一致: {meta.get('trade_date')} != {expected_date}")
    if meta.get("fetch_enabled") is not True:
        raise ValueError("当日完整资金观测未启用资金补取")
    return meta


def load_market_llm_meta(date_yy):
    """读取市场报告并确认当日 LLM 解读真正成功。"""
    path = Path(PROJECT_ROOT) / "market" / f"market_regime_{date_yy}.json"
    if not path.exists():
        raise FileNotFoundError(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    expected_date = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    meta = payload.get("meta") or {}
    if meta.get("run_date") != expected_date:
        raise ValueError(f"市场报告日期不一致: {meta.get('run_date')} != {expected_date}")
    llm = payload.get("llm") or {}
    if llm.get("status") != "success":
        reason = llm.get("reason") or "unknown"
        raise ValueError(f"市场 LLM 解读未成功: {llm.get('status')} ({reason})")
    if not str(llm.get("analysis") or "").strip():
        raise ValueError("市场 LLM 解读为空")
    return llm


def run_market_publish(date_yy):
    """发布市场面板；LLM 失败时保留主线结论并定向重试一次。"""
    iso = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    command = [sys.executable, "scripts/market_regime.py", "run", "--date", iso]
    result = run_stage(command)
    if result.returncode == 0:
        try:
            load_market_llm_meta(date_yy)
            return result
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"[daily] ⚠ {exc}，将保留已生成主线并重试 LLM")
    else:
        print(f"[daily] ⚠ 市场面板失败 (exit {result.returncode})，将保留已有主线并重试")

    retry_command = command + ["--reuse-existing-mainline"]
    result = run_stage(retry_command)
    if result.returncode != 0:
        return result
    try:
        load_market_llm_meta(date_yy)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[daily] ✗ {exc}")
        return subprocess.CompletedProcess(retry_command, 4)
    return result


def run_dashboard_publish(date_yy):
    result = run_market_publish(date_yy)
    if result.returncode != 0:
        return result
    iso = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    sync_result = run_command_with_retries(
        [sys.executable, "scripts/capital_observer.py", "sync-regime", "--date", iso],
        label="资金观测板块阶段附挂",
    )
    if sync_result.returncode != 0:
        print(f"[daily] ⚠ 资金观测板块阶段附挂失败 (exit {sync_result.returncode})，继续发布其余页面")
    commands = [
        [sys.executable, "scripts/backtest.py", "--date", date_yy],
        [sys.executable, "scripts/dashboard_vcp.py", "--date", date_yy],
        [sys.executable, "scripts/dashboard_signals.py", "--date", date_yy, "--fetch-capital", "--max-mx-requests", "5"],
    ]
    for command in commands:
        result = run_command_with_retries(command, label=f"页面发布 {command[1]}")
        if result.returncode != 0:
            return result
    return result


def run_ai_daily_report(date_yy):
    """Generate the deterministic AI packet after all analysis packages exist."""
    return run_command_with_retries(
        [sys.executable, "scripts/daily_ai_report.py", "--date", date_yy],
        label="AI研读数据包",
    )


def verify_pipeline_outputs(date_yy, *, strategy_conn=None):
    """Confirm every downstream module published the requested date."""
    root = Path(PROJECT_ROOT)
    month_dir = root / "dashboard" / "data" / f"20{date_yy[:4]}"
    expected_date = datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")
    required = [
        root / "pool" / f"pool_{date_yy}.csv",
        root / "bloom" / "state" / f"bloom_input_{date_yy}.json",
        root / "signal_plan" / f"signal_plan_{date_yy}.json",
        root / "capital" / f"capital_observer_{date_yy}.json",
        root / "market" / f"market_regime_{date_yy}.json",
        root / "market" / "data" / f"market_context_{date_yy}.json",
        month_dir / f"capital_context_{date_yy}.js",
        month_dir / f"market_context_{date_yy}.js",
        month_dir / f"vcp_context_{date_yy}.js",
        month_dir / f"signals_context_{date_yy}.js",
        month_dir / f"backtest_context_{date_yy}.js",
        root / "reports" / "ai_daily" / f"20{date_yy[:4]}" / f"{expected_date}_market.md",
        root / "reports" / "ai_daily" / f"20{date_yy[:4]}" / f"{expected_date}_stocks.md",
    ]
    missing = [str(path.relative_to(root)) for path in required if not path.exists()]
    connection = nullcontext(strategy_conn) if strategy_conn is not None else connect_strategy_db()
    with connection as strategy_conn:
        if expected_date not in document_dates(strategy_conn, "quant"):
            missing.append(f"策略库缺少 Quant 日快照:{expected_date}")
        pending_tracking = pool_tracking_pending_count(strategy_conn, expected_date)
    if pending_tracking:
        missing.append(f"Pool候选生命周期待收口:{pending_tracking}")
    index_path = root / "dashboard" / "data" / "index.js"
    if not index_path.exists():
        missing.append("dashboard/data/index.js")
    else:
        match = re.search(r"=\s*(\{.*\});\s*$", index_path.read_text(encoding="utf-8"), re.S)
        if not match:
            missing.append("dashboard/data/index.js（格式无效）")
        else:
            index = json.loads(match.group(1))
            for module in ("capital", "market", "vcp", "signals", "backtest"):
                if date_yy not in index.get(module, {}).get("available", []):
                    missing.append(f"dashboard index {module}:{date_yy}")

    capital_path = root / "capital" / f"capital_observer_{date_yy}.json"
    if capital_path.exists():
        try:
            meta = (json.loads(capital_path.read_text(encoding="utf-8")).get("meta") or {})
            if meta.get("trade_date") != expected_date:
                missing.append(f"capital observer 日期:{meta.get('trade_date')}")
            if meta.get("fetch_enabled") is not True:
                missing.append("capital observer 未启用资金补取")
        except (OSError, json.JSONDecodeError):
            missing.append(f"capital/capital_observer_{date_yy}.json（格式无效）")

    market_report_path = root / "market" / f"market_regime_{date_yy}.json"
    if market_report_path.exists():
        try:
            load_market_llm_meta(date_yy)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            missing.append(str(exc))

    market_context_path = root / "market" / "data" / f"market_context_{date_yy}.json"
    if market_context_path.exists():
        try:
            context = json.loads(market_context_path.read_text(encoding="utf-8"))
            market_state = context.get("market_state") or {}
            if market_state.get("analysis_source") != "llm":
                missing.append(f"market context 解读来源:{market_state.get('analysis_source')}")
            if not str(market_state.get("analysis") or "").strip():
                missing.append("market context 市场解读为空")
        except (OSError, json.JSONDecodeError):
            missing.append(f"market/data/market_context_{date_yy}.json（格式无效）")

    signals_path = month_dir / f"signals_context_{date_yy}.js"
    if signals_path.exists():
        try:
            assignment = re.search(
                rf"\[{re.escape(json.dumps(date_yy))}\]\s*=\s*(\{{.*\}});\s*$",
                signals_path.read_text(encoding="utf-8"),
                re.S,
            )
            if not assignment:
                raise ValueError("assignment missing")
            signals = json.loads(assignment.group(1))
            if (signals.get("meta") or {}).get("capital_fetch_enabled") is not True:
                missing.append("signals context 未启用信号股资金补查")
            if any("capital_support" not in row for row in signals.get("signals", [])):
                missing.append("signals context 存在缺少 capital_support 的信号")
        except (OSError, ValueError, json.JSONDecodeError):
            missing.append(f"dashboard signals:{date_yy}（格式无效）")

    for suffix in ("market", "stocks"):
        ai_md_path = root / "reports" / "ai_daily" / f"20{date_yy[:4]}" / f"{expected_date}_{suffix}.md"
        if ai_md_path.exists():
            try:
                content = ai_md_path.read_text(encoding="utf-8")
                first_line = content.splitlines()[0] if content.strip() else ""
                if f"({expected_date})" not in first_line:
                    missing.append(f"AI日报 {ai_md_path.name} 标题日期不匹配:{first_line[:40]}")
            except OSError:
                missing.append(f"reports/ai_daily/{ai_md_path.parent.name}/{ai_md_path.name}（不可读）")
    if missing:
        print("[daily] 页面/产物完整性核验失败：" + "；".join(missing))
        return False
    print(f"[daily] ✓ 完整性核验通过：{date_yy} 资金/市场/VCP/信号/回测/AI日报均已发布")
    return True


def open_dashboard():
    """Open the local dashboard in the system default browser after publishing."""
    dashboard = Path(PROJECT_ROOT) / "dashboard" / "index.html"
    return run_stage(["open", str(dashboard)], timeout=30)


def run_zixuan(date_yy):
    """Rebuild Eastmoney's all-watchlist after Bloom has completed."""
    return run_command_with_retries(
        [sys.executable, "scripts/sync_zixuan.py", "--date", date_yy, "--yes"],
        label="东方财富自选同步",
    )


def run_gdrive_sync(date_yy):
    """Best-effort Google Drive sync for compact AI daily reports."""
    return run_stage(
        [sys.executable, "scripts/sync_gdrive.py", "--date", date_yy, "--catch-up"],
        timeout=180,
    )


# ── main ──

def main():
    _load_dotenv()

    parser = argparse.ArgumentParser(description="Huaxin Quant daily pipeline")
    parser.add_argument("--date", help="运行日期 YYMMDD 或 YYYY-MM-DD")
    parser.add_argument("--skip-pool", action="store_true", help="跳过模型一，复用已有池子")
    parser.add_argument("--force-refresh", action="store_true", help="强制刷新数据缓存")
    args = parser.parse_args()

    try:
        date_yy = normalize_date_arg(args.date)
    except ValueError as exc:
        print(f"错误: {exc}")
        sys.exit(1)

    # Resolve date: full runs generate the default-date pool; skip-pool reuses one.
    if not date_yy:
        date_yy = default_pipeline_date()
        if args.skip_pool:
            pool_dir = Path(PROJECT_ROOT) / "pool"
            pool_path_check = pool_dir / f"pool_{date_yy}.csv"
            if not pool_path_check.exists():
                # 复用已有池子时，如果默认日期未生成，则回退到最近 pool。
                pool_files = sorted(pool_dir.glob("pool_*.csv"))
                if pool_files:
                    match = re.fullmatch(r"pool_(\d{6})\.csv", pool_files[-1].name)
                    if match:
                        date_yy = match.group(1)
                        print(f"[daily] 默认日期 {default_pipeline_date()} 无 pool，回退到最新: {date_yy}")
                else:
                    print(f"错误: 未找到模型一 pool 文件，请先运行模型一或指定 --date")
                    sys.exit(1)
    elif args.skip_pool:
        pool_dir = Path(PROJECT_ROOT) / "pool"
        pool_path_check = pool_dir / f"pool_{date_yy}.csv"
        if not pool_path_check.exists():
            print(f"错误: --skip-pool 需要已有 pool 文件: {pool_path_check}")
            sys.exit(1)

    daily_lock = FileLock(DAILY_LOCK_PATH, blocking=False, purpose=f"daily:{date_yy}")
    try:
        daily_lock.acquire()
    except LockBusyError as exc:
        print(f"错误: 已有每日流水线正在运行: {exc}")
        sys.exit(1)
    atexit.register(daily_lock.release)

    progress_path = _progress_path(date_yy)
    tracker = ProgressTracker(progress_path)
    tracker.init(["data_update", "pool", "quant", "bloom", "signal_plan", "signal_fundamentals", "capital_observer", "dashboard", "ai_daily_report", "verify", "open_dashboard", "zixuan", "gdrive_sync"])
    tracker.set_date(date_yy)

    print(f"[daily] 流水线启动 {date_yy}")
    print(f"[daily] 进度文件: {progress_path}")
    pool_path = Path(PROJECT_ROOT) / "pool" / f"pool_{date_yy}.csv"

    errors = []
    quant_warnings = []

    def stop_after(stage):
        tracker.mark_failed(errors[-1] if errors else f"{stage} 失败")
        print(f"[daily] {stage} 失败，流水线中止。共 {len(errors)} 个错误")
        print_quant_adjustment_warnings(quant_warnings)
        sys.exit(1)

    # ── Step 1: Shared market data update ──
    tracker.step_start("data_update")
    print("[daily] → 市场数据增量更新")
    result = run_market_update(date_yy)
    if result.returncode != 0:
        errors.append(f"data_update: exit {result.returncode}")
        tracker.step_done("data_update", error=f"exit {result.returncode}")
        stop_after("数据更新")
    tracker.step_done("data_update")
    print("[daily] ✓ data update done")

    # ── Step 2: Pool ──
    if not args.skip_pool:
        tracker.step_start("pool")
        print(f"[daily] → 模型一 Pool")
        result = run_pool(date_yy, force_refresh=args.force_refresh)
        if result.returncode != 0:
            errors.append(f"pool: exit {result.returncode}")
            tracker.step_done("pool", error=f"exit {result.returncode}")
            stop_after("Pool")
        else:
            tracker.step_done("pool")
            print(f"[daily] ✓ pool done")
    else:
        tracker.step_done("pool")  # mark as done since we're skipping

    # ── Step 3: Quant ──
    tracker.step_start("quant")
    print(f"[daily] → 模型二 Quant ({pool_path})")
    result = run_quant(date_yy, pool_path, progress_path)
    if result.returncode != 0:
        errors.append(f"quant: exit {result.returncode}")
        tracker.step_done("quant", error=f"exit {result.returncode}")
    else:
        try:
            quant_warnings = load_quant_adjustment_warnings(date_yy)
        except (OSError, ValueError) as exc:
            errors.append(f"quant: invalid adjustment warnings: {exc}")
            tracker.step_done("quant", error=str(exc))
            stop_after("Quant")
        tracker.step_done("quant")
        tracker.step_update("quant", warnings=quant_warnings)
        print(f"[daily] ✓ quant done")

    if any("quant" in e for e in errors):
        stop_after("Quant")

    # ── Step 4: Bloom ──
    tracker.step_start("bloom")
    print("[daily] → Bloom 信号")
    result = run_bloom(date_yy, progress_path)
    if result.returncode not in (0, 3):  # 3 = LLM failed after deterministic outputs were written
        errors.append(f"bloom: exit {result.returncode}")
        tracker.step_done("bloom", error=f"exit {result.returncode}")
        stop_after("Bloom")
    if result.returncode == 3:
        tracker.step_degraded("bloom", "LLM 解读失败，规则产物已生成")
        print("[daily] ⚠ Bloom LLM 解读失败，已使用规则产物继续")
    else:
        tracker.step_done("bloom")
        print("[daily] ✓ bloom done")

    # ── Step 5: Signal Plan ──
    tracker.step_start("signal_plan")
    print("[daily] → Signal Plan")
    result = run_signal_plan(date_yy, progress_path)
    if result.returncode not in (0, 3):  # 3 = LLM failed after deterministic outputs were written
        errors.append(f"signal_plan: exit {result.returncode}")
        tracker.step_done("signal_plan", error=f"exit {result.returncode}")
        stop_after("Signal Plan")
    if result.returncode == 3:
        tracker.step_degraded("signal_plan", "LLM 备注失败，规则产物已生成")
        print("[daily] ⚠ Signal Plan LLM 备注失败，已使用规则产物继续")
    else:
        tracker.step_done("signal_plan")
        print("[daily] ✓ signal plan done")

    # ── Step 6: Signal financial hints (non-blocking sidecar) ──
    tracker.step_start("signal_fundamentals")
    print("[daily] → 信号财务提示")
    result = run_signal_fundamentals(date_yy)
    if result.returncode != 0:
        tracker.step_degraded("signal_fundamentals", f"exit {result.returncode}")
        print("[daily] ⚠ 信号财务补查失败，页面将使用已有缓存或降级提示")
    else:
        tracker.step_done("signal_fundamentals")
        print("[daily] ✓ signal fundamentals done")

    # ── Step 7: Full daily capital observation ──
    tracker.step_start("capital_observer")
    print("[daily] → 当天完整资金观测")
    result = run_capital_observer(date_yy)
    if result.returncode != 0:
        errors.append(f"capital_observer: exit {result.returncode}")
        tracker.step_done("capital_observer", error=f"exit {result.returncode}")
        stop_after("资金观测")
    try:
        capital_meta = load_capital_observer_meta(date_yy)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"capital_observer: {exc}")
        tracker.step_done("capital_observer", error=str(exc))
        stop_after("资金观测")
    tracker.step_update(
        "capital_observer",
        observer_status=capital_meta.get("status"),
        requests_used=capital_meta.get("requests_used"),
        request_budget=capital_meta.get("request_budget"),
        error_count=len(capital_meta.get("errors") or []),
    )
    tracker.step_done("capital_observer")
    if capital_meta.get("status") == "partial":
        print("[daily] ⚠ 资金观测部分完成，已保留当日产物与错误明细")
    else:
        print("[daily] ✓ capital observer done")

    # ── Step 8: Dashboard packages, including signal-stock capital fetch ──
    tracker.step_start("dashboard")
    print("[daily] → 生成数据分析面板（含信号股资金补查）")
    result = run_dashboard_publish(date_yy)
    if result.returncode != 0:
        errors.append(f"dashboard: exit {result.returncode}")
        tracker.step_done("dashboard", error=f"exit {result.returncode}")
        stop_after("页面发布")
    tracker.step_done("dashboard")
    print("[daily] ✓ dashboard done")

    # ── Step 9: Final deterministic AI research packet ──
    tracker.step_start("ai_daily_report")
    print("[daily] → 生成 AI 研读数据包")
    result = run_ai_daily_report(date_yy)
    if result.returncode != 0:
        errors.append(f"ai_daily_report: exit {result.returncode}")
        tracker.step_done("ai_daily_report", error=f"exit {result.returncode}")
        stop_after("AI研读数据包")
    tracker.step_done("ai_daily_report")
    print("[daily] ✓ AI daily report done")

    # ── Step 10: Verify all date-scoped outputs ──
    tracker.step_start("verify")
    if not verify_pipeline_outputs(date_yy):
        errors.append("verify: missing date-scoped output")
        tracker.step_done("verify", error="missing date-scoped output")
        stop_after("完整性核验")
    tracker.step_done("verify")

    # ── Step 11: Open dashboard ──
    tracker.step_start("open_dashboard")
    print("[daily] → 打开数据分析面板")
    result = open_dashboard()
    if result.returncode != 0:
        tracker.step_degraded("open_dashboard", f"exit {result.returncode}")
        print("[daily] ⚠ 无法自动打开浏览器，页面数据已生成")
    else:
        tracker.step_done("open_dashboard")
        print("[daily] ✓ dashboard opened")

    # ── Step 12: Eastmoney all-watchlist rebuild ──
    if not _env_flag("ENABLE_ZIXUAN_SYNC"):
        tracker.step_skipped("zixuan", "ENABLE_ZIXUAN_SYNC disabled")
        print("[daily] - zixuan disabled (set ENABLE_ZIXUAN_SYNC=true in .env to enable)")
    else:
        tracker.step_start("zixuan")
        print(f"[daily] → 东方财富自选重建")
        result = run_zixuan(date_yy)
        if result.returncode != 0:
            errors.append(f"zixuan: exit {result.returncode}")
            tracker.step_done("zixuan", error=f"exit {result.returncode}")
        else:
            tracker.step_done("zixuan")
            print(f"[daily] ✓ zixuan done")

    # ── Step 13: Optional Google Drive sync (non-blocking) ──
    if not _env_flag("ENABLE_GDRIVE_SYNC"):
        tracker.step_skipped("gdrive_sync", "ENABLE_GDRIVE_SYNC disabled")
        print("[daily] - gdrive_sync disabled (set ENABLE_GDRIVE_SYNC=true in .env to enable)")
    else:
        tracker.step_start("gdrive_sync")
        print("[daily] → Google Drive 同步 AI 日报")
        result = run_gdrive_sync(date_yy)
        if result.returncode == 2:
            tracker.step_degraded("gdrive_sync", "Google Drive 授权失效或未配置")
            print("[daily] ⚠ Google Drive 授权失效或未配置（非阻断降级），请运行 gws auth login --scopes https://www.googleapis.com/auth/drive 后补传")
        elif result.returncode != 0:
            tracker.step_degraded("gdrive_sync", f"exit {result.returncode}")
            print(f"[daily] ⚠ Google Drive 同步失败（exit {result.returncode}，非阻断降级），本地产物不受影响")
        else:
            tracker.step_done("gdrive_sync")
            print("[daily] ✓ gdrive_sync done")

    print_quant_adjustment_warnings(quant_warnings)
    if errors:
        tracker.mark_failed(errors[-1])
        print(f"[daily] 流水线中止，共 {len(errors)} 个错误")
        for e in errors:
            print(f"  ⚠️ {e}")
        sys.exit(1)
    progress = ProgressTracker.read(progress_path) or {}
    degraded = any(step.get("status") == "degraded" for step in progress.get("steps", {}).values())
    if degraded:
        tracker.mark_degraded()
        print("[daily] 流水线完成，存在非阻断降级")
    else:
        tracker.mark_done()
        print("[daily] 流水线完成，共 0 个错误")


if __name__ == "__main__":
    main()
