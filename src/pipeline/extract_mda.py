# -*- coding: utf-8 -*-
"""从年报原文切出管理层讨论与分析（迁移自课程项目 03_extract_mda.py）。

改造点：输入从"目录遍历+文件名解析"改为台账（manifest）寻址；
文本读取统一走 readers.read_any（支持 pdf/txt/docx/md）；
主流程函数化为 run()，供 Web 后台任务与薄 CLI 共用。
切分正则与版式容错逻辑与课程项目一致。
"""
import re
from pathlib import Path

import pandas as pd

from src.config import (CLEAN_DIR, MDA_META_CSV, MDA_PARQUET,
                        REPORT_DIR, TEMP_DIR, ensure_dirs)
from src.pipeline.readers import read_any
from src.store import manifest

# 年报标题有三种版式：第X节/第X章、中文序号（六、董事会报告）、只有编号（03 管理层讨论与分析）
# 「第 四 节」排版带空格、「第四节公司经营情况讨论与分析」多「公司」二字，都是常见变体。
# 修饰词只许汉字：「第三节“管理层讨论与分析”中……」这类正文引用句不能被当成标题
def flex(word: str) -> str:
    """字间容许空白：PDF 抽文本常在汉字之间插空格（如「管理 层讨论与分析」）。"""
    return r"\s*".join(word)


_TITLES = ("管理层讨论与分析", "管理层分析与讨论", "经营情况讨论与分析", "董事会报告")
TITLE = "(?:" + "|".join(flex(w) for w in _TITLES) + ")"
HEAD = re.compile(
    r"第\s*[一二三四五六七八九十]+\s*(?P<unit>[章节])\s*"
    r"[\u4e00-\u9fff]{0,3}"
    + TITLE
    # 「第三节管理层讨论与分析之第十一项……」是「重要提示」里的指引句，不是标题
    + r"(?![之的中，、及和与])"
)
HEAD_NUM = re.compile(r"^\d{1,2}[\s\u3000]*" + TITLE)
HEAD_ALT = re.compile(r"^[一二三四五六七八九十]+、\s*" + TITLE)
# 第四种版式：正文标题不带编号，单独一行（页眉也会重复出现，靠块长择优）
HEAD_BARE = re.compile(r"^(?:" + TITLE + r")$")
# 第五种版式：标题与「适用/不适用」索引表粘连（如「□适用 √ 不适用管理层讨论与分析…」）
HEAD_TABLE = re.compile(r"^[□√\s适用不]+\s*" + TITLE)
# 第六种版式：正文节标题整体缺失，退到子节「一、报告期内公司所处行业情况」作起点
HEAD_SUB1 = re.compile(r"^[一二三四五六七八九十]+、\s*报告期内公司所处行业情况")
SEC_ANY = re.compile(r"^第\s*[一二三四五六七八九十]+\s*[章节]")
SEC_NUM = re.compile(r"^\d{1,2}[\s\u3000]+\S{2,}")
SEC_ALT = re.compile(r"^[一二三四五六七八九十]+、")
# 正文标题省略「第X节」时，靠年报固定节名判终点（证监会准则第 2 号的章名）；
# 「X、公司治理」覆盖 2021 版式把节名拆成「一、公司治理相关情况说明」的形态
SEC_LOOSE = re.compile(
    r"^(?:第\s*[一二三四五六七八九十]+\s*[章节]"
    r"|[一二三四五六七八九十]+、\s*公司治理"
    r"|公司治理|环境和社会责任|重要事项|股份变动及股东情况|优先股相关情况|债券相关情况|财务报告)"
)
# 标题拆行（「第三节 管」）救不回来时，按「第X节」章级边界切节块，再用特征词挑 MD&A
MDA_FEATURES = ("经营情况", "主营业务", "核心竞争力", "研发投入", "行业情况", "未来发展的展望")
TOC_DOTS = re.compile(r"[.．。·…]{4,}|…")
# PDF 转文本常插零宽字符，肉眼看不到但会让整行匹配失败
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\ufeff]")
# 目录项、正文引用的命中块都很短，用块长下限把真标题挑出来
MIN_MDA = 3000
SHORT_MDA = 1000
# 正常 MD&A 最长 14.8 万字（99.9% 分位 10.5 万），超过 15 万字基本是切到了整本年报
MAX_MDA = 150000
# 源文件被转码搞坏后满屏 U+FFFD，这批不进语料
BAD_RATIO = 0.02
# 一行只剩两三个字说明转码时行序被打散，语义不可恢复
FRAG_AVG = 4.0
# 繁体版（H 股公告、港交所稿）与简体词表不兼容，单列不入语料
TRAD_CHARS = "會報與務營業這個為對說時實現產權變財務釋義節後點經"
TRAD_RATIO = 0.01


