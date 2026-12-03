# -*- coding: utf-8 -*-
"""03b QA 检查器 + 句段标注层：对 mda_text.parquet 全量体检并产出 qa_segments 标注表。

检查四类：
A 完整性：空/短/超长/碎片/繁体/损坏
B 准确性：首行是否为标题、块内是否混入下一节标题、页眉重复、目录污染、董事会报告范围
C 可比性：长度分位数、数字行占比、首行标题类型逐年分布
D 行序：中文行均长过短（固定宽度机械切行/行序乱，句子还原质量存疑，需人工核验/换源）

标注层（qa_segments.parquet，不改写 mda_text）：
- 句子还原：正文行按行序合并硬换行断行，记录来源行范围 src_lines
- 标点补全：句末缺句读且句尾为实词 -> 补「。」punct_fixed=True；无法可靠补全 -> no_punct=True
- 表格标注：digit_only / dense_short / text_table / header 四类，is_table=True，不进 04 分母
- 标题标注：kind=heading，供 04 附章节先验，不进分母

问题池 03_qa_problems.csv 的 category：
retry   -> 03 增量切分喂回重切（切分规则可修）
manual  -> 需要人工核对/换源文件
"""
import importlib.util
import re
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.config import MDA_PARQUET, SEGMENTS_PARQUET, TEMP_DIR

# 页眉重复判据、页眉正则与 extract_mda 共用，避免两边各写一套
from src.pipeline import extract_mda as _m03

TOC_DOTS = re.compile(r"[.．。·…]{4,}|…")
# 目录行：点线后必须跟页码；正文里的省略号（产品目录「……）、单独一个「……」不算
TOC_LINE = re.compile(r"(?:[.．。·…]{4,}|…)\s*\d{1,3}\s*$")
SEC_ANY = re.compile(r"^第\s*[一二三四五六七八九十]+\s*[章节]")


def _sec_unit(s: str) -> str:
    """标题级别：章 或 节。块内出现比首行更高一级的「第X章」多为正文引用。"""
    m = SEC_ANY.match(s)
    if not m:
        return ""
    return "章" if "章" in m.group(0) else "节"
SEC_ALT = re.compile(r"^[一二三四五六七八九十]+、")
# 退到小节起点「一、经营情况讨论与分析」却切得很短：终点被小节边界提前截断
HEAD_ALT_CHK = re.compile(r"^[一二三四五六七八九十]+、\s*(?:经营情况讨论与分析|管理层讨论与分析)")
BARE_TITLE = re.compile(r"^(?:管理层讨论与分析|管理层分析与讨论|经营情况讨论与分析|董事会报告)$")
DIGIT_LINE = re.compile(r"^[\d\s,，.．%％\-－—–+/()（）*×]+$")
TRAD_CHARS = "會報與務營業這個為對說時實現產權變財務釋義節後點經"

