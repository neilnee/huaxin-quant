#!/usr/bin/env python3
"""
Optional Google Drive sync for Huaxin Quant AI daily Markdown reports via `gws` CLI.

Syncs local dual Markdown reports directly from reports/ai_daily/<YYYYMM>/ to
<GDRIVE_ROOT_FOLDER>/ai_daily/<YYYYMM>/ on Google Drive:
  - YYYY-MM-DD_market.md
  - YYYY-MM-DD_stocks.md

Credentials live strictly outside this repository (e.g. ~/.config/gws/).
Intended to be opt-in (ENABLE_GDRIVE_SYNC=true in local .env) and non-blocking
when invoked from scripts/daily.py.

Exit codes:
  0  Sync (or auth check / dry-run) succeeded
  1  Local input missing or unexpected Drive/network error
  2  gws CLI missing, unauthenticated, scope insufficient, or OAuth token expired

Usage:
  python3 scripts/sync_gdrive.py --date 261218
  python3 scripts/sync_gdrive.py --date 261218 --catch-up
  python3 scripts/sync_gdrive.py --date 261218 --catch-up --dry-run
  python3 scripts/sync_gdrive.py --check-auth
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.shared import PROJECT_ROOT, default_pipeline_date

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_AUTH = 2

DEFAULT_ROOT_FOLDER = "Huaxin_Quant"
AI_DAILY_SUBFOLDER = "ai_daily"
REAUTH_CMD = "gws auth login --scopes https://www.googleapis.com/auth/drive"
DRIVE_SCOPES = {
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/drive.file",
}
MD_REPORT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}_(?:market|stocks)\.md$")
WEEKLY_REPORT_PATTERN = re.compile(r"^\d{4}-W\d{2}_weekly\.md$")


class GwsError(RuntimeError):
    def __init__(self, message: str, *, is_auth: bool = False, returncode: int = 1):
        super().__init__(message)
        self.is_auth = is_auth
        self.returncode = returncode


def _load_dotenv() -> None:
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


def normalize_date_arg(value: str | None) -> str:
    if not value:
        return default_pipeline_date()
    raw = value.strip()
    if re.fullmatch(r"\d{6}", raw):
        return raw
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return datetime.strptime(raw, "%Y-%m-%d").strftime("%y%m%d")
    raise ValueError("date must be YYMMDD or YYYY-MM-DD")


def _date_iso(date_yy: str) -> str:
    return datetime.strptime(date_yy, "%y%m%d").strftime("%Y-%m-%d")


def _parse_gws_json(stdout: str) -> dict:
    lines = [line for line in stdout.splitlines() if line.strip()]
    for idx, line in enumerate(lines):
        if line.lstrip().startswith("{"):
            return json.loads("\n".join(lines[idx:]))
    raise ValueError("no JSON payload in gws output")


def _looks_like_auth_failure(returncode: int, text: str) -> bool:
    if returncode == 2:
        return True
    lowered = text.lower()
    markers = (
        "invalid_grant",
        "token has been expired",
        "token expired",
        "unauthorized",
        "unauthenticated",
        "insufficientpermissions",
        "insufficient authentication scopes",
        "invalid credentials",
        "credentials missing",
        "not authenticated",
        "auth error",
    )
    return any(marker in lowered for marker in markers)


def _gws_config_dir() -> Path:
    custom = os.environ.get("GOOGLE_WORKSPACE_CLI_CONFIG_DIR", "").strip()
    if custom:
        return Path(custom).expanduser()
    return Path.home() / ".config" / "gws"


def run_gws(args: list[str], *, timeout: int = 120) -> dict:
    try:
        proc = subprocess.run(
            ["gws", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise GwsError("未找到 gws 命令，请先安装 @googleworkspace/cli", is_auth=True, returncode=EXIT_AUTH) from exc
    except subprocess.TimeoutExpired as exc:
        raise GwsError(f"gws 调用超时 ({timeout}s): {' '.join(args[:3])}", is_auth=False, returncode=124) from exc

    combined = f"{proc.stdout}\n{proc.stderr}".strip()
    if proc.returncode != 0:
        is_auth = _looks_like_auth_failure(proc.returncode, combined)
        detail = combined.splitlines()[-1] if combined else f"exit {proc.returncode}"
        raise GwsError(detail, is_auth=is_auth, returncode=proc.returncode)

    try:
        return _parse_gws_json(proc.stdout)
    except ValueError as exc:
        raise GwsError(f"无法解析 gws JSON 输出: {combined[:200]}", is_auth=False, returncode=1) from exc


def check_gdrive_auth() -> tuple[bool, str]:
    """Verify gws binary, Drive scope in credentials, and live token validity."""
    if not shutil.which("gws"):
        return False, "未安装 gws CLI（需先安装 @googleworkspace/cli 并配置本机 OAuth）"

    try:
        status = run_gws(["auth", "status"], timeout=20)
    except GwsError as exc:
        return False, f"gws 授权状态检查失败: {exc}"

    has_env_token = bool(os.environ.get("GOOGLE_WORKSPACE_CLI_TOKEN", "").strip())
    auth_method = status.get("auth_method", "none")
    if not has_env_token and auth_method == "none":
        return False, f"尚未登录 Google Drive，请执行: {REAUTH_CMD}"

    scopes = set(status.get("scopes") or [])
    if not has_env_token and scopes and not (scopes & DRIVE_SCOPES):
        return False, f"当前 gws 授权缺少 Google Drive 权限，请执行: {REAUTH_CMD}"

    probe_args = ["drive", "about", "get", "--params", json.dumps({"fields": "storageQuota(limit)"})]
    try:
        run_gws(probe_args, timeout=30)
        return True, "Google Drive 权限与连接正常"
    except GwsError as exc:
        token_cache = _gws_config_dir() / "token_cache.json"
        if exc.is_auth and (scopes & DRIVE_SCOPES) and token_cache.exists():
            try:
                token_cache.unlink()
                run_gws(probe_args, timeout=30)
                return True, "Google Drive 权限与连接正常（已刷新本地过期 token 缓存）"
            except (OSError, GwsError) as retry_exc:
                exc = retry_exc if isinstance(retry_exc, GwsError) else exc
        if exc.is_auth:
            return False, f"Google Drive 授权已过期或失效（{exc}），请重新授权: {REAUTH_CMD}"
        raise


def _escape_drive_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def ensure_folder(name: str, parent_id: str | None = None, *, dry_run: bool = False) -> str | None:
    escaped = _escape_drive_query(name)
    parent_clause = f"'{parent_id}' in parents" if parent_id else "'root' in parents"
    query = (
        f"name = '{escaped}' and "
        "mimeType = 'application/vnd.google-apps.folder' and "
        f"trashed = false and {parent_clause}"
    )
    res = run_gws(["drive", "files", "list", "--params", json.dumps({"q": query, "fields": "files(id,name)"})])
    files = res.get("files") or []
    if files:
        return files[0]["id"]
    if dry_run:
        return None
    body: dict[str, object] = {
        "name": name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    if parent_id:
        body["parents"] = [parent_id]
    created = run_gws(
        ["drive", "files", "create", "--json", json.dumps(body), "--params", json.dumps({"fields": "id,name"})]
    )
    return created["id"]


def list_folder_files(folder_id: str) -> dict[str, dict]:
    query = f"'{folder_id}' in parents and trashed = false"
    res = run_gws(
        [
            "drive",
            "files",
            "list",
            "--params",
            json.dumps({"q": query, "pageSize": 200, "fields": "files(id,name,size,md5Checksum,modifiedTime)"}),
        ]
    )
    by_name: dict[str, dict] = {}
    for item in res.get("files") or []:
        name = item.get("name")
        if name and name not in by_name:
            by_name[name] = item
    return by_name


def collect_local_reports(
    date_yy: str,
    *,
    root: Path | None = None,
    catch_up: bool = False,
    include_weekly: bool = False,
) -> list[Path]:
    """Return local Markdown report files for the target date (or full month with catch_up)."""
    base_root = Path(root) if root is not None else Path(PROJECT_ROOT)
    month_str = f"20{date_yy[:4]}"
    date_iso = _date_iso(date_yy)
    month_dir = base_root / "reports" / "ai_daily" / month_str
    required = [
        month_dir / f"{date_iso}_market.md",
        month_dir / f"{date_iso}_stocks.md",
    ]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        raise FileNotFoundError(f"本地 AI 日报缺失: {', '.join(missing)}")

    if not catch_up:
        files = list(required)
    else:
        month_prefix = f"{date_iso[:7]}-"
        files = sorted(
            p for p in month_dir.glob("*.md")
            if p.name.startswith(month_prefix) and MD_REPORT_PATTERN.match(p.name)
        )
    if include_weekly:
        weekly_files = sorted(
            p for p in month_dir.glob("*_weekly.md")
            if WEEKLY_REPORT_PATTERN.match(p.name)
        )
        files.extend(weekly_files)
    return files


def _remote_matches(remote: dict, payload: bytes) -> bool:
    remote_md5 = remote.get("md5Checksum")
    if remote_md5:
        local_md5 = hashlib.md5(payload).hexdigest()
        return str(remote_md5).lower() == local_md5.lower()
    return str(remote.get("size")) == str(len(payload))


def sync_ai_daily(
    date_yy: str,
    *,
    root_folder: str = DEFAULT_ROOT_FOLDER,
    catch_up: bool = False,
    include_weekly: bool = False,
    dry_run: bool = False,
    project_root: Path | None = None,
) -> dict:
    month_str = f"20{date_yy[:4]}"
    selected = collect_local_reports(
        date_yy,
        root=project_root,
        catch_up=catch_up,
        include_weekly=include_weekly,
    )
    summary = {
        "date": date_yy,
        "remote_path": f"{root_folder}/{AI_DAILY_SUBFOLDER}/{month_str}",
        "uploaded": [],
        "updated": [],
        "skipped": [],
        "dry_run": dry_run,
    }
    if not selected:
        return summary

    root_id = ensure_folder(root_folder, None, dry_run=dry_run)
    ai_daily_id = ensure_folder(AI_DAILY_SUBFOLDER, root_id, dry_run=dry_run) if root_id else None
    month_id = ensure_folder(month_str, ai_daily_id, dry_run=dry_run) if ai_daily_id else None
    existing = list_folder_files(month_id) if month_id else {}

    for path in selected:
        payload = path.read_bytes()
        remote = existing.get(path.name)
        if remote is not None and _remote_matches(remote, payload):
            summary["skipped"].append(path.name)
            print(f"[gdrive] = 跳过（云端已最新）: {path.name}")
            continue

        if dry_run:
            if remote is not None:
                summary["updated"].append(path.name)
                print(f"[gdrive] [dry-run] 将原地更新: {path.name} ({len(payload) / 1024:.1f} KB)")
            else:
                summary["uploaded"].append(path.name)
                print(f"[gdrive] [dry-run] 将上传新文件: {path.name} ({len(payload) / 1024:.1f} KB)")
            continue

        if remote is not None:
            run_gws(
                [
                    "drive",
                    "files",
                    "update",
                    "--params",
                    json.dumps({"fileId": remote["id"], "fields": "id,name,size,md5Checksum"}),
                    "--upload",
                    str(path),
                    "--upload-content-type",
                    "text/markdown",
                ],
                timeout=180,
            )
            summary["updated"].append(path.name)
            print(f"[gdrive] ↻ 已原地更新: {path.name} ({len(payload) / 1024:.1f} KB)")
        else:
            run_gws(
                [
                    "drive",
                    "+upload",
                    str(path),
                    "--parent",
                    str(month_id),
                ],
                timeout=180,
            )
            summary["uploaded"].append(path.name)
            print(f"[gdrive] ↑ 已上传: {path.name} ({len(payload) / 1024:.1f} KB)")

    return summary


def main() -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Sync local AI daily Markdown briefs to Google Drive via gws CLI")
    parser.add_argument("--date", help="目标日期 YYMMDD 或 YYYY-MM-DD（默认当日流水线日期）")
    parser.add_argument("--catch-up", action="store_true", help="同时补齐当月缺失的双 Markdown 日报")
    parser.add_argument("--include-weekly", action="store_true", help="同时同步当月已生成的周度统计包 (YYYY-WXX_weekly.md)")
    parser.add_argument("--dry-run", action="store_true", help="仅检查权限与差异，不创建目录或上传")
    parser.add_argument("--check-auth", action="store_true", help="仅检查本机 gws 授权与连通性")
    parser.add_argument(
        "--root-folder",
        default=os.environ.get("GDRIVE_ROOT_FOLDER", DEFAULT_ROOT_FOLDER).strip() or DEFAULT_ROOT_FOLDER,
        help=f"Google Drive 顶层目录名（默认 {DEFAULT_ROOT_FOLDER}）",
    )
    args = parser.parse_args()

    try:
        auth_ok, auth_msg = check_gdrive_auth()
    except GwsError as exc:
        print(f"[gdrive] ⚠ 连通性检查异常: {exc}", file=sys.stderr)
        return EXIT_AUTH if exc.is_auth else EXIT_ERROR

    if not auth_ok:
        print(f"[gdrive] ⚠ {auth_msg}", file=sys.stderr)
        return EXIT_AUTH

    print(f"[gdrive] ✓ {auth_msg}")
    if args.check_auth:
        return EXIT_OK

    try:
        date_yy = normalize_date_arg(args.date)
        summary = sync_ai_daily(
            date_yy,
            root_folder=args.root_folder,
            catch_up=args.catch_up,
            include_weekly=args.include_weekly,
            dry_run=args.dry_run,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"[gdrive] 错误: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except GwsError as exc:
        if exc.is_auth:
            print(f"[gdrive] ⚠ Google Drive 授权失效: {exc}\n请重新授权: {REAUTH_CMD}", file=sys.stderr)
            return EXIT_AUTH
        print(f"[gdrive] ⚠ Google Drive 同步失败: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(
        f"[gdrive] 完成 {summary['remote_path']}: "
        f"新增 {len(summary['uploaded'])} / 更新 {len(summary['updated'])} / 跳过 {len(summary['skipped'])}"
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
