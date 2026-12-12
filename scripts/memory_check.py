"""Opt-in, read-only checks for private conversation memory. Never echo content."""

import re
import subprocess
import sys
import unicodedata
from pathlib import Path


LIMITS = {"companion.md": 800, "recent.md": 600}
TOPIC_LIMIT = 3
RECALL_LIMIT = 900
ARCHIVES = ("episodes.md", "turns.md")
ANCHOR = re.compile(r'^<a id="([a-zA-Z0-9_-]+)"></a>[ \t]*$', re.M)
_SIGNAL = (
    r"(?:放量|缩量|回踩|蓄力|突破|承接|均线|前高|支撑位?|压力位|收盘价?|跌破|"
    r"前低|低点抬[升高]|需求[响回]应|上方供给|板块|个股|股价|量价|强势股|VCP|MA\d+)"
)
_DECISION = (
    r"(?:只选|优先选|优先看|只做|不做|只买|只卖|介入|入场|进场|离场|出局|参与|"
    r"选股|排除|过滤掉|买|卖|持有|试仓|不碰|看多|看空|不能追|可以追|就走|就上|继续拿|再考虑)"
)
_NEAR = r"[^。！？!?；;\n]{0,20}"
POLICY = re.compile(
    r"买入|卖出|止损|止盈|加仓|减仓|开仓|建仓|平仓|清仓|买点|卖点|仓位上限|"
    rf"{_SIGNAL}{_NEAR}{_DECISION}|{_DECISION}{_NEAR}{_SIGNAL}|"
    rf"{_SIGNAL}(?:后|时|才|就)?(?:必须|需要|要等|只看|优先|等到|等|就是|说明|代表|意味着)"
    rf"{_NEAR}(?:{_SIGNAL}|需求|供给|卖压|走强|走弱|企稳)|"
    rf"(?:仓位|回撤|收盘价|风险预算|单笔风险|支撑位|压力位){_NEAR}(?:\d|[一二两三四五六七八九十半]+[成手仓])|"
    r"(?:突破|支撑|跌破)(?:在|到|至)?\d+(?:\.\d+)?(?:元|%|日线|均线|附近|上方|下方|$)|"
    r"(?:策略|规则|阈值|参与条件|筛选条件|选股标准)(?:建议|以后|统一)?"
    r"(?:调整为|改成|改为|设为|放宽|收紧|(?:应当|必须)(?!以|按|遵循|写入|记录|遵守))",
    re.I,
)


def has_policy(line: str) -> bool:
    # Count the original characters, but match the visible wording across emphasis.
    text = unicodedata.normalize("NFKC", line)
    return bool(POLICY.search(re.sub(r"[\s*_~`]+", "", text)))


def check_location(runtime: Path, repo: Path) -> Path:
    link, folder = runtime / "memory", repo / "memory"
    if (not link.is_symlink() or folder.is_symlink() or not folder.is_dir()
            or link.resolve() != folder.resolve()):
        raise ValueError("memory 软链或源目录异常")

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True)

    if git("check-ignore", "-q", "--no-index", "--", "memory/").returncode:
        raise ValueError("memory 目录未被 Git 忽略或无法核验")
    visible = git("ls-files", "--cached", "--others", "--exclude-standard", "--", "memory")
    if visible.returncode or visible.stdout:
        raise ValueError("memory 可能已被跟踪、未完全忽略或无法核验")
    return folder


def check_pages(folder: Path) -> str:
    pages = {}
    for name in (*LIMITS, "cues.md", *ARCHIVES):
        path = folder / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{name} 缺失或非普通文件")
        body = path.read_text(encoding="utf-8")
        if not body.strip():
            raise ValueError(f"{name} 为空")
        for line_no, line in enumerate(body.splitlines(), 1):
            if has_policy(line):
                raise ValueError(f"{name} 第 {line_no} 行疑似交易策略，请复核")
        pages[name] = body

    topics = len(re.findall(r"^###[ \t]+", pages["recent.md"], re.M))

    targets = {}
    sizes = []
    for name in ARCHIVES:
        body = pages[name]
        marks = list(ANCHOR.finditer(body))
        if len(marks) != body.count("<a id=") or len(marks) != len(re.findall(r"^## ", body, re.M)):
            raise ValueError(f"{name} 片段标题与锚点不对应")
        for i, mark in enumerate(marks):
            key = mark[1]
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            if key in targets or not body[mark.end():end].lstrip().startswith("## "):
                raise ValueError(f"{name} 片段锚点重复或缺少标题")
            targets[key] = f"{name}#{key}"
            sizes.append(end - mark.start())
    budgets = {name: (len(pages[name]), limit) for name, limit in LIMITS.items()}
    budgets["近期话题"] = (topics, TOPIC_LIMIT)
    budgets["最长两段"] = (sum(sorted(sizes, reverse=True)[:2]), RECALL_LIMIT)
    usage = "，".join(f"{key} {used}/{limit}" for key, (used, limit) in budgets.items())
    if any(used > limit for used, limit in budgets.values()):
        raise ValueError(f"记忆容量超限，{usage}")

    seen = set()
    for n, line in enumerate(pages["cues.md"].splitlines(), 1):
        if not line.startswith("- "):
            continue
        item = re.fullmatch(r"- \[([^]]+)\]\(([^)]+)\) · \S.*", line)
        if not item or item[1] in seen or targets.get(item[1]) != item[2]:
            raise ValueError(f"cues.md 第 {n} 行格式、重复或引用错误")
        seen.add(item[1])
    if seen != set(targets):
        raise ValueError("cues.md 有片段未收录")
    for name in LIMITS:
        for url in re.findall(r"\]\(([^)]+)\)", pages[name]):
            if url not in targets.values():
                raise ValueError(f"{name} 回忆引用失效或指向非记忆材料")
    return usage


def run(runtime: Path, repo: Path) -> int:
    try:
        usage = check_pages(check_location(runtime, repo))
    except ValueError as exc:
        print(f"[harness] memory 检查失败：{exc}", file=sys.stderr)
        return 2
    print(f"[harness] memory {usage}")
    print("[harness] memory 未检出疑似交易策略，语义仍须人工复核")
    return 0
