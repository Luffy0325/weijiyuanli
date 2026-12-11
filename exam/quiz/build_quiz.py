#!/usr/bin/env python3
"""Validate STM32 quiz bank Markdown files, support delete/restore sync, and build stm32_quiz.html + 题库总表.md."""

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
BANK_DIR = QUIZ_DIR / "bank"
TEMPLATE_PATH = QUIZ_DIR / "template.html"
OUT_HTML = QUIZ_DIR / "stm32_quiz.html"
OUT_SUMMARY = QUIZ_DIR / "题库总表.md"
TRASH_PATH = QUIZ_DIR / ".deleted_trash.json"
PROGRESS_PATH = QUIZ_DIR / "quiz_progress.json"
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

HEADER_RE = re.compile(r"^##\s+(CH(\d{2})-(\d{3}))\s*$")
TAG_RE = re.compile(r"^- \*\*标签\*\*：(.+)$")
SOURCE_RE = re.compile(r"^- \*\*来源\*\*：(.+)$")
OPT_RE = re.compile(r"^- ([A-D])\.\s+(.+)$")
ANS_RE = re.compile(r"^- \*\*答案\*\*：\s*([A-D])\s*$")
EXP_RE = re.compile(r"^- \*\*解析\*\*：(.+)$")
ASM_FENCE_RE = re.compile(r"```asm\b", re.IGNORECASE)

_MUTATION_LOCK = threading.Lock()


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def atomic_write_text(path: Path, content: str) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


def parse_chapter_file(
    path: Path,
    expected_code: str | None = None,
    allow_empty: bool = False,
) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    if not path.exists():
        return [], [f"文件不存在: {path}"]

    lines = path.read_text(encoding="utf-8").splitlines()
    blocks: list[tuple[int, str, str, str, list[str]]] = []
    cur_header: tuple[int, str, str, str, list[str]] | None = None

    for idx, line in enumerate(lines, start=1):
        m = HEADER_RE.match(line)
        if m:
            if cur_header is not None:
                blocks.append(cur_header)
            cur_header = (idx, m.group(1), m.group(2), m.group(3), [])
        elif cur_header is not None:
            cur_header[4].append(line)
    if cur_header is not None:
        blocks.append(cur_header)

    if not blocks:
        if allow_empty:
            return [], []
        return [], [f"{path.name}: 未解析到任何 `## CHxx-nnn` 题目块"]

    questions: list[dict] = []
    seen_ids: set[str] = set()
    for line_no, qid, ch_code, _num_str, body in blocks:
        loc = f"{path.name}:{line_no} ({qid})"
        if expected_code and ch_code != expected_code:
            errors.append(f"{loc}: 章节号 CH{ch_code} 与文件所属章节 CH{expected_code} 不一致")
        if qid in seen_ids:
            errors.append(f"{loc}: 题号重复")
        seen_ids.add(qid)

        tags_raw = None
        source_raw = None
        options: dict[str, str] = {}
        answer: str | None = None
        explanation_lines: list[str] = []
        stem_lines: list[str] = []
        stage = "meta"  # meta -> stem -> opts -> post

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

            if stage == "stem":
                om = OPT_RE.match(b_line)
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

        if not source_raw or source_raw in {"教材", "见教材"}:
            errors.append(f"{loc}: `- **来源**：` 缺失或过于笼统")

        stem = "\n".join(stem_lines).strip()
        if not stem:
            errors.append(f"{loc}: 题干为空")
        if stem.count("```") % 2 != 0:
            errors.append(f"{loc}: 题干中代码块反引号未成对闭合")
        if ASM_FENCE_RE.search(stem):
            errors.append(f"{loc}: 不允许出现汇编代码阅读题（检测到 ```asm）")

        if set(options.keys()) != {"A", "B", "C", "D"}:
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

        if answer not in {"A", "B", "C", "D"}:
            errors.append(f"{loc}: 缺少或非法的 `- **答案**：<A-D>`")

        explanation = "\n".join(explanation_lines).strip()
        if len(explanation) < 8:
            errors.append(f"{loc}: 解析过短或缺失")

        combined = "\n".join([stem, *options.values(), explanation])
        if ASM_FENCE_RE.search(combined):
            errors.append(f"{loc}: 不允许出现汇编代码片段（检测到 ```asm）")
        for label, pat in FORBIDDEN_OUT_OF_SCOPE_PATTERNS:
            if pat.search(combined):
                errors.append(f"{loc}: 疑似出现考纲禁区关键词 [{label}]")

        questions.append(
            {
                "id": qid,
                "fp": hashlib.sha1(normalize_text(stem).encode("utf-8")).hexdigest()[:12],
                "chapter": ch_code,
                "tags": tags,
                "source": source_raw or "",
                "stem": stem,
                "options": options,
                "answer": answer or "A",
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


def write_summary_md(chapters_meta: list[dict], questions: list[dict]) -> None:
    lines = [
        "# STM32 微机原理刷题题库总表",
        "",
        f"> 由 `build_quiz.py` 自动从 `bank/*.md` 汇总生成，共 **{len(questions)}** 题。请勿手动编辑本文件。",
        "",
        "## 章节分布",
        "",
        "| 章节 | 题数 | 原填空占比 |",
        "| :--- | :---: | :---: |",
    ]
    for ch in chapters_meta:
        ch_qs = [q for q in questions if q["chapter"] == ch["code"]]
        blank_cnt = sum(1 for q in ch_qs if "原填空" in q["tags"])
        lines.append(f"| {ch['name']} | {len(ch_qs)} | {blank_cnt} 题 |")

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
                f"- A. {q['options']['A']}",
                f"- B. {q['options']['B']}",
                f"- C. {q['options']['C']}",
                f"- D. {q['options']['D']}",
                f"- **答案**：{q['answer']}",
                f"- **解析**：{q['explanation']}",
                "",
            ]
        )

    atomic_write_text(OUT_SUMMARY, "\n".join(lines))


