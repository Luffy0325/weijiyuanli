#!/usr/bin/env python3
"""Validate STM32 exercises, build the quiz and persist progress."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import threading
from pathlib import Path

QUIZ_DIR = Path(__file__).resolve().parent
REPO_ROOT = QUIZ_DIR.parent.parent
REVIEW_DIR = REPO_ROOT / "notes" / "review"

BANK_DIR = QUIZ_DIR / "bank"
BANK_BASIC_DIR = QUIZ_DIR / "bank_basic"
BANK_TF_DIR = QUIZ_DIR / "bank_tf"
CODE_BANK_DIR = QUIZ_DIR / "code_bank"
TEMPLATE_PATH = QUIZ_DIR / "template.html"
OUT_HTML = QUIZ_DIR / "stm32_quiz.html"
OUT_SUMMARY = QUIZ_DIR / "题库总表.md"
OUT_SUMMARY_BASIC = QUIZ_DIR / "题库总表_基础套.md"
OUT_SUMMARY_TF = QUIZ_DIR / "题库总表_判断题.md"
OUT_SUMMARY_CODE = QUIZ_DIR / "题库总表_代码题.md"
TRASH_PATH = QUIZ_DIR / ".deleted_trash.json"
PROGRESS_PATH = QUIZ_DIR / "quiz_progress.json"
PROGRESS_BAK_PATH = QUIZ_DIR / "quiz_progress.bak.json"
PLACEHOLDER = "__QUIZ_DATA_PLACEHOLDER__"

CHAPTER_SPECS = [
    ("01", "01_基础知识.md", "第1章 微机基础知识"),
    ("02", "02_Cortex-M3处理器.md", "第2章 ARM Cortex-M3 处理器"),
    ("03", "03_STM32控制器.md", "第3章 STM32 嵌入式微控制器"),
    ("05", "05_ARM微控制器开发.md", "第5章 ARM 微控制器开发过程"),
    ("06", "06_GPIO.md", "第6章 GPIO 通用输入/输出接口"),
    ("07", "07_中断和事件.md", "第7章 中断和事件"),
    ("08", "08_定时器.md", "第8章 定时器"),
    ("09", "09_串行通信.md", "第9章 串行通信"),
]
SPEC_BY_FILE = {fname: (code, name) for code, fname, name in CHAPTER_SPECS}
SPEC_BY_CODE = {code: (fname, name) for code, fname, name in CHAPTER_SPECS}

QUIZ_SETS = [
    {
        "id": "set1",
        "name": "套题一 · 进阶综合",
        "subtitle": "考纲重难点 + 模拟卷综合应用",
        "dir": BANK_DIR,
        "id_prefix": "CH",
        "type": "mcq",
        "summary_path": OUT_SUMMARY,
        "summary_title": "STM32 微机原理刷题题库总表（套题一 · 进阶综合）",
    },
    {
        "id": "set2",
        "name": "套题二 · 基础直白",
        "subtitle": "讲义核心概念直问 + 基础计算",
        "dir": BANK_BASIC_DIR,
        "id_prefix": "B",
        "type": "mcq",
        "summary_path": OUT_SUMMARY_BASIC,
        "summary_title": "STM32 微机原理刷题题库总表（套题二 · 基础直白）",
    },
    {
        "id": "set3",
        "name": "套题三 · 判断辨析",
        "subtitle": "讲义核心概念正误判断 · 简单到中等",
        "dir": BANK_TF_DIR,
        "id_prefix": "TF",
        "type": "tf",
        "summary_path": OUT_SUMMARY_TF,
        "summary_title": "STM32 微机原理刷题题库总表（套题三 · 判断题）",
    },
]
SET_BY_ID = {s["id"]: s for s in QUIZ_SETS}
SET_BY_PREFIX = {s["id_prefix"]: s for s in QUIZ_SETS}
PROGRESS_IDS = set(SET_BY_ID) | {"code"}
CODE_ID = re.compile(r"CODE-[0-9]{2}")
CODE_MODES = ("std", "reg")

ALLOWED_TAGS = {"概念", "原填空", "计算", "代码", "易错"}

FORBIDDEN_OPTION_PATTERNS = [
    re.compile(r"以上(?:均|都|全|全部)(?:正确|错误|不对|不准确|成立|对|错)"),
    re.compile(r"上述(?:均|都|全|全部)(?:正确|错误|不对|对|错)"),
    re.compile(r"(?:^|[^A-Za-z])(?:仅\s*)?[A-D]\s*[和与及、]\s*[A-D](?:$|[^A-Za-z0-9])"),
    re.compile(r"前两项|后两项"),
]

FORBIDDEN_OUT_OF_SCOPE_PATTERNS = [
    ("原码/反码/补码旧编码", re.compile(r"(?:原码|反码|补码|BCD码|8421码)")),
    ("51/STC15单片机", re.compile(r"(?:STC15|8051|AT89C51)")),
    ("考纲外外设编程或PWM占空比/捕获公式", re.compile(r"(?:FSMC_|SPI_Init|I2C_Init|ADC_Init|DMA_Init|DAC_Init|PWM\s*占空比|捕获/比较公式|输入捕获计算)")),
    ("BASEPRI 0x40 争议题", re.compile(r"BASEPRI.{0,20}0x40|0x40.{0,20}BASEPRI", re.IGNORECASE)),
]

TAG_RE = re.compile(r"^- \*\*标签\*\*：(.+)$")
SOURCE_RE = re.compile(r"^- \*\*来源\*\*：(.+)$")
OPT_RE = re.compile(r"^- ([A-D])\.\s+(.+)$")
ANS_RE = re.compile(r"^- \*\*答案\*\*：\s*([A-D])\s*$")
TF_ANS_RE = re.compile(r"^- \*\*答案\*\*：\s*(正确|错误)\s*$")
TF_OPTIONS = {"T": "正确", "F": "错误"}
EXP_RE = re.compile(r"^- \*\*解析\*\*：(.+)$")
ASM_FENCE_RE = re.compile(r"```asm\b", re.IGNORECASE)
LATEX_DOLLAR_RE = re.compile(r"\$[^$\n]+\$")
TRAILING_NOTE_RE = re.compile(r"（(?:融合|对应|教材|自测|模拟卷|PPT)[^（）]*）\s*$")

_MUTATION_LOCK = threading.Lock()
_REVIEW_INDEX_CACHE: dict[str, list[dict]] | None = None


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def _normalize_heading_title(title: str) -> str:
    s = title.strip()
    s = re.sub(r"【[^】]*】", "", s)
    s = s.replace("★", "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _strip_outer_parens(title: str) -> str:
    return re.sub(r"（[^（）]*）\s*$", "", title).strip()


def _load_review_heading_index() -> dict[str, list[dict]]:
    global _REVIEW_INDEX_CACHE
    if _REVIEW_INDEX_CACHE is not None:
        return _REVIEW_INDEX_CACHE

    index: dict[str, list[dict]] = {}
    if not REVIEW_DIR.exists():
        _REVIEW_INDEX_CACHE = index
        return index

    for md_path in sorted(REVIEW_DIR.glob("*.md")):
        if md_path.name == "REVIEW_PROGRESS.md":
            continue
        entries: list[dict] = []
        for line_no, line in enumerate(md_path.read_text(encoding="utf-8").splitlines(), start=1):
            m = re.match(r"^(#{2,4})\s+(.+)$", line)
            if not m:
                continue
            level = len(m.group(1))
            raw_title = m.group(2).strip()
            clean_title = _normalize_heading_title(raw_title)
            no_paren = _strip_outer_parens(clean_title)
            entries.append(
                {
                    "level": level,
                    "line": line_no,
                    "raw": raw_title,
                    "clean": clean_title,
                    "no_paren": no_paren,
                    "raw_key": normalize_text(raw_title),
                    "clean_key": normalize_text(clean_title),
                    "no_paren_key": normalize_text(no_paren),
                }
            )
        index[md_path.name] = entries

    _REVIEW_INDEX_CACHE = index
    return index


def _heading_matches(entry: dict, seg: str) -> bool:
    candidates = [seg.strip()]
    stripped_note = TRAILING_NOTE_RE.sub("", seg.strip()).strip()
    if stripped_note and stripped_note not in candidates:
        candidates.append(stripped_note)

    for cand in candidates:
        clean_cand = _normalize_heading_title(cand)
        keys = {normalize_text(cand), normalize_text(clean_cand)}
        no_p = _strip_outer_parens(clean_cand)
        if no_p:
            keys.add(normalize_text(no_p))
        if keys & {entry["raw_key"], entry["clean_key"], entry["no_paren_key"]}:
            return True
    return False


def _validate_single_ref_path(clause: str, review_index: dict[str, list[dict]]) -> str | None:
    parts = [p.strip() for p in clause.split(">")]
    if len(parts) < 2:
        return f"来源路径缺少 `文件名.md > 标题` 层级: {clause}"

    fname = parts[0]
    if fname not in review_index:
        return f"来源文件不存在于 notes/review/: {fname}"

    entries = review_index[fname]
    headings = parts[1:]
    # Strip trailing parenthetical exam note on the final segment if present
    start_idx = 0
    end_limit = len(entries)
    prev_level = 0

    for seg in headings:
        if not seg:
            return f"来源路径包含空标题段: {clause}"
        matched_idx = None
        for idx in range(start_idx, end_limit):
            ent = entries[idx]
            if prev_level and ent["level"] <= prev_level:
                break
            if _heading_matches(ent, seg):
                matched_idx = idx
                break
        if matched_idx is None:
            return f"在 `{fname}` 中未找到匹配标题 `{seg}`（完整来源: {clause}）"
        prev_level = entries[matched_idx]["level"]
        start_idx = matched_idx + 1
        # Narrow end_limit to the end of this matched heading's subtree
        next_limit = end_limit
        for j in range(start_idx, end_limit):
            if entries[j]["level"] <= prev_level:
                next_limit = j
                break
        end_limit = next_limit

    return None


def validate_source_citation(source_raw: str) -> list[str]:
    if not source_raw or source_raw in {"教材", "见教材"}:
        return ["`- **来源**：` 缺失或过于笼统"]

    review_index = _load_review_heading_index()
    if not review_index:
        return ["无法读取 notes/review/ 讲义目录以校验来源"]

    clauses = [c.strip() for c in source_raw.split("；") if c.strip()]
    if not clauses:
        return ["`- **来源**：` 为空"]

    errs: list[str] = []
    first_err = _validate_single_ref_path(clauses[0], review_index)
    if first_err:
        errs.append(first_err)

    for extra in clauses[1:]:
        body = extra[2:].strip() if extra.startswith("另见") else extra
        if ">" in body or body.endswith(".md"):
            e = _validate_single_ref_path(body, review_index)
            if e:
                errs.append(e)
        elif not re.match(r"^(?:对应|融合|教材习题|自测|模拟卷|PPT)", body):
            errs.append(f"附加来源格式无法识别（应为 `另见 文件名.md > 标题` 或 `对应/融合...`）: {extra}")

    return errs


def atomic_write_text(path: Path, content: str) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


def _header_regex(id_prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^##\s+({re.escape(id_prefix)}(\d{{2}})-(\d{{3}}))\s*$")


def parse_chapter_file(
    path: Path,
    expected_code: str | None = None,
    id_prefix: str = "CH",
    allow_empty: bool = False,
    check_source: bool = True,
    question_type: str = "mcq",
) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    if not path.exists():
        return [], [f"文件不存在: {path}"]

    is_tf = question_type == "tf"
    header_re = _header_regex(id_prefix)
    lines = path.read_text(encoding="utf-8").splitlines()
    blocks: list[tuple[int, str, str, str, list[str]]] = []
    cur_header: tuple[int, str, str, str, list[str]] | None = None

    for idx, line in enumerate(lines, start=1):
        m = header_re.match(line)
        if m:
            if cur_header is not None:
                blocks.append(cur_header)
            cur_header = (idx, m.group(1), m.group(2), m.group(3), [])
        elif is_tf and line.startswith("## "):
            errors.append(f"{path.name}:{idx}: 判断题题号应为 {id_prefix}xx-nnn，实际为 {line}")
        elif cur_header is not None:
            cur_header[4].append(line)
    if cur_header is not None:
        blocks.append(cur_header)

    if not blocks:
        if not allow_empty and not errors:
            errors.append(f"{path.name}: 未解析到任何 `## {id_prefix}xx-nnn` 题目块")
        return [], errors

    questions: list[dict] = []
    seen_ids: set[str] = set()
    for line_no, qid, ch_code, _num_str, body in blocks:
        loc = f"{path.name}:{line_no} ({qid})"
        if expected_code and ch_code != expected_code:
            errors.append(f"{loc}: 章节号 {id_prefix}{ch_code} 与文件所属章节 {id_prefix}{expected_code} 不一致")
        if qid in seen_ids:
            errors.append(f"{loc}: 题号重复")
        seen_ids.add(qid)

        tags_raw = None
        source_raw = None
        options = dict(TF_OPTIONS) if is_tf else {}
        answer: str | None = None
        explanation_lines: list[str] = []
        stem_lines: list[str] = []
        stage = "meta"

        for b_line in body:
            if stage == "meta":
                tm = TAG_RE.match(b_line)
                if tm:
                    tags_raw = tm.group(1).strip()
                    continue
                sm = SOURCE_RE.match(b_line)
                if sm:
                    source_raw = sm.group(1).strip()
                    stage = "stem"
                    continue
                if b_line.strip() == "":
                    continue
                stage = "stem"

            if is_tf:
                if re.match(r"^- [A-D]\.", b_line):
                    errors.append(f"{loc}: 判断题不能包含 A/B/C/D 选项行")
                    continue
                if b_line.startswith("- **答案**"):
                    am = TF_ANS_RE.match(b_line)
                    if not am:
                        errors.append(f"{loc}: 判断题答案只能是正确或错误: {b_line}")
                    elif answer is not None:
                        errors.append(f"{loc}: 判断题答案重复")
                    else:
                        answer = "T" if am.group(1) == "正确" else "F"
                        stage = "post"
                    continue
                if b_line.startswith("- **解析**") and (stage != "post" or explanation_lines):
                    errors.append(f"{loc}: 判断题解析应在答案之后且只能出现一次")
                    continue

            if stage == "stem":
                om = None if is_tf else OPT_RE.match(b_line)
                if om:
                    options[om.group(1)] = om.group(2).strip()
                    stage = "opts"
                    continue
                stem_lines.append(b_line)
            elif stage == "opts":
                om = OPT_RE.match(b_line)
                if om:
                    key = om.group(1)
                    if key in options:
                        errors.append(f"{loc}: 选项 {key} 重复")
                    options[key] = om.group(2).strip()
                    continue
                am = ANS_RE.match(b_line)
                if am:
                    answer = am.group(1)
                    stage = "post"
                    continue
                if b_line.strip() != "":
                    errors.append(f"{loc}: 选项区出现未识别行: {b_line}")
            elif stage == "post":
                em = EXP_RE.match(b_line)
                if em and not explanation_lines:
                    explanation_lines.append(em.group(1).strip())
                elif is_tf and not explanation_lines and b_line.strip():
                    errors.append(f"{loc}: 答案后应为解析，实际为: {b_line}")
                elif explanation_lines and b_line.strip() != "" and not b_line.startswith("---"):
                    explanation_lines.append(b_line)

        if not tags_raw:
            errors.append(f"{loc}: 缺少 `- **标签**：...`")
            tags = []
        else:
            tags = [t.strip() for t in re.split(r"[,，]", tags_raw) if t.strip()]
            if not (1 <= len(tags) <= 3):
                errors.append(f"{loc}: 标签数量应为 1~3 个，实际为 {tags}")
            bad_tags = [t for t in tags if t not in ALLOWED_TAGS]
            if bad_tags:
                errors.append(f"{loc}: 存在非法标签 {bad_tags}，允许值为 {sorted(ALLOWED_TAGS)}")

        if check_source:
            for src_err in validate_source_citation(source_raw or ""):
                errors.append(f"{loc}: {src_err}")
        elif not source_raw or source_raw in {"教材", "见教材"}:
            errors.append(f"{loc}: `- **来源**：` 缺失或过于笼统")

        stem = "\n".join(stem_lines).strip()
        if not stem:
            errors.append(f"{loc}: 题干为空")
        if stem.count("```") % 2 != 0:
            errors.append(f"{loc}: 题干中代码块反引号未成对闭合")
        if ASM_FENCE_RE.search(stem):
            errors.append(f"{loc}: 不允许出现汇编代码阅读题（检测到 ```asm）")

        if is_tf:
            if answer is None:
                errors.append(f"{loc}: 缺少有效的判断题答案（正确或错误）")
        elif set(options.keys()) != {"A", "B", "C", "D"}:
            errors.append(f"{loc}: 选项必须恰好包含 A/B/C/D，实际为 {sorted(options.keys())}")
        else:
            norm_opts = [normalize_text(options[k]) for k in ("A", "B", "C", "D")]
            if len(set(norm_opts)) != 4:
                errors.append(f"{loc}: A/B/C/D 存在重复或空白选项")
            for k, val in options.items():
                if not val:
                    errors.append(f"{loc}: 选项 {k} 为空")
                for pat in FORBIDDEN_OPTION_PATTERNS:
                    if pat.search(val):
                        errors.append(f"{loc}: 选项 {k} 包含依赖固定顺序的禁用表述 ({val})")

        if not is_tf and answer not in {"A", "B", "C", "D"}:
            errors.append(f"{loc}: 缺少或非法的 `- **答案**：<A-D>`")

        explanation = "\n".join(explanation_lines).strip()
        if len(explanation) < (12 if is_tf else 8):
            errors.append(f"{loc}: 解析过短或缺失")

        combined = "\n".join([stem, *options.values(), explanation])
        if ASM_FENCE_RE.search(combined):
            errors.append(f"{loc}: 不允许出现汇编代码片段（检测到 ```asm）")
        if (is_tf or id_prefix == "B") and LATEX_DOLLAR_RE.search(combined):
            errors.append(f"{loc}: {'判断题' if is_tf else '套题二'}不允许包含未渲染的 LaTeX `$...$` 公式，请改用普通文本或反引号")
        for label, pat in FORBIDDEN_OUT_OF_SCOPE_PATTERNS:
            if pat.search(combined):
                errors.append(f"{loc}: 疑似出现考纲禁区关键词 [{label}]")

        questions.append(
            {
                "id": qid,
                "type": question_type,
                "fp": hashlib.sha1(normalize_text(stem).encode("utf-8")).hexdigest()[:12],
                "chapter": ch_code,
                "tags": tags,
                "source": source_raw or "",
                "stem": stem,
                "options": options,
                "answer": answer if is_tf else answer or "A",
                "explanation": explanation,
            }
        )

    seen_stems: dict[str, str] = {}
    for q in questions:
        norm_stem = normalize_text(q["stem"])
        if norm_stem in seen_stems:
            errors.append(f"{path.name}: {q['id']} 与 {seen_stems[norm_stem]} 题干完全重复")
        else:
            seen_stems[norm_stem] = q["id"]

    return questions, errors


def write_summary_md(set_cfg: dict, chapters_meta: list[dict], questions: list[dict]) -> None:
    rel_dir = set_cfg["dir"].name
    is_tf = set_cfg.get("type") == "tf"
    lines = [
        f"# {set_cfg['summary_title']}",
        "",
        f"> 由 `build_quiz.py` 自动从 `{rel_dir}/*.md` 汇总生成，共 **{len(questions)}** 题。请勿手动编辑本文件。",
        "",
        "## 章节分布",
        "",
        "| 章节 | 题数 | 正确 / 错误分布 |" if is_tf else "| 章节 | 题数 | 原填空占比 |",
        "| :--- | :---: | :---: |",
    ]
    for ch in chapters_meta:
        ch_qs = [q for q in questions if q["chapter"] == ch["code"]]
        if is_tf:
            true_count = sum(q["answer"] == "T" for q in ch_qs)
            distribution = f"{true_count} / {len(ch_qs) - true_count}"
        else:
            distribution = f"{sum('原填空' in q['tags'] for q in ch_qs)} 题"
        lines.append(f"| {ch['name']} | {len(ch_qs)} | {distribution} |")

    lines.extend(["", "## 全部题目清单", ""])
    current_ch = None
    for q in questions:
        if q["chapter"] != current_ch:
            current_ch = q["chapter"]
            ch_name = next(c["name"] for c in chapters_meta if c["code"] == current_ch)
            lines.extend([f"### {ch_name}", ""])
        tags_str = ", ".join(q["tags"])
        lines.extend(
            [
                f"#### {q['id']}",
                f"- **标签**：{tags_str}",
                f"- **来源**：{q['source']}",
                "",
                q["stem"],
                "",
            ]
        )
        if not is_tf:
            lines.extend(f"- {key}. {q['options'][key]}" for key in "ABCD")
        answer = TF_OPTIONS[q["answer"]] if is_tf else q["answer"]
        lines.extend([f"- **答案**：{answer}", f"- **解析**：{q['explanation']}", ""])

    path = set_cfg["summary_path"]
    content = "\n".join(lines)
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        path.write_text(content, encoding="utf-8")


def _set_total(cfg: dict) -> int:
    total = 0
    for code, fname, _ in CHAPTER_SPECS:
        path = cfg["dir"] / fname
        if path.exists():
            qs, _ = parse_chapter_file(
                path, expected_code=code, id_prefix=cfg["id_prefix"], question_type=cfg["type"],
                allow_empty=True, check_source=False,
            )
            total += len(qs)
    return total


def get_set_stats() -> list[dict]:
    return [
        {"id": cfg["id"], "name": cfg["name"], "total": _set_total(cfg)}
        for cfg in QUIZ_SETS if cfg["dir"].exists()
    ]


_C_TOKEN = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/""")
_NUMBER = r"(0[xX][0-9a-fA-F]+|[0-9]+)[uUlL]*"
_CONST_EXPR = re.compile(rf"(?<![\w.]){_NUMBER}\s*(<<|-)\s*{_NUMBER}(?![\w.])")