def read_text(path: Path) -> str:
    """读年报正文：统一走 readers 多格式抽取（pdf/txt/docx/md）。"""
    return read_any(path)


def is_heading(line: str, pat: re.Pattern) -> bool:
    """行首锚定：正文里「详见第四节 董事会报告之……」这类引用不在行首，自然排除。"""
    s = line.strip()
    if len(s) > 40 or TOC_DOTS.search(s):
        return False
    return pat.match(s) is not None


def is_mda_dup(lines: list[str], j: int) -> bool:
    """页眉重复出现的 MD&A 标题，不能当终点：
    一是整行就是标题（含「第三节管理层讨论与分析」）；
    二是页眉拆行（上一行标题 + 本行「第四节」，600398 2020 的版式）。
    """
    s = lines[j]
    if "管理层讨论与分析" in s or "经营情况讨论与分析" in s:
        return len(s) <= 60
    # 错字/截断页眉：源文本把「管理层讨论与分析」敲成「管理层过论与分析」（000960 2023）、
    # 「管理层讨论和」（300798 2024）、「管理层讨论与」（002145 2022）等跨页页眉
    if SEC_ANY.match(s) and len(s) <= 24 and "管理层" in s:
        return True
    if SEC_ANY.match(s) and len(s) <= 6:
        for k in (j - 1, j + 1):
            if 0 <= k < len(lines):
                t = lines[k]
                if len(t) <= 60 and ("管理层讨论与分析" in t or "经营情况讨论与分析" in t):
                    return True
    return False


REF_FOLLOW = frozenset("、，。：:；,.;之的中“”\"'‘’「」（）()")
# SEC_LOOSE 型终点若在节名之后还挂着别的内容（「财务报告附注十。」），是正文引用而非章标题；
# 「公司治理、环境和社会」是 2021 版式真章名，故不能一律按「节名后面还有字」否定
REF_TAIL = re.compile(r"附注|之|[（(]\s*\d+\s*[）)]|[。．]\s*$")
SEC_LOOSE_NAME = re.compile(
    r"^(?:第\s*[一二三四五六七八九十]+\s*[章节]\s*|[一二三四五六七八九十]+、\s*)?"
    r"(公司治理|环境和社会责任|重要事项|股份变动及股东情况|优先股相关情况|债券相关情况|财务报告)"
)


def is_ref_head(s: str) -> bool:
    """正文引用句被误当终点：这类行命中了终点正则，但并不是章标题。

    典型形态：「第三节“三、核心竞争力分析”」（300067 2022）、
    「第十节中的九、合并…」（301123 2024）、「第十节财务报告五（40）之说明」（603178 2024）、
    「第四节“行业格局与趋势”。」（600682 2020）、「第十节、七、72 注释」（300381 2024）、
    「财务报告附注十。」（600585 2024）。
    """
    m = SEC_ANY.match(s)
    if m:
        rest = s[m.end():].lstrip()
        if rest and rest[0] in REF_FOLLOW:
            return True
        return REF_TAIL.search(rest) is not None
    m = SEC_LOOSE_NAME.match(s)
    if m:
        return REF_TAIL.search(s[m.end():]) is not None
    # 纯编号节名（「03 管理层讨论与分析」版式）的终点：节名不该带数字或标点，也不该很长；
    # 顿号要放行，「04 公司治理、环境和社会」是真章名
    m = re.match(r"^\d{1,2}[\s\u3000]+(.+)$", s)
    if m:
        rest = m.group(1)
        return len(rest) > 14 or bool(re.search(r"\d|[。，；：（）()]", rest))
    return False