def build_all(allow_empty_chapter: bool = False) -> int:
    if not TEMPLATE_PATH.exists():
        print(f"[ERROR] 缺少前端模板: {TEMPLATE_PATH}", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    all_questions: list[dict] = []
    chapters_meta: list[dict] = []

    for code, fname, name in CHAPTER_SPECS:
        fpath = BANK_DIR / fname
        qs, errs = parse_chapter_file(fpath, expected_code=code, allow_empty=allow_empty_chapter)
        all_errors.extend(errs)
        all_questions.extend(qs)
        chapters_meta.append({"code": code, "name": name, "count": len(qs)})

    seen_ids: set[str] = set()
    seen_stems: dict[str, str] = {}
    for q in all_questions:
        if q["id"] in seen_ids:
            all_errors.append(f"全库题号重复: {q['id']}")
        seen_ids.add(q["id"])
        ns = normalize_text(q["stem"])
        if ns in seen_stems:
            all_errors.append(f"跨章题干重复: {q['id']} 与 {seen_stems[ns]}")
        seen_stems[ns] = q["id"]

    if all_errors:
        print(f"[FAILED] 共发现 {len(all_errors)} 处错误：", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    payload = {
        "meta": {"total": len(all_questions), "version": 2},
        "chapters": chapters_meta,
        "questions": all_questions,
    }
    json_str = json.dumps(payload, ensure_ascii=False).replace("</script>", "<\\/script>")

    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        print(f"[ERROR] 模板缺少占位符 {PLACEHOLDER}", file=sys.stderr)
        return 1

    atomic_write_text(OUT_HTML, template.replace(PLACEHOLDER, json_str, 1))
    write_summary_md(chapters_meta, all_questions)
    print(f"[OK] 校验通过！共 {len(all_questions)} 题 -> 已生成 {OUT_HTML.name} 与 {OUT_SUMMARY.name}")
    return 0


def _split_raw_blocks(text: str) -> tuple[str, list[tuple[str, str]]]:
    matches = list(re.finditer(r"(?m)^##\s+(CH\d{2}-\d{3})\s*$", text))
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


def delete_question_by_id(qid: str) -> dict:
    """Remove a question block from bank/*.md, back it up in .deleted_trash.json, and rebuild outputs."""
    m = re.match(r"^CH(\d{2})-(\d{3})$", str(qid).strip())
    if not m:
        raise ValueError(f"非法题号格式: {qid}")
    code = m.group(1)
    if code not in SPEC_BY_CODE:
        raise KeyError(f"未知章节号: CH{code}")

    fname, _ = SPEC_BY_CODE[code]
    fpath = BANK_DIR / fname

    with _MUTATION_LOCK:
        old_text = fpath.read_text(encoding="utf-8")
        preamble, blocks = _split_raw_blocks(old_text)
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
        trash.append(
            {
                "id": qid,
                "chapter": code,
                "filename": fname,
                "raw_block": removed_raw,
                "deleted_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
        )
        atomic_write_text(fpath, new_text)
        if build_all(allow_empty_chapter=True) != 0:
            atomic_write_text(fpath, old_text)
            raise RuntimeError("删除后重建校验失败，已回滚原文件")
        _save_trash(trash)
        total = sum(len(parse_chapter_file(BANK_DIR / f, expected_code=c, allow_empty=True)[0]) for c, f, _ in CHAPTER_SPECS)
        return {"ok": True, "id": qid, "total": total}


def restore_question_by_id(qid: str) -> dict:
    """Restore the most recently deleted block for qid from .deleted_trash.json and rebuild outputs."""
    m = re.match(r"^CH(\d{2})-(\d{3})$", str(qid).strip())
    if not m:
        raise ValueError(f"非法题号格式: {qid}")
    code = m.group(1)
    if code not in SPEC_BY_CODE:
        raise KeyError(f"未知章节号: CH{code}")

    with _MUTATION_LOCK:
        trash = _load_trash()
        idx = None
        for i in range(len(trash) - 1, -1, -1):
            if trash[i].get("id") == qid:
                idx = i
                break
        if idx is None:
            raise LookupError(f"回收站中未找到可恢复的题目 {qid}")

        entry = trash[idx]
        fname = entry.get("filename") or SPEC_BY_CODE[code][0]
        fpath = BANK_DIR / fname
        old_text = fpath.read_text(encoding="utf-8")
        preamble, blocks = _split_raw_blocks(old_text)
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
        # Ensure clean blank-line separation between adjacent blocks
        rendered = []
        for idx_b, (_, btext) in enumerate(merged):
            clean = btext.rstrip("\n")
            rendered.append(clean + ("\n\n" if idx_b < len(merged) - 1 else "\n"))
        pre = preamble.rstrip("\n") + ("\n\n" if preamble.strip() else "")
        new_text = pre + "".join(rendered)

        atomic_write_text(fpath, new_text)
        if build_all(allow_empty_chapter=True) != 0:
            atomic_write_text(fpath, old_text)
            raise RuntimeError("恢复后重建校验失败，已回滚原文件")
        trash.pop(idx)
        _save_trash(trash)
        total = sum(len(parse_chapter_file(BANK_DIR / f, expected_code=c, allow_empty=True)[0]) for c, f, _ in CHAPTER_SPECS)
        return {"ok": True, "id": qid, "total": total}


def load_progress_file() -> dict | None:
    """Load persisted user progress JSON from disk if present."""
    with _MUTATION_LOCK:
        if not PROGRESS_PATH.exists():
            return None
        try:
            data = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        return data if isinstance(data, dict) else None


def save_progress_file(state: dict) -> None:
    """Atomically persist normalized user progress JSON to quiz_progress.json."""
    if not isinstance(state, dict):
        raise ValueError("progress state must be an object")
    payload = {
        "version": 2,
        "updatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "state": state,
    }
    with _MUTATION_LOCK:
        atomic_write_text(PROGRESS_PATH, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def check_files(paths: list[str]) -> int:
    all_errors: list[str] = []
    total_q = 0
    for raw in paths:
        p = Path(raw).resolve()
        spec = SPEC_BY_FILE.get(p.name)
        exp_code, _ = spec if spec else (None, None)
        qs, errs = parse_chapter_file(p, expected_code=exp_code)
        all_errors.extend(errs)
        total_q += len(qs)
        if not errs:
            print(f"[OK] {p.name}: {len(qs)} 题校验通过")

    if all_errors:
        print(f"[FAILED] 校验发现 {len(all_errors)} 处错误：", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"[OK] 检查完成，合计 {total_q} 题无误")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate quiz bank .md files and compile stm32_quiz.html")
    parser.add_argument("--check", nargs="+", metavar="FILE", help="Validate one or more chapter bank .md files")
    args = parser.parse_args()
    if args.check:
        return check_files(args.check)
    return build_all()


if __name__ == "__main__":
    raise SystemExit(main())