def normalize_c_code_candidates(code: str) -> list[str]:
    """Keep the original spelling and a second spelling with simple integer expressions folded."""
    def fold(m):
        left, op, right = m.groups()
        a, b = (int(v, 16 if v.lower().startswith("0x") else 10) for v in (left, right))
        if op == "<<":
            return str(a << b) if b < 32 else m.group()
        return str(a - b)

    clean = _C_TOKEN.sub(lambda m: " " if m[0].startswith("/") else m[0], code)
    clean = re.sub(r"\s+", " ", clean).strip()
    folded = _CONST_EXPR.sub(fold, clean)
    return [clean] if folded == clean else [clean, folded]


def _require_text(obj, names):
    if not isinstance(obj, dict):
        raise ValueError("应为对象")
    for key in names.split():
        if not isinstance(obj.get(key), str) or not obj[key].strip():
            raise ValueError(f"{key} 必须为非空字符串")


def _array(obj, key, minimum=1, strings=False):
    items = obj.get(key)
    if not isinstance(items, list) or len(items) < minimum:
        raise ValueError(f"{key} 必须是至少含 {minimum} 项的数组")
    if strings and not all(isinstance(v, str) and v.strip() for v in items):
        raise ValueError(f"{key} 必须包含非空字符串")
    return items