# ---------- 标注层规则（与原型 _seg_proto.py 一致） ----------
SENT_END = "。！？；;．"
FIX_BLOCK = "的了在是和与及或为对把被从到等而但若则就才只不无未"
TRAIL_PUNC = "、，,：:；;"
# 纯数字行；含 _ 前缀（WPS OCR 负数行如 _37.94 / _3,792,108,577.20）
DIGIT_ONLY = re.compile(r"^[\d\s,，.．%％\-－—–+/()（）*×_]+$")
HEADER_PAT = re.compile(r"年年度报告")
# 行尾页眉「公司名 + XXXX 年年度报告(全文)」。前缀只吞带公司标识的部分，
# 否则「…通过完善海外国家的本地 2023 年年度报告」会把正文一起剥空（603556）
PAGE_HEADER = re.compile(
    r"(?:[\u4e00-\u9fffA-Za-z（）()·]{2,24}(?:股份有限公司|有限公司|集团|公司|控股)\s*)?"
    r"(?:19|20)\d{2}\s*年\s*年度报告(?:全文)?[。．]?\s*$"
)
# 整行页码（28 / 235）：丢弃后跨页正文才能接上，否则被当表格行截断
PAGE_LINE = re.compile(r"^\d{1,4}\s*[/／]\s*\d{1,4}$")
BARE_TITLES = (
    "管理层讨论与分析", "管理层分析与讨论", "经营情况讨论与分析",
    "董事会报告", "报告期内主要经营情况",
)
# 中文编号/第X章节标题（无正文续行守卫）
SEC_HEAD_CN = re.compile(
    r"^(?:第\s*[一二三四五六七八九十]+\s*[章节]"
    r"|[一二三四五六七八九十]{1,3}、"
    r"|[（(][一二三四五六七八九十]{1,3}[）)])"
)
# 数字编号标题（需守卫：上一行长正文续行时不算标题）；点/顿号后必须跟中文，排除小数行（27.19）
SEC_HEAD_NUM = re.compile(
    r"^(?:(?:[（(]?\d{1,2}[）)]?[、.．])|[（(]\d{1,2}[）)])\s*[\u4e00-\u9fff]"
)
# 图表标签+页码：2-12 字标签 + 1-4 位页码（0 开头或 <=2 位），标签尾字不得为虚词
GLUED_PAGE = re.compile(
    r"^(?P<label>[A-Za-z\u4e00-\u9fff（）()、/ ]{2,12})\s*(?P<page>0\d{1,3}|\d{1,2})$"
)
# 句末粘连页码（句读后 1-4 位数字，0 开头或 <=2 位）
TRAIL_PAGE = re.compile(r"^(?P<body>.+[。！？；;．])\s*(?:0\d{1,3}|\d{1,2})$")
# 勾选框前缀（□适用 √ 不适用）
BOX_CHAR = "□√■☑✓"
LABEL_MAX = 16    # 表格标签行长度上限（覆盖拆行标签如「经营活动产生的现金流量净额」）
CHAIN_MAX = 20    # 标签链传递轮数上限（锚点可能在长标签链的另一端）
HEAD_TAIL_MAX = 20    # 标题行余文上限（无句读时整行算标题）
HEAD_CONT_MAX = 3     # 标题续行链上限
HEAD_CONT_MIN = 4     # 标题续行长度下限（排除 2-3 字表格标签/碎片）


def has_cn(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)


def ends_sent(s: str) -> bool:
    return bool(s) and s[-1] in SENT_END


def strip_box(s: str) -> str:
    """剥离行首勾选框前缀（□适用 √ 不适用 等），返回剥离后的文本。"""
    while True:
        m = re.match(rf"^[\s{BOX_CHAR}]+", s)
        if m:
            s = s[m.end():]
            continue
        m = re.match(r"^(?:适用|不适用)\s*", s)
        if m:
            s = s[m.end():]
            continue
        return s


def strip_page_header(s: str) -> str:
    """剥行尾页眉（含粘连的公司名与句末标点）；行中的「公司于 2023 年年度报告披露」不动。"""
    return PAGE_HEADER.sub("", s).strip()


def digit_count(s: str) -> int:
    return sum(1 for ch in s if ch.isdigit() or ch in ".%％,，")


def title_matches(ln: str) -> list[tuple[int, int]]:
    """返回行内所有标题 token 匹配（起点, 终点），按起点排序。"""
    ms = []
    for m in SEC_HEAD_CN.finditer(ln):
        ms.append((m.start(), m.end()))
    for m in SEC_HEAD_NUM.finditer(ln):
        ms.append((m.start(), m.end()))
    for t in BARE_TITLES:
        p = ln.find(t)
        if p >= 0:
            ms.append((p, p + len(t)))
    return sorted(set(ms))


