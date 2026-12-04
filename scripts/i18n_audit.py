"""UI 文案汉化审计。

AIHUB 前端没有引入 i18n 框架（CVAT 原版靠 t('...') + JSON 词表，
移植时直接内联成中文），所以"还有哪些没汉化"只能静态扫描源码。

用法：
  python scripts/i18n_audit.py             # 汇总 + 明细
  python scripts/i18n_audit.py --top 60    # 只列前 60 条
  python scripts/i18n_audit.py --area annotation  # 只看标注页

判定规则（尽量低误报）：
  1. 只看 packages/aihub-ui/src 下的 .tsx/.ts
  2. 命中 UI 文案常见位置：title/overlay/label/content/placeholder/
     okText/cancelText/description/message.xxx('...')/JSX 文本节点
  3. 字符串里必须有连续 2 个以上 ASCII 字母，且不含中文
  4. 排除技术性字段：className/style/key/id/type/data-*/aria-*/url/src/
     event/role/placement/size 等；排除纯标识符、路径、CSS、mime
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "packages" / "aihub-ui" / "src"

# 允许出现在"文案位"上的属性名
TEXT_ATTRS = (
    "title", "overlay", "label", "content", "placeholder", "okText", "cancelText",
    "description", "message", "text", "tooltip", "header", "alt", "confirmText",
    "titleText", "emptyText", "help",
)

ATTR_RE = re.compile(
    r"""(?P<attr>\b(?:%s)\b)\s*[:=]\s*(?P<q>['"`])(?P<val>(?:\\.|(?!\2).)*)(?P=q)"""
    % "|".join(TEXT_ATTRS),
    re.MULTILINE,
)

# JSX 文本节点：>文本<
JSX_TEXT_RE = re.compile(r">\s*(?P<val>[^<>{}\n][^<>{}\n]*?[A-Za-z]{2}[^<>{}\n]*?)\s*<")

# 明显是技术值，不是文案
TECH_RE = re.compile(
    r"""^(?:
        [a-z0-9_.\-/:%]+                          # 纯小写标识符/路径/URL
      | [A-Z_]+$                                  # 常量
      | [\d\s.,:+\-%]+$                           # 纯数字
      | (?:flex|block|inline|grid|absolute|relative|none|auto|center|left|right)
      | (?:px|em|rem|vh|vw|s|ms)$
    )""",
    re.VERBOSE,
)

HAS_LATIN_RE = re.compile(r"[A-Za-z]{2}")
HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

SKIP_FILES = {"index.d.ts"}


def is_candidate(value: str) -> bool:
    v = value.strip()
    if not v or len(v) > 160:
        return False
    if HAS_CJK_RE.search(v):
        return False
    if not HAS_LATIN_RE.search(v):
        return False
    # CSS / 技术串
    if any(ch in v for ch in "{};") or v.startswith("http") or v.startswith("/api"):
        return False
    # TypeScript 泛型/箭头函数的伪 JSX 命中，如 "CombinedState): Promise"
    if any(t in v for t in ("=>", "):", ") :", "Promise", "?.")) or v.startswith(","):
        return False
    if TECH_RE.match(v):
        return False
    # 单词但全小写且带下划线/驼峰：多半是枚举值
    if re.fullmatch(r"[a-z0-9_]+", v):
        return False
    return True


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    lines = text.splitlines()
    hits: list[tuple[int, str, str]] = []
    for m in ATTR_RE.finditer(text):
        val = m.group("val")
        if is_candidate(val):
            line_no = text.count("\n", 0, m.start()) + 1
            hits.append((line_no, m.group("attr"), val.strip()))
    for m in JSX_TEXT_RE.finditer(text):
        val = m.group("val")
        if is_candidate(val):
            line_no = text.count("\n", 0, m.start()) + 1
            hits.append((line_no, "jsx", val.strip()))
    del lines
    # 去重（同一行同一文案可能被两个正则命中）
    seen: set[tuple[int, str]] = set()
    unique = []
    for line_no, kind, val in hits:
        k = (line_no, val)
        if k in seen:
            continue
        seen.add(k)
        unique.append((line_no, kind, val))
    return sorted(unique)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=40, help="明细展示条数")
    ap.add_argument("--area", default="", help="只看路径含该关键字的文件，如 annotation")
    args = ap.parse_args()

    files = [
        p for p in SRC.rglob("*")
        if p.suffix in {".tsx", ".ts"} and p.name not in SKIP_FILES and "node_modules" not in p.parts
    ]
    if args.area:
        files = [p for p in files if args.area in str(p.relative_to(SRC)).lower()]

    per_file: Counter[str] = Counter()
    samples: list[tuple[str, int, str, str]] = []
    total = 0
    for p in files:
        hits = scan_file(p)
        if not hits:
            continue
        rel = p.relative_to(SRC).as_posix()
        per_file[rel] = len(hits)
        total += len(hits)
        for line_no, kind, val in hits:
            samples.append((rel, line_no, kind, val))

    print(f"扫描文件 {len(files)} 个，疑似未汉化文案 {total} 条，涉及 {len(per_file)} 个文件\n")
    print("== 待汉化最多的文件 ==")
    for rel, cnt in per_file.most_common(args.top):
        print(f"{cnt:4d}  {rel}")

    print("\n== 明细（前 %d 条）==" % args.top)
    for rel, line_no, kind, val in samples[: args.top]:
        shown = val.replace("\n", " ")[:70]
        print(f"{rel}:{line_no}  [{kind}] {shown}")


if __name__ == "__main__":
    main()