def _check_c_braces(code: str) -> None:
    depth = 0
    for ch in _C_TOKEN.sub("", code):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                raise ValueError("referenceCode 大括号不平衡，多出右大括号")
    if depth:
        raise ValueError("referenceCode 大括号不平衡，缺少右大括号")


def _check_code_step(step, mode):
    _require_text(step, "id title goal contextNote placeholder guideHint referenceCode passExplain")
    _check_c_braces(step["referenceCode"])
    hint = step.get("codeHint")
    _require_text(hint, "summary")
    for item in _array(hint, "items"):
        _require_text(item, "name role usage " + ("signature" if mode == "std" else "bitDiagram bits value"))

    candidates = normalize_c_code_candidates(step["referenceCode"])

    def matches(pattern):
        regex = re.compile(pattern, re.ASCII)
        return any(regex.search(code) for code in candidates)

    for check in _array(step, "checks"):
        _require_text(check, "label failHint")
        if not ("anyOf" in check or "allOf" in check):
            raise ValueError("checks 缺少 anyOf / allOf")
        for key, test in (("anyOf", any), ("allOf", all)):
            if key in check:
                hits = [matches(p) for p in _array(check, key, strings=True)]
                if not test(hits):
                    raise ValueError(f"referenceCode 未通过 {key}「{check['label']}」")
    for rule in _array(step, "forbid", 0):
        _require_text(rule, "pattern message")
        if matches(rule["pattern"]):
            raise ValueError(f"referenceCode 触发禁用规则「{rule['message']}」")