def classify_heading(ln: str, prev: str) -> tuple[str, str] | None:
    """标题判定：返回 (标题文本, 正文余文) 或 None。

    carve 规则：
    a. 最后匹配后 <=25 字内有句读 -> 标题=[匹配起点, 句读]，余文为正文碎片；
    b. 多个匹配且首个在行首、无句读 -> 标题=[首个起点, 最后终点]，余文为正文碎片；
    c. 匹配起点在行首且余文 <=20 字无句读 -> 整行标题；
    d. 否则不判标题（视为正文）。
    """
    prev_prose = bool(prev) and has_cn(prev) and not ends_sent(prev)
    len_prev = len(prev)
    ms = title_matches(ln)
    if not ms:
        return None
    last = ms[-1]
    # 数字编号分支：上一行为长正文续行（>25 字无句读）时不算标题
    if SEC_HEAD_NUM.match(ln) and prev_prose and len_prev > 25:
        return None
    # 规则 a：最后匹配后紧跟句读（25 字内），拆出标题 + 正文余文
    tail = ln[last[1]:]
    m = re.search(r"[。！？；;．]", tail)
    if m and m.start() <= 25 and last[0] == 0:
        cut = last[1] + m.end()
        return ln[last[0]:cut], ln[cut:].strip()
    # 规则 b：多个标题粘连且首个在行首
    if len(ms) >= 2 and ms[0][0] == 0 and not ends_sent(ln):
        return ln[ms[0][0]:last[1]], ln[last[1]:].strip()
    # 规则 c：匹配起点在行首且余文较短且无句读；括号编号标题（如「(5).」）余文可更长
    max_tail = 30 if ln[last[0]:last[1]].startswith(("(", "（")) else HEAD_TAIL_MAX
    if last[0] == 0 and len(tail) <= max_tail and not ends_sent(ln):
        return ln, ""
    return None


def core_table(ln: str) -> tuple[str, str] | None:
    """核心表格判定：digit_only / dense_short / header。"""
    if DIGIT_ONLY.match(ln):
        return "digit_only", "无中文字符"
    if HEADER_PAT.search(ln) and len(ln) <= 30:
        return "header", "页眉模式"
    m = GLUED_PAGE.match(ln)
    if m and m.group("label")[-1] not in FIX_BLOCK:
        return "dense_short", f"图表标签+页码{m.group('page')}"
    # 年份列头（2023年/2022年）：表格列头常见形态，直接标 dense_short 且视为 solid
    if re.match(r"^(?:19|20)\d{2}\s*年?$", ln):
        return "dense_short", "年份行"
    dn = digit_count(ln)
    if has_cn(ln) and len(ln) <= 50 and not ends_sent(ln) and dn / len(ln) >= 0.25:
        return "dense_short", f"数字占比{dn / len(ln):.0%}"
    # 数字开头短行（如「3 万吨/年」「35%双氧水」产能表单元格，数字占比低但属表格数据）
    if has_cn(ln) and len(ln) <= 12 and not ends_sent(ln) and ln[0].isdigit():
        return "dense_short", "数字开头短行"
    if not has_cn(ln) and len(ln) <= 20 and dn / len(ln) >= 0.5:
        return "dense_short", "ASCII数字串"
    if not has_cn(ln) and len(ln) <= 40:
        return "header", "纯英文行"
    return None


def _emit_sentence(segs: list, buf: list, first_line: int, last_line: int) -> None:
    text = "".join(buf)
    merged = len(buf) > 1
    evidence = []
    m = TRAIL_PAGE.match(text)
    if m:
        text = m.group("body")
        evidence.append("剥离行尾页码")
    punct_fixed = no_punct = False
    if not ends_sent(text):
        text = text.rstrip(TRAIL_PUNC)
        if len(text) >= 8 and text[-1] not in FIX_BLOCK:
            text += "。"
            punct_fixed = True
            evidence.append("补句末标点")
        else:
            no_punct = True
            evidence.append("缺标点")
    segs.append(dict(kind="sentence", table_type=None, text=text, merged=merged,
                     src_lines=f"{first_line}-{last_line}" if merged else str(first_line),
                     punct_fixed=punct_fixed, no_punct=no_punct,
                     evidence="换行合并" if merged else ""))