def merge_split_heads(lines: list[str]) -> list[str]:
    """把被硬换行劈开的标题拼回一行，如「第三节」+「管理层讨论与分析」。"""
    out = []
    i = 0
    while i < len(lines):
        cur = lines[i]
        if (
            len(cur) <= 12
            and i + 1 < len(lines)
            and len(lines[i + 1]) <= 24
            and HEAD.fullmatch(cur + lines[i + 1])
        ):
            out.append(cur + lines[i + 1])
            i += 2
            continue
        out.append(cur)
        i += 1
    return out


def start_patterns(lines: list[str]) -> list[tuple[int, re.Pattern]]:
    """按版式列出全部候选起点，终点用与起点同层级的标题判定（章配章、节配节）。

    多种版式全部收下：目录区的合并行会先进候选但块很短，正文标题块长，
    cut_mda 按「首个达到 MIN_MDA 的块」择优，所以短目录块不会误中。
    """
    found = {}
    for head, sec in (
        (HEAD, None),
        (HEAD_NUM, SEC_NUM),
        (HEAD_ALT, None),
        (HEAD_BARE, SEC_LOOSE),
        (HEAD_TABLE, SEC_LOOSE),
        (HEAD_SUB1, SEC_LOOSE),
    ):
        for i, s in enumerate(lines):
            if i in found or not is_heading(s, head):
                continue
            if sec is not None:
                found[i] = sec
            elif head is HEAD:
                unit = head.match(s).group("unit")
                found[i] = re.compile(rf"^第\s*[一二三四五六七八九十]+\s*{unit}")
            else:
                # 「X、经营情况讨论与分析」是小节起点，终点必须落到章级（公司治理/重要事项等），
                # 若用 SEC_ALT（下一个「X、」），块只到「二、报告期内公司从事的主要业务」就停，
                # 2023 年有 19 条因此只剩一千多字。旧版式「六、董事会报告」后面没有章级边界，
                # 维持「X、」序列判终点。
                found[i] = SEC_ALT if "董事会报告" in s else (SEC_ANY, SEC_LOOSE)
    return sorted(found.items())


def cut_by_sections(lines: list[str]) -> tuple[int, int, int] | None:
    """标题拆行/缺失时退回章级切分：SEC_ANY 行作边界，按 MD&A 特征词选节块。

    正常标题会命中更早的起点，本函数只在主逻辑拿不到足够长块时才启用，
    所以对已有合格条目无影响。
    """
    bounds = [i for i, s in enumerate(lines) if is_heading(s, SEC_ANY)]
    best, best_score = None, 0
    for k, i0 in enumerate(bounds):
        i1 = bounds[k + 1] if k + 1 < len(bounds) else len(lines)
        n = sum(len(x) for x in lines[i0:i1])
        if not (SHORT_MDA <= n <= MAX_MDA):
            continue
        body = "".join(lines[i0:i1])
        score = sum(body.count(w) for w in MDA_FEATURES)
        if score > best_score:
            best, best_score = (i0, i1, n), score
    return best


def sec_no(s: str) -> str | None:
    """取「03 管理层讨论与分析」版式的节号，保留前导零。

    表格行（「60 岁及以上」「4 至5 年」）也会命中，靠「起始节号 +1 且位数相同」筛掉：
    600132 的账龄表有「4 至5 年」，而真章标题是两位的「04 公司治理、环境和社会」。
    """
    m = re.match(r"^(\d{1,2})(?=[\s\u3000])", s)
    return m.group(1) if m else None


