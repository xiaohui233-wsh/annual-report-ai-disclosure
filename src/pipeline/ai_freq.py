# -*- coding: utf-8 -*-
"""ai_freq：按 v2 词表与言行规则，从 qa_segments 生成企业-年 AI 文本指标。

迁移自课程项目 05_ai_freq.py，键宇宙改为「mda_text 全宇宙企业-年」。

两段式扫描（词典先行，命中才判定）：
- 第一段（唯一的全量成本）：TermMatcher 编译词表为最长优先交替正则一次扫描，
  含 ASCII 词边界校验；无命中的段落直接跳过全部后续逻辑；
- 第二段（可忽略成本）：仅对命中句做小句切分、言行判定与公司指称归属
  （match_engine.Rules）。

口径：
- 主口径只计正文句（kind=='sentence' 且长度>=10 的分析句）；
- 表格行只做第一段命中计数（tab_freq）与字符累计（tab_char），供宽口径稳健性；
- 标题、纯数字行、密集短行不计入任何指标；
- 词频单位为命中 occurrence：一句出现两个不同 AI 词计 2 次；
- 公司指称句际继承：前一句含公司指称则本句可继承主语。

输出：data/clean/ai_freq.parquet（键 stkcd, year）。
用法：python -m src.pipeline.ai_freq [--keys "000915:2022,002028:2023"] [--suffix _pilot]
"""
import argparse
import random
import time
from collections import defaultdict

import pandas as pd
import pyarrow.parquet as pq

from src.config import (AI_FREQ_PARQUET, CLEAN_DIR, MDA_PARQUET,
                        SEGMENTS_PARQUET, TEMP_DIR)
from src.core.match_engine import Rules, TermMatcher


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keys", default="", help='逗号分隔 "stkcd:year"，只跑指定键（试跑）')
    ap.add_argument("--sample", type=int, default=0, help="随机抽样 N 个企业-年（试跑计时）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--suffix", default="", help="输出文件名后缀；试跑用 _pilot 落 data/temp")
    return ap.parse_args()


def scan(matcher: TermMatcher, rules: Rules, keys_sel=None,
         log_sink: list[str] | None = None) -> defaultdict:
    """全量/选键扫描。keys_sel 为 None 时跑全量，否则只跑给定 (stkcd, year) 集合。"""
    log = log_sink if log_sink is not None else []
    pf = pq.ParquetFile(SEGMENTS_PARQUET)
    agg: defaultdict = defaultdict(lambda: defaultdict(int))
    prev_comp: dict[tuple[str, int], bool] = {}
    sel_str = ({f"{s}_{y}" for s, y in keys_sel} if keys_sel is not None else None)
    n_batch = 0

    for batch in pf.iter_batches(batch_size=200_000, columns=["stkcd", "year", "kind", "text"]):
        df = batch.to_pandas()
        if sel_str is not None:
            key = df["stkcd"].astype(str).str.zfill(6) + "_" + df["year"].astype(int).astype(str)
            df = df[key.isin(sel_str)]
            if df.empty:
                continue
        # ---- 正文句：第一段词典命中 + 第二段言行判定（主口径） ----
        sent = df[df["kind"] == "sentence"]
        for stk, yr, text in zip(sent["stkcd"], sent["year"], sent["text"]):
            if len(text) < 10:          # 非分析句：不计数，也不参与指称继承
                continue
            k = (str(stk).zfill(6), int(yr))
            a = agg[k]
            a["n_sent"] += 1
            a["n_char"] += len(text)
            hits = matcher.find(text, boundary=True)   # 第一段：词典命中
            if not hits:
                prev_comp[k] = rules.has_company(text)
                continue
            # 第二段：仅命中句做小句切分与言行判定
            labeled = rules.classify(text, hits, prev_company=prev_comp.get(k, False))
            prev_comp[k] = rules.has_company(text)
            a["ai_freq"] += len(labeled)
            a["ai_sent"] += 1
            for h in labeled:
                a[h["category"]] += 1
                a["deploy_strict"] += int(h["deploy_strict"])
                a["gen"] += h["generative"]
        # ---- 表格行：仅第一段命中计数（宽口径） ----
        tab = df[df["kind"] == "table"]
        for stk, yr, text in zip(tab["stkcd"], tab["year"], tab["text"]):
            k = (str(stk).zfill(6), int(yr))
            hits = matcher.find(text, boundary=True)
            if hits:
                agg[k]["tab_freq"] += len(hits)
                agg[k]["tab_char"] += len(text)
        n_batch += 1
        if n_batch % 10 == 0:
            log.append(f"词典扫描进度：第 {n_batch} 批……")
    return agg


