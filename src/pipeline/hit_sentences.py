# -*- coding: utf-8 -*-
"""hit_sentences：全量扫描正文句，产出命中句级标签层。

迁移自课程项目 06_annotate_sample.py 的 scan_sentences（去掉 300 句抽样，
保留全量命中句标签）。本层是 LLM 判断（llm_judge）与结果明细的直接输入。

口径：正文句（kind=='sentence' 且 >=10 字），TermMatcher 词命中后
Rules.classify 言行判定；句级标签取句内最高优先类别（deploy>supply>intent>risk>mention）。

输出：data/temp/ai_sentence_labels.parquet（stkcd/year/seg_id/text/ai_terms/cats/top）。
用法：python -m src.pipeline.hit_sentences [--keys "000001:2023"] [--suffix _pilot]
"""
import argparse

import pandas as pd
import pyarrow.parquet as pq

from src.config import LABELS_PARQUET, SEGMENTS_PARQUET, TEMP_DIR
from src.core.match_engine import Rules, TermMatcher

PRIO = ("deploy", "supply", "intent", "risk", "mention")


def scan_sentences(matcher: TermMatcher, rules: Rules, keys_sel=None,
                   log_sink: list[str] | None = None) -> pd.DataFrame:
    """全量扫描：返回命中句 DataFrame（stkcd/year/seg_id/text/ai_terms/cats/top）。"""
    log = log_sink if log_sink is not None else []
    hit_rows = []
    sel_str = ({f"{s}_{y}" for s, y in keys_sel} if keys_sel is not None else None)
    n_batch = 0
    for batch in pq.ParquetFile(SEGMENTS_PARQUET).iter_batches(
            batch_size=200_000, columns=["stkcd", "year", "seg_id", "kind", "text"]):
        df = batch.to_pandas()
        if sel_str is not None:
            key = df["stkcd"].astype(str).str.zfill(6) + "_" + df["year"].astype(int).astype(str)
            df = df[key.isin(sel_str)]
        df = df[df["kind"] == "sentence"]
        if df.empty:
            continue
        for stk, yr, seg, text in zip(df["stkcd"], df["year"], df["seg_id"], df["text"]):
            if len(text) < 10:
                continue
            k = (str(stk).zfill(6), int(yr), int(seg))
            hits = matcher.find(text, boundary=True)
            if not hits:
                continue
            labeled = rules.classify(text, hits, prev_company=False)
            cats = sorted({h["category"] for h in labeled}, key=PRIO.index)
            hit_rows.append({
                "stkcd": k[0], "year": k[1], "seg_id": k[2], "text": text,
                "ai_terms": ";".join(sorted({h["term"] for h in labeled})),
                "cats": ";".join(cats), "top": cats[0],
            })
        n_batch += 1
        if n_batch % 10 == 0:
            log.append(f"命中句扫描进度：第 {n_batch} 批，累计命中 {len(hit_rows):,} 句……")
    return pd.DataFrame(hit_rows)


def run(keys: str = "", suffix: str = "", log_sink: list[str] | None = None) -> dict:
    log = log_sink if log_sink is not None else []
    keys_sel = None
    if keys:
        keys_sel = [(s.strip().zfill(6), int(y)) for s, y in
                    (kv.split(":") for kv in keys.split(","))]
    hits = scan_sentences(TermMatcher(), Rules(), keys_sel, log)
    out_path = (TEMP_DIR / f"ai_sentence_labels{suffix}.parquet") if suffix else LABELS_PARQUET
    hits.to_parquet(out_path, index=False)
    dist = hits.top.value_counts().to_dict() if len(hits) else {}
    log.append(f"全量命中句 {len(hits):,}，top 分布 {dist}")
    log.append(f"输出 -> {out_path}")
    return {"hits": len(hits), "top_dist": {k: int(v) for k, v in dist.items()}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--keys", default="", help='逗号分隔 "stkcd:year"，只跑指定键（试跑）')
    ap.add_argument("--suffix", default="")
    args = ap.parse_args()
    run(keys=args.keys, suffix=args.suffix)