def annotate(mda: str) -> list[dict]:
    """句段标注：句子还原 + 标点补全 + 表格四类标注。src_lines 指向 mda_text 原始行号（strip_box 前的行序列）。"""
    lines = []
    orig = []
    for k, x in enumerate(mda.splitlines(), 1):
        if not x.strip():
            continue
        ln = strip_box(x.strip())
        if PAGE_LINE.match(ln):
            continue  # 整行页码：丢掉，否则它会截断跨页的正文合并
        ln = strip_page_header(ln)
        if ln:
            lines.append(ln)
            orig.append(k)
    n = len(lines)
    if n == 0:
        return []

    # 第一遍：标题 + 核心表格判定
    heads = [None] * n          # (标题文本, 正文余文) 或 None
    raw = [None] * n            # (table_type, evidence) 或 None
    for i, ln in enumerate(lines):
        hi = classify_heading(ln, lines[i - 1] if i > 0 else "")
        if hi is not None:
            heads[i] = hi
            continue
        raw[i] = core_table(ln)

    # 标题续行：上一行是标题，本行 4-16 字纯中文无标点无数字（链 <= HEAD_CONT_MAX）
    cont = 0
    for i in range(n):
        if heads[i] is not None:
            cont = 0
            continue
        ln = lines[i]
        ok = (
            i > 0 and heads[i - 1] is not None and cont < HEAD_CONT_MAX
            and has_cn(ln) and HEAD_CONT_MIN <= len(ln) <= LABEL_MAX
            and not any(ch.isdigit() for ch in ln)
            and not any(ch in "，,。；;：:、！？" for ch in ln)
        )
        if ok:
            heads[i] = (ln, "")
            cont += 1
        else:
            cont = 0

    # 第二遍：孤立 dense_short 降级为正文（迭代收敛：dense 仅当邻接 solid 表格行
    # 或已保留的 dense 行才保留，避免两行正文数字行互为邻居而双双保留）
    solid = [raw[i] is not None and (
        raw[i][0] != "dense_short" or "图表标签" in raw[i][1] or "年份行" in raw[i][1]
    ) for i in range(n)]
    keep = [False] * n
    changed = True
    while changed:
        changed = False
        for i in range(n):
            if raw[i] is None or raw[i][0] != "dense_short" or keep[i]:
                continue
            if "图表标签" in raw[i][1]:
                keep[i] = True
                changed = True
                continue
            if (i > 0 and (solid[i - 1] or keep[i - 1])) or (i + 1 < n and (solid[i + 1] or keep[i + 1])):
                keep[i] = True
                changed = True
    for i in range(n):
        if raw[i] is not None and raw[i][0] == "dense_short" and not keep[i]:
            raw[i] = None
    tableish = [raw[i] is not None for i in range(n)]

    # 表格岛：连续 table-ish 行带的长度
    run_len = [0] * n
    for i in range(n):
        if not tableish[i]:
            continue
        j = i
        while j + 1 < n and tableish[j + 1]:
            j += 1
        for k in range(i, j + 1):
            run_len[k] = j - i + 1
        i = j

    # 第三遍：text_table 标注（标签行邻接岛 / 标签链传递 / 稀疏表 / 夹心行）
    label = [False] * n
    for i in range(n):
        if heads[i] is not None or raw[i] is not None:
            continue
        ln = lines[i]
        label[i] = (
            has_cn(ln) and len(ln) <= LABEL_MAX
            and not any(ch.isdigit() for ch in ln) and not ends_sent(ln)
            and not any(ch in "，,；;" for ch in ln)
        )
    # 标签行邻接表格岛（岛长 >=2）-> text_table；邻接 header 行 -> header
    for i in range(n):
        if not label[i]:
            continue
        done = False
        for j in (i - 1, i + 1):
            if not (0 <= j < n):
                continue
            if tableish[j] and run_len[j] >= 2:
                raw[i] = ("text_table", "表格标签行")
                done = True
                break
            if raw[j] is not None and raw[j][0] == "header":
                raw[i] = ("header", "公司名页眉")
                done = True
                break
        if done:
            label[i] = False
    # 标签链传递（距锚点 <= CHAIN_MAX 步的连续标签行）
    for _ in range(CHAIN_MAX):
        changed = False
        for i in range(n):
            if not label[i]:
                continue
            for j in (i - 1, i + 1):
                if 0 <= j < n and raw[j] is not None and raw[j][0] == "text_table":
                    raw[i] = ("text_table", "表格标签链")
                    label[i] = False
                    changed = True
                    break
        if not changed:
            break
    # 稀疏表：标签行邻接孤立的 digit_only/dense_short 行（如「本科/人数/专科」交替式表格、
    # 产能表「烧碱/3 万吨/年/84.16%」循环结构），放在 header 邻接判定之后，避免公司名页眉被抢标
    label_snap = label[:]
    for i in range(n):
        if not label_snap[i]:
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < n and raw[j] is not None and raw[j][0] in ("digit_only", "dense_short"):
                raw[i] = ("text_table", "稀疏表标签行")
                label[i] = False
                break
    # 表头标签带：连续 >=3 个标签行且右侧 2 行内出现表格锚（digit_only/dense_short/text_table）
    # -> 整带 text_table（如「单位:万元/主要厂区或项目/设计产能/在建产能…」表头块）
    label_snap2 = label[:]
    j = 0
    while j < n:
        if not label_snap2[j]:
            j += 1
            continue
        k = j
        while k + 1 < n and label_snap2[k + 1]:
            k += 1
        if k - j + 1 >= 3:
            anchor = any(raw[t] is not None and raw[t][0] != "header"
                         for t in range(k + 1, min(k + 3, n)))
            if anchor:
                for t in range(j, k + 1):
                    raw[t] = ("text_table", "表头标签带")
                    label[t] = False
        j = k + 1
    # 夹心行：中文 <=50 无句读，左右邻接表格岛（岛长 >=2）
    for i in range(n):
        if heads[i] is not None or raw[i] is not None or not has_cn(lines[i]):
            continue
        ln = lines[i]
        if len(ln) > 50 or ends_sent(ln):
            continue
        left = i > 0 and tableish[i - 1] and run_len[i - 1] >= 2
        right = i + 1 < n and tableish[i + 1] and run_len[i + 1] >= 2
        if left and right:
            raw[i] = ("text_table", "夹于表格行间")

    # 第四遍：句子合并 + 标点修复
    segs = []
    i = 0
    while i < n:
        if heads[i] is not None:
            title, rest = heads[i]
            segs.append(dict(kind="heading", table_type=None, text=title,
                             merged=False, src_lines=str(orig[i]),
                             punct_fixed=False, no_punct=False,
                             evidence="标题行" if not rest else "标题粘连行-拆解"))
            hi = i
            i += 1
            if rest:
                # 标题余文作为正文碎片，与后续正文行合并
                buf = [rest]
                while i < n and heads[i] is None and raw[i] is None and not ends_sent(buf[-1]):
                    buf.append(lines[i])
                    i += 1
                _emit_sentence(segs, buf, orig[hi], orig[i - 1])
            continue
        if raw[i] is not None:
            ttype, ev = raw[i]
            segs.append(dict(kind="table", table_type=ttype, text=lines[i],
                             merged=False, src_lines=str(orig[i]),
                             punct_fixed=False, no_punct=False, evidence=ev))
            i += 1
            continue
        buf = [lines[i]]
        j = i
        while not ends_sent(buf[-1]) and j + 1 < n and heads[j + 1] is None and raw[j + 1] is None:
            j += 1
            buf.append(lines[j])
        _emit_sentence(segs, buf, orig[i], orig[j])
        i = j + 1
    return segs