def _validate_code_question(q, check_source):
    _require_text(q, "id title category categoryLabel chapter chapterName difficulty source summary problem flowPrompt flowHint")
    if not CODE_ID.fullmatch(q["id"]):
        raise ValueError("题号应为 CODE-xx")
    if q["chapter"] not in SPEC_BY_CODE:
        raise ValueError("章节号不在考纲内")
    if q["category"] not in ("homework", "textbook", "mock_exams"):
        raise ValueError("未知代码题分类")
    if check_source:
        errors = validate_source_citation(q["source"])
        if errors:
            raise ValueError("；".join(errors))
    content = json.dumps(q, ensure_ascii=False)
    if ASM_FENCE_RE.search(content) or re.search(r"(?<![a-zA-Z])(?:SPI|I2C|ADC|DAC|DMA|FSMC|PWM)|输入捕获", content):
        raise ValueError("含考纲外内容")
    for label, pattern in FORBIDDEN_OUT_OF_SCOPE_PATTERNS:
        if pattern.search(content):
            raise ValueError(f"含考纲外内容 {label}")
    _array(q, "hardwareNotes", strings=True)
    seen = set()
    for flow in _array(q, "flowSteps", 3):
        _require_text(flow, "id title detail whyOrder")
        if flow["id"] in seen:
            raise ValueError("flowSteps 编号重复")
        seen.add(flow["id"])
    if not isinstance(q.get("modes"), dict) or set(q["modes"]) != set(CODE_MODES):
        raise ValueError("modes 必须包含 std 和 reg 两条路线")
    for mode, route in q["modes"].items():
        _require_text(route, "label summary overviewTips fileTemplate fullReferenceCode")
        _array(route, "pitfalls", strings=True)
        steps = _array(route, "steps")
        template = route["fileTemplate"]
        markers = [f"/* __STEP_{i}__ */" for i in range(1, len(steps) + 1)]
        marker_pattern = r"/\* __STEP_[0-9]+__ \*/"
        if re.sub(marker_pattern, "", template).strip():
            raise ValueError(f"{mode} fileTemplate 不允许预填非占位代码")
        if re.findall(marker_pattern, template) != markers:
            raise ValueError(f"{mode} 占位符必须和 steps 一一对应")
        for i, (marker, step) in enumerate(zip(markers, steps), 1):
            try:
                _check_code_step(step, mode)
                if step["id"] != f"{mode}-{i}":
                    raise ValueError("步骤 ID 与路线或序号不符")
            except (ValueError, re.error, OverflowError) as exc:
                raise ValueError(f"{mode}-{i} {exc}") from exc
            template = template.replace(marker, step["referenceCode"])
        if template.split() != route["fullReferenceCode"].split():
            raise ValueError(f"{mode} 模板填入参考答案后与 fullReferenceCode 不一致")