def cut_mda(text: str) -> str:
    text = ZERO_WIDTH.sub("", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    lines = merge_split_heads(lines)
    blocks = []
    for i0, sec in start_patterns(lines):
        i1 = len(lines)
        if isinstance(sec, tuple):
            # 双终点：各找第一个命中，取更远者；同名 MD&A 页眉不算终点
            ends = []
            for s in sec:
                for j in range(i0 + 1, len(lines)):
                    if is_heading(lines[j], s) and not is_mda_dup(lines, j) and not is_ref_head(lines[j]):
                        ends.append(j)
                        break
            if ends:
                i1 = max(ends)
        else:
            start_no = sec_no(lines[i0]) if sec is SEC_NUM else None
            want = str(int(start_no) + 1).zfill(len(start_no)) if start_no else None
            for j in range(i0 + 1, len(lines)):
                if want is not None and sec_no(lines[j]) != want:
                    continue
                if is_heading(lines[j], sec) and not is_mda_dup(lines, j) and not is_ref_head(lines[j]):
                    i1 = j
                    break
        blocks.append((i0, i1, sum(len(x) for x in lines[i0:i1])))
    if not blocks:
        fb = cut_by_sections(lines)
        return "" if fb is None else "\n".join(lines[fb[0]:fb[1]]).strip()
    # 取第一个足够长的块：目录项、正文引用会先命中，但块很短；超长块是切进了整本年报
    # 终点落到文末且占全年报一半以上，说明这一节根本没找到终点，不能当成 MD&A
    tail = len(lines) * 0.45
    usable = [b for b in blocks if b[2] <= MAX_MDA and not (b[1] == len(lines) and b[1] - b[0] > tail)]
    if not usable:
        fb = cut_by_sections(lines)
        return "" if fb is None else "\n".join(lines[fb[0]:fb[1]]).strip()
    i0, i1, _ = next((b for b in usable if b[2] >= MIN_MDA), max(usable, key=lambda b: b[2]))
    mda = "\n".join(lines[i0:i1]).strip()
    if len(mda) >= SHORT_MDA:
        return mda
    # 起点命中但块仍太短（版式没覆盖），退回章级切分兜底
    fb = cut_by_sections(lines)
    return mda if fb is None else "\n".join(lines[fb[0]:fb[1]]).strip()


def cand_rank(mda: str) -> tuple[int, int]:
    """多候选文件的择优键：先判合格（不超长、行均不过碎），再比长度。

    同一企业-年常同时存有正常 TXT 与竖排逐字切行的版本（000619 2024：39,750 字行均 38
    vs 196,977 字行均 3.5），只比长度会永远选中坏版本。
    """
    ls = [x.strip() for x in mda.splitlines() if x.strip()]
    avg = len(mda) / max(len(ls), 1)
    ok = int(len(mda) <= MAX_MDA and (avg >= FRAG_AVG or len(mda) < MIN_MDA))
    return ok, len(mda)


PROBLEM_PATH = TEMP_DIR / "03_qa_problems.csv"


def run(full: bool = False, keys: str = "", log_sink: list[str] | None = None) -> dict:
    """切 MD&A 主流程（迁移自课程 main，输入改为台账寻址）。

    - 台账 active 记录即磁盘索引；同一企业-年多份文件取切分质量最优一份
    - 增量：缺键 ∪ 旧短条目 ∪ 问题池 retry 条目；full=True 全量重切
    - 输出：data/temp/mda_text.parquet 与 data/clean/mda_meta.csv
    """
    log = log_sink if log_sink is not None else []
    ensure_dirs()
    mf = manifest.active()
    # 磁盘索引：key -> 台账记录列表（同一企业-年可能多份）
    disk: dict[tuple[str, int], list[dict]] = {}
    for row in mf.itertuples(index=False):
        key = (str(row.stkcd).zfill(6), int(row.year))
        disk.setdefault(key, []).append(row._asdict())
    wanted = set(disk)

    out = MDA_PARQUET
    old_df = pd.read_parquet(out) if out.exists() else None
    old_keys = set(zip(old_df["stkcd"], old_df["year"].astype(int))) if old_df is not None else set()
    problems = set()
    if PROBLEM_PATH.exists():
        p = pd.read_csv(PROBLEM_PATH, dtype={"stkcd": str})
        if {"category", "action"}.issubset(p.columns):
            manual_keys = set(zip(p.loc[p["action"] == "manual", "stkcd"],
                                  p.loc[p["action"] == "manual", "year"].astype(int)))
            retry = p[p["action"] == "retry"]
            problems = set(zip(retry["stkcd"], retry["year"].astype(int))) - manual_keys
        else:
            problems = set(zip(p["stkcd"], p["year"].astype(int)))

    if full:
        todo = set(disk)
        log.append(f"全量模式：待切 {len(todo)} 个企业-年")
    elif keys:
        only = set()
        for item in keys.split(","):
            s6, y = item.strip().split(":")
            only.add((s6.zfill(6), int(y)))
        todo = only & set(disk)
        log.append(f"指定模式：待重切 {len(todo)} 个企业-年")
    else:
        todo = (wanted - old_keys) | problems
        if old_df is not None:
            short_old = old_df.loc[old_df["n_char"] < SHORT_MDA]
            todo |= set(zip(short_old["stkcd"], short_old["year"].astype(int)))
        log.append(f"增量模式：待切 {len(todo)} 个企业-年（缺失 {len(wanted - old_keys)}、问题池 {len(problems & todo)}）")

    rows, damaged, shorts = [], [], []
    for i, key in enumerate(sorted(todo), 1):
        best, best_rank = None, (-1, -1)
        for rec in disk.get(key, []):
            try:
                text = read_text(REPORT_DIR / rec["path"])
            except Exception as e:
                damaged.append((rec.get("title") or rec["path"], str(e)[:60]))
                continue
            mda = cut_mda(text)
            rank = cand_rank(mda)
            if rank > best_rank:
                best = (mda, rec, text)
                best_rank = rank
        if i % 100 == 0:
            log.append(f"切分进度 {i}/{len(todo)}……")
        if best is None:
            continue
        mda, rec, text = best
        if len(mda) < SHORT_MDA:
            lines = [x.strip() for x in text.splitlines() if x.strip()]
            avg = sum(len(x) for x in lines) / max(len(lines), 1)
            trad = sum(1 for ch in text[:100000] if ch in TRAD_CHARS) / max(len(text[:100000]), 1)
            shorts.append((rec.get("title") or rec["path"], len(mda), round(avg, 1), round(trad, 4)))
        rows.append({
            "stkcd": key[0], "year": key[1],
            "name": rec.get("title", ""), "disc_date": rec.get("announce_date", ""),
            "n_char": len(mda), "mda": mda,
        })
    df = pd.DataFrame(rows)
    new_keys = set(zip(df["stkcd"], df["year"].astype(int))) if len(df) else set()

    # 增量合并：重切成功的 key 替换旧行
    if old_df is not None and not full and len(df):
        keep = old_df[~old_df.set_index(["stkcd", "year"]).index.isin(new_keys)]
        df = pd.concat([keep, df], ignore_index=True)
    if len(df):
        df = df.sort_values(["stkcd", "year"]).reset_index(drop=True)
        df.to_parquet(out, index=False)
        df.drop(columns=["mda"]).to_csv(MDA_META_CSV, index=False, encoding="utf-8-sig")

    n_empty = int((df["n_char"] == 0).sum()) if len(df) else 0
    n_short = int((df["n_char"] < SHORT_MDA).sum()) if len(df) else 0
    log.append(f"MD&A 切分完成：共 {len(df)} 个企业-年，本轮重切 {len(todo)}，"
               f"空段 {n_empty}，短段 {n_short}，损坏/不可读 {len(damaged)}")
    if shorts:
        log.append(f"切不出明细（标题, MD&A字数, 行均字数, 繁体占比）前 10 条：")
        for a, b, c, d in shorts[:10]:
            log.append(f"  {a}, {b}, {c}, {d}")
    if damaged:
        log.append(f"损坏/不可读明细前 10 条：")
        for a, b in damaged[:10]:
            log.append(f"  {a}：{b}")
    return {"total": len(df), "recut": len(todo), "empty": n_empty,
            "short": n_short, "damaged": len(damaged)}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="从年报原文切出 MD&A")
    ap.add_argument("--full", action="store_true", help="全量重切；默认增量")
    ap.add_argument("--keys", default="", help="只重切指定企业-年，如 000001:2023")
    args = ap.parse_args()
    run(full=args.full, keys=args.keys)