# ---------- QA 主流程 ----------

def run(keys: str = "", suffix: str = "", log_sink: list[str] | None = None) -> dict:
    """QA 体检 + 句段标注层生成（迁移自课程 qa_main，函数化）。

    问题池 03_qa_problems{suffix}.csv 的 retry 条目会被 extract_mda.run 增量喂回重切。
    """
    import argparse

    log = log_sink if log_sink is not None else []
    out_csv = TEMP_DIR / f"03_qa_problems{suffix}.csv"
    report = TEMP_DIR / f"03_qa_report{suffix}.txt"
    seg_path = (SEGMENTS_PARQUET.parent / f"qa_segments{suffix}.parquet") if suffix else SEGMENTS_PARQUET
    df = pd.read_parquet(MDA_PARQUET)
    if keys:
        only = set()
        for item in keys.split(","):
            s6, y = item.strip().split(":")
            only.add((s6.zfill(6), int(y)))
        mask = [k in only for k in zip(df.stkcd.astype(str).str.zfill(6), df.year.astype(int))]
        df = df[mask]
        log.append(f"指定模式：检查 {len(df)} 个企业-年")

    problems = []
    seg_rows = []
    seg_total = 0
    seg_writer = None
    # 段表按块落盘：两千万级 dict 全驻留内存会吃满 32 GB，按 150 万段刷一次
    seg_schema = pa.schema([
        ("stkcd", pa.string()), ("year", pa.int64()), ("seg_id", pa.int64()),
        ("kind", pa.string()), ("is_table", pa.bool_()), ("table_type", pa.string()),
        ("text", pa.string()), ("merged", pa.bool_()), ("src_lines", pa.string()),
        ("punct_fixed", pa.bool_()), ("no_punct", pa.bool_()), ("evidence", pa.string()),
    ])

    def flush_segments() -> None:
        """把当前累积的段表写入 parquet，并清空缓冲。"""
        nonlocal seg_total, seg_writer
        if not seg_rows:
            return
        t = pa.Table.from_pandas(pd.DataFrame(seg_rows), schema=seg_schema, preserve_index=False)
        if seg_writer is None:
            seg_writer = pq.ParquetWriter(seg_path, seg_schema)
        seg_writer.write_table(t)
        seg_total += len(seg_rows)
        seg_rows.clear()
    lines_out = []
    head_types = {}
    n_digit_ratios = []
    toc_rows = 0
    board_rows = 0
    header_noise_rows = 0
    seg_stats = dict(kind_sentence=0, kind_table=0, kind_heading=0,
                     merged=0, punct_fixed=0, no_punct=0, n_doc=0)
    tbl_counter = {}

    for row in df.itertuples(index=False):
        key = (row.stkcd, row.year)
        mda = row.mda if isinstance(row.mda, str) else ""
        n = row.n_char
        tag = f"{row.stkcd} {row.year}"

        # A 完整性
        if n == 0:
            problems.append((*key, "empty", "n_char=0"))
        # 正常 MD&A 最短也在 9000 字（全量 p01），1000 字的阀值放过了一批早停稿
        elif n < 3000:
            problems.append((*key, "short", f"n_char={n}"))
        elif n > 150000:
            problems.append((*key, "long", f"n_char={n}"))
        if not mda:
            continue
        lines = [x.strip() for x in mda.splitlines() if x.strip()]
        avg = sum(len(x) for x in lines) / max(len(lines), 1)
        if avg < 4.0:
            problems.append((*key, "frag", f"行均={avg:.1f}"))
        trad = sum(1 for ch in mda[:100000] if ch in TRAD_CHARS) / max(len(mda[:100000]), 1)
        if trad > 0.01:
            problems.append((*key, "trad", f"繁体占比={trad:.4f}"))
        bad = mda.count("\ufffd") / max(len(mda), 1)
        if bad > 0.02:
            problems.append((*key, "damaged", f"U+FFFD={bad:.4f}"))

        # B 准确性
        first = lines[0] if lines else ""
        head_ok = bool(
            SEC_ANY.match(first)
            or re.match(r"^\d{1,2}[\s\u3000]*", first)
            or SEC_ALT.match(first)
            or BARE_TITLE.match(first)
        )
        if not head_ok:
            problems.append((*key, "head_bad", f"首行={first[:30]!r}"))
        # 小节起点却不足万字：终点被「二、」小节边界提前截断，需人工确认或换源；
        # 若已写到标准收尾「公司因不适用准则规定……」，是版本本身短，不是截断
        closed = any("公司因不适用准则规定" in s for s in lines[-5:])
        if HEAD_ALT_CHK.match(first) and n < 10000 and not closed:
            problems.append((*key, "early_stop", f"小节起点 n_char={n}"))
        # 块内混入节标题（首行除外）说明切过头。三层排除：
        # 页眉重复（is_mda_dup）、块内出现更高级的「第X章」正文引用、带句读的引用句；
        # 章级块内的「第X节」是 A+H 股董事会报告的固有层级，不算越界
        first_unit = _sec_unit(first)
        inner = []
        for j, s in enumerate(lines):
            if j == 0 or not SEC_ANY.match(s) or len(s) > 40:
                continue
            if _m03.is_mda_dup(lines, j) or _m03.is_ref_head(s):
                continue
            unit = _sec_unit(s)
            if unit != first_unit:
                continue
            if any(ch in "。！？；，、" for ch in s):
                continue
            inner.append(s)
        if inner:
            problems.append((*key, "overrun", f"块内节标题 {len(inner)} 个，首个={inner[0][:30]!r}"))
        # 页眉/表头重复：仅统计（「单位：元」等表格行属正常，04 过滤处理）
        from collections import Counter

        repeats = [(s, c) for s, c in Counter(lines).items() if c >= 5 and 2 <= len(s) <= 20]
        if repeats:
            header_noise_rows += 1
        # 目录污染：开头 50 行点线接页码的行过多
        toc = sum(1 for s in lines[:50] if TOC_LINE.search(s))
        if toc >= 5:
            problems.append((*key, "toc_pollute", f"开头50行点线行 {toc} 条"))
            toc_rows += 1
        # 董事会报告旧格式（范围略宽，仅记录）
        if "董事会报告" in first:
            board_rows += 1

        # D 行序：只看正文行（>=8 字）。表格单元格会把全行均值拉到 10 以下，
        # 旧口径误报 346 条；真乱序（000915）正文行均值仍只有 5-8。
        cn_lines = [s for s in lines if has_cn(s) and len(s) >= 8]
        if cn_lines:
            cn_avg = sum(len(s) for s in cn_lines) / len(cn_lines)
            if cn_avg < 10:
                problems.append((*key, "line_order", f"正文行均长={cn_avg:.1f}"))

        # 首行标题类型分布
        if SEC_ANY.match(first):
            ht = re.match(r"^第\s*[一二三四五六七八九十]+\s*[章节]", first).group(0)
        elif "董事会报告" in first:
            ht = "董事会报告"
        elif re.match(r"^\d{1,2}[\s\u3000]", first):
            ht = "编号式"
        elif SEC_ALT.match(first):
            ht = "中文序号"
        else:
            ht = "其他"
        head_types.setdefault(row.year, {}).setdefault(ht, 0)
        head_types[row.year][ht] += 1

        # C 数字行占比
        digit = sum(1 for s in lines if DIGIT_LINE.match(s))
        n_digit_ratios.append(digit / max(len(lines), 1))

        # 标注层
        segs = annotate(mda)
        seg_stats["n_doc"] += 1
        for sid, s in enumerate(segs):
            if s["kind"] == "sentence":
                seg_stats["kind_sentence"] += 1
                seg_stats["merged"] += int(s["merged"])
                seg_stats["punct_fixed"] += int(s["punct_fixed"])
                seg_stats["no_punct"] += int(s["no_punct"])
            elif s["kind"] == "table":
                seg_stats["kind_table"] += 1
                tbl_counter[s["table_type"]] = tbl_counter.get(s["table_type"], 0) + 1
            else:
                seg_stats["kind_heading"] += 1
            seg_rows.append(dict(
                stkcd=row.stkcd, year=row.year, seg_id=sid, kind=s["kind"],
                is_table=s["kind"] == "table", table_type=s["table_type"],
                text=s["text"], merged=s["merged"], src_lines=s["src_lines"],
                punct_fixed=s["punct_fixed"], no_punct=s["no_punct"],
                evidence=s["evidence"],
            ))
        if len(seg_rows) >= 1_500_000:
            flush_segments()

    p = pd.DataFrame(problems, columns=["stkcd", "year", "category", "evidence"])
    # 切分规则可修的进 retry（03 增量喂回重切），需换源/人工的进 manual
    # 目录污染也是起点错，能把规则修；early_stop 与 line_order 归人工（规则已修过仍有问题）
    retry_cat = {"empty", "short", "head_bad", "overrun", "toc_pollute"}
    p["action"] = p["category"].map(lambda c: "retry" if c in retry_cat else "manual")
    p.to_csv(out_csv, index=False, encoding="utf-8-sig")

    # 标注层落盘（最后一块）
    flush_segments()
    if seg_writer is not None:
        seg_writer.close()

    r_s = pd.Series(n_digit_ratios)
    lines_out.append(f"检查条目：{len(df)}")
    lines_out.append(f"问题条目（含重复计数）：{len(p)}，唯一 key：{p[['stkcd', 'year']].drop_duplicates().shape[0]}")
    lines_out.append(f"\n== 问题类别分布 ==")
    for k, v in p["category"].value_counts().items():
        lines_out.append(f"  {k}: {v}（{p.loc[p['category']==k, 'action'].iloc[0] if (p['category']==k).any() else '?'}）")
    lines_out.append(f"\n== 董事会报告旧格式条目：{board_rows}")
    lines_out.append(f"== 目录污染条目：{toc_rows}")
    lines_out.append(f"== 含重复表头/页眉行（>=5 次，仅统计）：{header_noise_rows}")
    lines_out.append(f"\n== n_char 分位数 ==")
    for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99):
        lines_out.append(f"  p{int(q*100):02d}: {df['n_char'].quantile(q):.0f}")
    lines_out.append(f"\n== 数字行占比分位数（C 类可比性） ==")
    for q in (0.05, 0.25, 0.5, 0.75, 0.95):
        lines_out.append(f"  p{int(q*100):02d}: {r_s.quantile(q):.3f}")
    lines_out.append(f"  数字行占比>60% 条目：{(r_s > 0.6).sum()}")
    lines_out.append(f"\n== 首行标题类型 × 年份（C 类可比性） ==")
    ht_df = pd.DataFrame(head_types).T.fillna(0).astype(int)
    lines_out.append(ht_df.to_string())
    lines_out.append(f"\n== 标注层统计（qa_segments） ==")
    lines_out.append(f"  标注文档：{seg_stats['n_doc']}，seg 总数：{seg_total}")
    lines_out.append(f"  正文句：{seg_stats['kind_sentence']}，标题：{seg_stats['kind_heading']}，表格行：{seg_stats['kind_table']}")
    n_sent = max(seg_stats["kind_sentence"], 1)
    lines_out.append(f"  换行合并句：{seg_stats['merged']}（{seg_stats['merged'] / n_sent:.1%}），"
                     f"补标点：{seg_stats['punct_fixed']}（{seg_stats['punct_fixed'] / n_sent:.1%}），"
                     f"no_punct：{seg_stats['no_punct']}（{seg_stats['no_punct'] / n_sent:.1%}）")
    lines_out.append(f"  表格行类型：{tbl_counter}")
    lines_out.append(f"\n== 问题明细（前 100） ==")
    for _, row in p.head(100).iterrows():
        lines_out.append(f"  [{row['category']}/{row['action']}] {row['stkcd']} {row['year']}: {row['evidence']}")

    report.write_text("\n".join(lines_out), encoding="utf-8")
    log.append(f"QA 检查完成：{len(p)} 条问题 -> {out_csv}")
    log.append(f"标注层：{seg_total} 条 seg -> {seg_path}")
    log.append(f"正文句 {seg_stats['kind_sentence']:,}，标题 {seg_stats['kind_heading']:,}，表格行 {seg_stats['kind_table']:,}")
    return {"checked": len(df), "problems": len(p), "segments": seg_total,
            "sentences": seg_stats["kind_sentence"]}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="MD&A 切分体检与标注层生成")
    ap.add_argument("--keys", default="", help="只检查指定企业-年，如 000001:2023")
    ap.add_argument("--suffix", default="", help="输出文件后缀，测试时用 _test 避免覆盖生产结果")
    args = ap.parse_args()
    run(keys=args.keys, suffix=args.suffix)