def load_code_bank(paths=None, check_source=True):
    files = sorted(CODE_BANK_DIR.glob("*.json") if paths is None else paths)
    if not files:
        return [], ["code_bank 缺少 JSON 题库"]
    bank, errors, seen = [], [], set()
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, list) or not data:
                raise ValueError("顶层必须是非空题目数组")
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        questions = []
        for i, q in enumerate(data, 1):
            try:
                _validate_code_question(q, check_source)
                if q["id"] in seen:
                    raise ValueError("题号重复")
                seen.add(q["id"])
                questions.append(q)
            except ValueError as exc:
                qid = q.get("id", i) if isinstance(q, dict) else i
                errors.append(f"{path.name} ({qid}): {exc}")
        bank.extend(sorted(questions, key=lambda item: item["id"]))
    return bank, errors


def write_code_summary(bank):
    lines = ["# STM32 代码编写题库总表", "", f"共 {len(bank)} 题。步骤数按固件库 / 寄存器顺序列出。", "",
             "| 题号 | 来源 | 章节 | 难度 | 题目 | 步骤数 | 讲义定位 |", "|---|---|---|---|---|---|---|"]
    for q in bank:
        counts = " / ".join(str(len(q["modes"][m]["steps"])) for m in CODE_MODES)
        lines.append(f"| {q['id']} | {q['categoryLabel']} | {q['chapterName']} | {q['difficulty']} | "
                     f"{q['title']} | {counts} | {q['source']} |")
    OUT_SUMMARY_CODE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _set_duplicate_errors(set_id: str, questions: list[dict]) -> list[str]:
    errors = []
    seen_ids = set()
    seen_stems = {}
    for q in questions:
        if q["id"] in seen_ids:
            errors.append(f"[{set_id}] 全套题号重复: {q['id']}")
        seen_ids.add(q["id"])
        stem = normalize_text(q["stem"])
        if stem in seen_stems:
            errors.append(f"[{set_id}] 跨章题干重复: {q['id']} 与 {seen_stems[stem]}")
        seen_stems[stem] = q["id"]
    return errors