def run(keys: str = "", sample: int = 0, seed: int = 42, suffix: str = "",
        log_sink: list[str] | None = None) -> dict:
    """词典扫描主流程（函数化，供 Web 后台任务调用）。"""
    log = log_sink if log_sink is not None else []
    matcher = TermMatcher()
    rules = Rules()

    keys_sel = None
    if keys:
        keys_sel = [(s.strip().zfill(6), int(y)) for s, y in
                    (kv.split(":") for kv in keys.split(","))]
    elif sample:
        mt = pd.read_parquet(MDA_PARQUET, columns=["stkcd", "year"])
        all_keys = sorted(set(zip(mt["stkcd"].astype(str).str.zfill(6), mt["year"].astype(int))))
        keys_sel = random.Random(seed).sample(all_keys, sample)

    t0 = time.time()
    agg = scan(matcher, rules, keys_sel, log)
    dt = time.time() - t0

    rows = []
    for (stk, yr), a in sorted(agg.items()):
        rows.append({
            "stkcd": stk, "year": yr, "n_sent": a["n_sent"], "n_char": a["n_char"],
            "ai_freq": a["ai_freq"], "ai_sent": a["ai_sent"], "gen_freq": a["gen"],
            "deploy_freq": a["deploy"], "deploy_strict_freq": a["deploy_strict"],
            "supply_freq": a["supply"], "intent_freq": a["intent"],
            "risk_freq": a["risk"], "mention_freq": a["mention"],
            "talk_freq": a["mention"] + a["intent"],
            "tab_freq": a["tab_freq"], "tab_char": a["tab_char"],
        })
    out = pd.DataFrame(rows)
    if keys_sel is None:
        # 全量时补齐键宇宙（无分析句的键计 0）
        mt = pd.read_parquet(MDA_PARQUET, columns=["stkcd", "year"])
        universe = pd.DataFrame({
            "stkcd": mt["stkcd"].astype(str).str.zfill(6),
            "year": mt["year"].astype(int),
        }).drop_duplicates()
        out = (universe.merge(out, how="left", on=["stkcd", "year"])
               .fillna(0).sort_values(["stkcd", "year"]).reset_index(drop=True))
    out_path = (TEMP_DIR / f"ai_freq{suffix}.parquet") if suffix else AI_FREQ_PARQUET
    out.to_parquet(out_path, index=False)

    log.append(f"词典扫描耗时 {dt:.1f}s，键数 {len(out):,}，分析句 {out['n_sent'].sum():,.0f}")
    log.append(f"命中 {out['ai_freq'].sum():,.0f} 次 / 命中句 {out['ai_sent'].sum():,.0f} 句，"
               f"生成式 {out['gen_freq'].sum():,.0f}")
    log.append(f"deploy 主 {out['deploy_freq'].sum():,.0f}（严格 {out['deploy_strict_freq'].sum():,.0f}）"
               f"，supply {out['supply_freq'].sum():,.0f}，intent {out['intent_freq'].sum():,.0f}，"
               f"mention {out['mention_freq'].sum():,.0f}")
    log.append(f"输出 -> {out_path}")
    return {"keys": len(out), "ai_freq": int(out["ai_freq"].sum()),
            "ai_sent": int(out["ai_sent"].sum()), "seconds": round(dt, 1)}


if __name__ == "__main__":
    args = parse_args()
    run(keys=args.keys, sample=args.sample, seed=args.seed, suffix=args.suffix)