def build_all(allow_empty_chapter: bool = False, check_source: bool = True) -> int:
    if not TEMPLATE_PATH.exists():
        print(f"[ERROR] 缺少前端模板: {TEMPLATE_PATH}", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    built_sets: list[tuple[dict, list[dict], list[dict]]] = []

    for set_cfg in QUIZ_SETS:
        set_dir: Path = set_cfg["dir"]
        if set_cfg["id"] != "set1" and not set_dir.exists():
            continue

        set_questions: list[dict] = []
        chapters_meta: list[dict] = []
        for code, fname, name in CHAPTER_SPECS:
            fpath = set_dir / fname
            qs, errs = parse_chapter_file(
                fpath,
                expected_code=code,
                id_prefix=set_cfg["id_prefix"],
                allow_empty=allow_empty_chapter,
                check_source=check_source,
                question_type=set_cfg["type"],
            )
            all_errors.extend(f"[{set_cfg['id']}] {e}" for e in errs)
            set_questions.extend(qs)
            chapters_meta.append({"code": code, "name": name, "count": len(qs)})

        all_errors.extend(_set_duplicate_errors(set_cfg["id"], set_questions))
        built_sets.append((set_cfg, chapters_meta, set_questions))

    code_bank, code_errors = load_code_bank(check_source=check_source)
    all_errors.extend(code_errors)
    if all_errors:
        print(f"[FAILED] 共发现 {len(all_errors)} 处错误：", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    mcq_total = sum(len(qs) for cfg, _, qs in built_sets if cfg["type"] == "mcq")
    tf_total = sum(len(qs) for cfg, _, qs in built_sets if cfg["type"] == "tf")
    sets_payload = [
        {
            "id": cfg["id"],
            "type": cfg["type"],
            "name": cfg["name"],
            "subtitle": cfg["subtitle"],
            "chapters": ch_meta,
            "questions": qs,
        }
        for cfg, ch_meta, qs in built_sets
    ]

    payload = {
        "meta": {"version": 3, "defaultSet": "set1", "total": mcq_total + tf_total, "codeTotal": len(code_bank)},
        "sets": sets_payload,
        "codeBank": code_bank,
    }
    json_str = json.dumps(payload, ensure_ascii=False).replace("</script>", "<\\/script>")

    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        print(f"[ERROR] 模板缺少占位符 {PLACEHOLDER}", file=sys.stderr)
        return 1

    OUT_HTML.write_text(template.replace(PLACEHOLDER, json_str, 1), encoding="utf-8")
    summary_names: list[str] = []
    for cfg, ch_meta, qs in built_sets:
        write_summary_md(cfg, ch_meta, qs)
        summary_names.append(f"{cfg['summary_path'].name}({len(qs)}题)")

    write_code_summary(code_bank)
    summary_names.append(f"{OUT_SUMMARY_CODE.name}({len(code_bank)}题)")
    print(f"[OK] 校验通过！共 {mcq_total} 道选择题、{tf_total} 道判断题、{len(code_bank)} 道代码题 -> 已生成 {OUT_HTML.name} 与 {' / '.join(summary_names)}")
    return 0


def _resolve_set_for_id(qid: str, set_id: str | None = None) -> tuple[dict, str]:
    raw_id = str(qid).strip()
    if set_id:
        if set_id not in SET_BY_ID:
            raise KeyError(f"未知套题 ID: {set_id}")
        cfg = SET_BY_ID[set_id]
        prefix = cfg["id_prefix"]
        m = re.match(rf"^{re.escape(prefix)}(\d{{2}})-(\d{{3}})$", raw_id)
        if not m:
            raise ValueError(f"题号 {raw_id} 与套题 {set_id} 前缀 `{prefix}` 不匹配")
        return cfg, m.group(1)

    for prefix, cfg in SET_BY_PREFIX.items():
        m = re.match(rf"^{re.escape(prefix)}(\d{{2}})-(\d{{3}})$", raw_id)
        if m:
            return cfg, m.group(1)
    raise ValueError(f"非法题号格式: {qid}")


def _split_raw_blocks(text: str, id_prefix: str) -> tuple[str, list[tuple[str, str]]]:
    matches = list(re.finditer(rf"(?m)^##\s+({re.escape(id_prefix)}\d{{2}}-\d{{3}})\s*$", text))
    if not matches:
        return text, []
    preamble = text[: matches[0].start()]
    blocks: list[tuple[str, str]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        blocks.append((m.group(1), text[m.start() : end]))
    return preamble, blocks


def _load_trash() -> list[dict]:
    if not TRASH_PATH.exists():
        return []
    try:
        data = json.loads(TRASH_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_trash(entries: list[dict]) -> None:
    atomic_write_text(TRASH_PATH, json.dumps(entries, ensure_ascii=False, indent=2))


def _write_bank_edit(path, old_text, new_text, old_trash, new_trash, *, deleting):
    if deleting:
        _save_trash(new_trash)
    try:
        atomic_write_text(path, new_text)
        if build_all(allow_empty_chapter=True, check_source=False) != 0:
            raise RuntimeError("修改题库后重建校验失败")
        if not deleting:
            _save_trash(new_trash)
    except Exception:
        atomic_write_text(path, old_text)
        if deleting:
            _save_trash(old_trash)
        if build_all(allow_empty_chapter=True, check_source=False) != 0:
            raise RuntimeError("题库原文件已恢复，网页重建失败")
        raise


def delete_question_by_id(qid: str, set_id: str | None = None) -> dict:
    """Remove a question block from the target set's Markdown file, back up to .deleted_trash.json, and rebuild outputs."""
    cfg, code = _resolve_set_for_id(qid, set_id=set_id)
    if code not in SPEC_BY_CODE:
        raise KeyError(f"未知章节号: {cfg['id_prefix']}{code}")

    fname, _ = SPEC_BY_CODE[code]
    fpath = cfg["dir"] / fname
    if not fpath.exists():
        raise LookupError(f"题库文件不存在: {fpath}")

    with _MUTATION_LOCK:
        old_text = fpath.read_text(encoding="utf-8")
        preamble, blocks = _split_raw_blocks(old_text, cfg["id_prefix"])
        removed_raw = None
        kept_blocks: list[str] = []
        for bid, btext in blocks:
            if bid == qid and removed_raw is None:
                removed_raw = btext
            else:
                kept_blocks.append(btext)

        if removed_raw is None:
            raise LookupError(f"题库中未找到题目 {qid}")

        new_text = preamble + "".join(kept_blocks)
        if not new_text.endswith("\n"):
            new_text += "\n"

        trash = _load_trash()
        new_trash = trash + [
            {
                "id": qid,
                "set": cfg["id"],
                "chapter": code,
                "filename": fname,
                "raw_block": removed_raw,
                "deleted_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
        ]
        _write_bank_edit(fpath, old_text, new_text, trash, new_trash, deleting=True)
        return {"ok": True, "id": qid, "setId": cfg["id"], "total": _set_total(cfg)}


def restore_question_by_id(qid: str, set_id: str | None = None) -> dict:
    """Restore the most recently deleted block for qid from .deleted_trash.json and rebuild outputs."""
    cfg, code = _resolve_set_for_id(qid, set_id=set_id)
    if code not in SPEC_BY_CODE:
        raise KeyError(f"未知章节号: {cfg['id_prefix']}{code}")

    with _MUTATION_LOCK:
        trash = _load_trash()
        idx = None
        for i in range(len(trash) - 1, -1, -1):
            entry_set = trash[i].get("set") or "set1"
            if trash[i].get("id") == qid and entry_set == cfg["id"]:
                idx = i
                break
        if idx is None:
            raise LookupError(f"回收站中未找到可恢复的题目 {qid}")

        entry = trash[idx]
        fname = entry.get("filename") or SPEC_BY_CODE[code][0]
        fpath = cfg["dir"] / fname
        old_text = fpath.read_text(encoding="utf-8")
        preamble, blocks = _split_raw_blocks(old_text, cfg["id_prefix"])
        if any(bid == qid for bid, _ in blocks):
            raise ValueError(f"题库中已存在 {qid}，无需重复恢复")

        raw_block = entry["raw_block"]
        if not raw_block.endswith("\n\n") and blocks:
            raw_block = raw_block.rstrip("\n") + "\n\n"
        elif not raw_block.endswith("\n"):
            raw_block = raw_block + "\n"

        merged = blocks + [(qid, raw_block)]

        def _sort_key(item: tuple[str, str]) -> int:
            return int(item[0].split("-")[1])

        merged.sort(key=_sort_key)
        rendered = []
        for idx_b, (_, btext) in enumerate(merged):
            clean = btext.rstrip("\n")
            rendered.append(clean + ("\n\n" if idx_b < len(merged) - 1 else "\n"))
        pre = preamble.rstrip("\n") + ("\n\n" if preamble.strip() else "")
        new_text = pre + "".join(rendered)

        _write_bank_edit(fpath, old_text, new_text, trash, trash[:idx] + trash[idx + 1:], deleting=False)
        return {"ok": True, "id": qid, "setId": cfg["id"], "total": _set_total(cfg)}


def _empty_set_progress() -> dict:
    return {"attempted": {}, "wrongIds": [], "starIds": [], "hiddenIds": [], "byFp": {}}


def _normalize_set_progress(raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        return _empty_set_progress()
    attempted = raw.get("attempted")
    if not isinstance(attempted, dict):
        attempted = {}
    clean_attempted: dict[str, dict] = {}
    for qid, rec in attempted.items():
        if not isinstance(rec, dict):
            continue
        clean_attempted[str(qid)] = {
            "lastCorrect": bool(rec.get("lastCorrect")),
            "attempts": int(rec.get("attempts", 0) or 0),
            "wrongCount": int(rec.get("wrongCount", 0) or 0),
        }

    def _dedup_list(val) -> list[str]:
        if not isinstance(val, list):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for item in val:
            s = str(item)
            if s not in seen:
                seen.add(s)
                out.append(s)
        return out

    by_fp = raw.get("byFp")
    clean_fp: dict[str, dict] = {}
    if isinstance(by_fp, dict):
        for fp, rec in by_fp.items():
            if not isinstance(rec, dict):
                continue
            clean_fp[str(fp)] = {
                "lastCorrect": bool(rec.get("lastCorrect")),
                "attempts": int(rec.get("attempts", 0) or 0),
                "wrongCount": int(rec.get("wrongCount", 0) or 0),
                "wrong": bool(rec.get("wrong")),
                "star": bool(rec.get("star")),
                "hidden": bool(rec.get("hidden")),
            }

    return {
        "attempted": clean_attempted,
        "wrongIds": _dedup_list(raw.get("wrongIds")),
        "starIds": _dedup_list(raw.get("starIds")),
        "hiddenIds": _dedup_list(raw.get("hiddenIds")),
        "byFp": clean_fp,
    }


def _normalize_code_progress(raw):
    if not isinstance(raw, dict):
        raise ValueError("codeProgress 必须为对象")
    progress = {}
    for qid, record in raw.items():
        if not isinstance(qid, str) or not CODE_ID.fullmatch(qid) or not isinstance(record, dict):
            raise ValueError("代码题进度需要 CODE-xx 题号和对象记录")
        passed = record.get("flowPassed", False)
        last = record.get("lastMode", "")
        modes = record.get("modes", {})
        if not isinstance(passed, bool) or last not in ("", *CODE_MODES):
            raise ValueError(f"{qid} flowPassed 或 lastMode 无效")
        if not isinstance(modes, dict) or modes.keys() - set(CODE_MODES):
            raise ValueError(f"{qid} modes 仅支持 std、reg")
        clean = {}
        for name in CODE_MODES:
            m = modes.get(name, {})
            if not isinstance(m, dict):
                raise ValueError(f"{qid} {name} 必须为对象")
            completed = m.get("completedStepIds", [])
            drafts = m.get("drafts", {})
            finished = m.get("finished", False)
            updated = m.get("updatedAt", 0)
            if not isinstance(completed, list) or not isinstance(drafts, dict) or not isinstance(finished, bool):
                raise ValueError(f"{qid} {name} completedStepIds、drafts 或 finished 类型错误")
            if not all(isinstance(k, str) and re.fullmatch(rf"{name}-[1-9][0-9]*", k) for k in [*completed, *drafts]):
                raise ValueError(f"{qid} {name} 步骤编号无效")
            if not all(isinstance(v, str) for v in drafts.values()):
                raise ValueError(f"{qid} {name} 草稿必须为字符串")
            if type(updated) is not int or not 0 <= updated <= 2**53 - 1:
                raise ValueError(f"{qid} {name} updatedAt 必须为非负安全整数")
            clean[name] = {"completedStepIds": list(dict.fromkeys(completed)), "drafts": drafts.copy(),
                           "finished": finished, "updatedAt": updated}
        progress[qid] = {"flowPassed": passed, "lastMode": last, "modes": clean}
    return progress


def _merge_code_progress(old, new):
    """Merge into the freshly normalized incoming records, keeping newer drafts per mode."""
    merged = dict(old)
    for qid, item in new.items():
        if qid not in old:
            merged[qid] = item
            continue
        prev = old[qid]
        item["flowPassed"] |= prev["flowPassed"]
        if not item["lastMode"] or max(m["updatedAt"] for m in prev["modes"].values()) > max(
            m["updatedAt"] for m in item["modes"].values()
        ):
            item["lastMode"] = prev["lastMode"] or item["lastMode"]
        for name, mode in item["modes"].items():
            before = prev["modes"][name]
            mode["completedStepIds"] = list(dict.fromkeys(before["completedStepIds"] + mode["completedStepIds"]))
            mode["finished"] |= before["finished"]
            older, newer = sorted((before, mode), key=lambda m: m["updatedAt"])
            mode["drafts"] = {**older["drafts"], **newer["drafts"]}
            mode["updatedAt"] = newer["updatedAt"]
        merged[qid] = item
    return merged


def normalize_progress_state(raw: dict | None) -> dict:
    """Normalize v1/v2 flat progress or v3 per-set progress into canonical v3 shape."""
    base = {
        "activeSet": "set1",
        "hideBlankOptions": False,
        "codeProgress": {},
        "sets": {sid: _empty_set_progress() for sid in SET_BY_ID},
    }
    if not isinstance(raw, dict):
        return base

    state = raw.get("state") if isinstance(raw.get("state"), dict) else raw
    if not isinstance(state, dict):
        return base

    base["hideBlankOptions"] = bool(state.get("hideBlankOptions", False))
    active = state.get("activeSet")
    base["codeProgress"] = _normalize_code_progress(state.get("codeProgress", {}))
    if isinstance(active, str) and active in PROGRESS_IDS:
        base["activeSet"] = active

    raw_sets = state.get("sets")
    if isinstance(raw_sets, dict):
        for sid, sdata in raw_sets.items():
            if isinstance(sdata, dict):
                base["sets"][str(sid)] = _normalize_set_progress(sdata)
    elif any(k in state for k in ("attempted", "wrongIds", "starIds", "hiddenIds", "byFp")):
        # Legacy v1/v2 flat structure belongs to set1
        base["sets"]["set1"] = _normalize_set_progress(state)

    return base


def _merge_set_progress(a_raw: dict, b_raw: dict) -> dict:
    a = _normalize_set_progress(a_raw)
    b = _normalize_set_progress(b_raw)
    merged = _empty_set_progress()

    for qid in set(a["attempted"]) | set(b["attempted"]):
        ra = a["attempted"].get(qid)
        rb = b["attempted"].get(qid)
        if ra and rb:
            att_a = int(ra.get("attempts", 0))
            att_b = int(rb.get("attempts", 0))
            pick = rb if att_b > att_a else ra
            merged["attempted"][qid] = {
                "lastCorrect": bool(pick.get("lastCorrect")),
                "attempts": max(att_a, att_b),
                "wrongCount": max(int(ra.get("wrongCount", 0)), int(rb.get("wrongCount", 0))),
            }
        else:
            merged["attempted"][qid] = dict(ra or rb)

    a_wrong = set(a["wrongIds"])
    b_wrong = set(b["wrongIds"])
    seen_wrong: set[str] = set()
    for qid in a["wrongIds"] + b["wrongIds"]:
        if qid in seen_wrong:
            continue
        seen_wrong.add(qid)
        ra = a["attempted"].get(qid)
        rb = b["attempted"].get(qid)
        if ra and rb:
            use_b = int(rb.get("attempts", 0)) > int(ra.get("attempts", 0))
            if (qid in b_wrong) if use_b else (qid in a_wrong):
                merged["wrongIds"].append(qid)
        else:
            merged["wrongIds"].append(qid)

    merged["starIds"] = list(dict.fromkeys(a["starIds"] + b["starIds"]))
    merged["hiddenIds"] = list(dict.fromkeys(a["hiddenIds"] + b["hiddenIds"]))

    for fp in set(a["byFp"]) | set(b["byFp"]):
        fa = a["byFp"].get(fp)
        fb = b["byFp"].get(fp)
        if fa and fb:
            att_a = int(fa.get("attempts", 0))
            att_b = int(fb.get("attempts", 0))
            pick = fb if att_b > att_a else fa
            merged["byFp"][fp] = {
                "lastCorrect": bool(pick.get("lastCorrect")),
                "attempts": max(att_a, att_b),
                "wrongCount": max(int(fa.get("wrongCount", 0)), int(fb.get("wrongCount", 0))),
                "wrong": bool(pick.get("wrong")),
                "star": bool(fa.get("star") or fb.get("star")),
                "hidden": bool(fa.get("hidden") or fb.get("hidden")),
            }
        else:
            merged["byFp"][fp] = dict(fa or fb)

    for raw in (b_raw, a_raw):
        if raw and "session" in raw:
            merged["session"] = raw["session"]
            break
    return merged


def merge_progress_states(primary_raw: dict, secondary_raw: dict) -> dict:
    a = normalize_progress_state(primary_raw)
    b = normalize_progress_state(secondary_raw)
    all_sids = list(dict.fromkeys(list(a["sets"].keys()) + list(b["sets"].keys())))
    merged_sets = {
        sid: _merge_set_progress(a["sets"].get(sid), b["sets"].get(sid))
        for sid in all_sids
    }
    return {
        "activeSet": b["activeSet"],
        "hideBlankOptions": bool(a.get("hideBlankOptions") or b.get("hideBlankOptions")),
        "sets": merged_sets,
        "codeProgress": _merge_code_progress(a["codeProgress"], b["codeProgress"]),
    }


def _has_code_shrink(existing, incoming):
    # Compare individual milestones so progress on a different exercise cannot mask a loss.
    for qid, old in existing.get("codeProgress", {}).items():
        new = incoming.get("codeProgress", {}).get(qid, {})
        if old.get("flowPassed") and not new.get("flowPassed"):
            return True
        for name, before in old.get("modes", {}).items():
            after = new.get("modes", {}).get(name, {})
            if before.get("finished") and not after.get("finished"):
                return True
            if set(before.get("completedStepIds", [])) - set(after.get("completedStepIds", [])):
                return True
    return False


def _has_set_shrink(existing: dict, incoming: dict) -> bool:
    for sid, sdata in existing.get("sets", {}).items():
        new_att = incoming.get("sets", {}).get(sid, {}).get("attempted", {})
        if sdata.get("attempted", {}).keys() - new_att.keys():
            return True
    return _has_code_shrink(existing, incoming)


def load_progress_file() -> dict | None:
    """Load persisted user progress JSON from disk if present, returning normalized v3 state."""
    with _MUTATION_LOCK:
        if not PROGRESS_PATH.exists():
            return None
        try:
            raw = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(raw, dict):
            return None
        return normalize_progress_state(raw)


def save_progress_file(state: dict, allow_shrink: bool = False) -> dict:
    """Atomically persist normalized v3 user progress JSON with per-set shrink guard and rolling backup."""
    if not isinstance(state, dict):
        raise ValueError("progress state must be an object")

    incoming = normalize_progress_state(state)

    with _MUTATION_LOCK:
        existing = None
        if PROGRESS_PATH.exists():
            try:
                old_raw = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
                if isinstance(old_raw, dict):
                    existing = normalize_progress_state(old_raw)
            except Exception:  # noqa: BLE001
                existing = None

        final_state = incoming
        if existing is not None and not allow_shrink:
            if _has_set_shrink(existing, incoming):
                final_state = merge_progress_states(existing, incoming)
            else:
                final_state["codeProgress"] = _merge_code_progress(existing["codeProgress"], incoming["codeProgress"])

        if PROGRESS_PATH.exists():
            try:
                PROGRESS_BAK_PATH.write_text(PROGRESS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass

        payload = {
            "version": 3,
            "updatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "state": final_state,
        }
        atomic_write_text(PROGRESS_PATH, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return final_state


def check_files(paths: list[str], check_source: bool = True) -> int:
    all_errors: list[str] = []
    questions_by_set = {cfg["id"]: [] for cfg in QUIZ_SETS}
    by_dir = {cfg["dir"].name: cfg for cfg in QUIZ_SETS}
    total_q = 0
    code_paths = []
    if not paths:
        paths = [
            str(cfg["dir"] / fname) for cfg in QUIZ_SETS
            if cfg["id"] == "set1" or cfg["dir"].exists()
            for _, fname, _ in CHAPTER_SPECS
        ]
        code_paths = None
    for raw in paths:
        p = Path(raw).resolve()
        if p.suffix.lower() == ".json":
            code_paths.append(p)
            continue
        spec = SPEC_BY_FILE.get(p.name)
        exp_code, _ = spec if spec else (None, None)
        cfg = next((by_dir[d.name] for d in p.parents if d.name in by_dir), SET_BY_ID["set1"])
        qs, errs = parse_chapter_file(
            p,
            expected_code=exp_code,
            id_prefix=cfg["id_prefix"],
            question_type=cfg["type"],
            check_source=check_source,
        )
        all_errors.extend(errs)
        total_q += len(qs)
        if not errs:
            questions_by_set[cfg["id"]].extend(qs)
            print(f"[OK] {p.parent.name}/{p.name}: {len(qs)} 题校验通过")

    for set_id, questions in questions_by_set.items():
        all_errors.extend(_set_duplicate_errors(set_id, questions))

    if code_paths is None or code_paths:
        bank, errs = load_code_bank(code_paths, check_source)
        all_errors.extend(errs)
        total_q += len(bank)
        if not errs:
            count = sum(len(m["steps"]) for q in bank for m in q["modes"].values())
            print(f"[OK] code_bank: {len(bank)} 题，{count} 步参考代码全部通过")

    if all_errors:
        print(f"[FAILED] 校验发现 {len(all_errors)} 处错误：", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"[OK] 检查完成，合计 {total_q} 题无误")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate quiz banks and compile stm32_quiz.html")
    parser.add_argument("--check", nargs="*", metavar="FILE", help="Validate all banks or specified .md / .json files")
    parser.add_argument("--skip-source-check", action="store_true", help="Skip strict notes/review/ heading verification")
    args = parser.parse_args()
    check_source = not args.skip_source_check
    if args.check is not None:
        return check_files(args.check, check_source=check_source)
    return build_all(check_source=check_source)


if __name__ == "__main__":
    raise SystemExit(main())
