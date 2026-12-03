# -*- coding: utf-8 -*-
"""aggregate：LLM 句级结果 -> 企业-年变量表（v5 主口径）。

迁移自课程项目 11_aggregate.py，键宇宙改为 mda_text 全宇宙，
输出 data/clean/ai_variables.parquet。

计数单位 = LLM 确认句内的 AI 词命中次数（切分无关）；
句级多标签按两种口径并行产出：
  非互斥：每句词频计入其类别集合中的每一类（保留混合句的双维信息）；
  互斥主类：deploy > supply > intent > mention 取唯一主类。
disc_level：0 无披露 / 1 仅 mention / 2 intent / 3 supply 或 deploy。
"""
import json

import pandas as pd

from src.config import (AI_FREQ_PARQUET, AI_VARIABLES_PARQUET, LABELS_PARQUET,
                        LLM_CACHE_JSONL, MDA_PARQUET)

PRIORITY = ["deploy", "supply", "intent", "mention"]


def run(log_sink: list[str] | None = None) -> dict:
    log = log_sink if log_sink is not None else []
    # ---------- 载入句级数据 ----------
    hits = pd.read_parquet(LABELS_PARQUET, columns=["stkcd", "year", "seg_id", "ai_terms", "top"])
    hits["key"] = (hits.stkcd.astype(str).str.zfill(6) + "|" +
                   hits.year.astype(int).astype(str) + "|" + hits.seg_id.astype(int).astype(str))
    hits["n"] = hits.ai_terms.astype(str).str.split(";").apply(
        lambda xs: sum(1 for x in xs if x.strip()))

    res = {}
    for line in LLM_CACHE_JSONL.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            res[r["key"]] = r["res"]
        except json.JSONDecodeError:
            continue
    missing = hits.key.map(lambda k: k not in res)
    if missing.any():
        raise ValueError(f"{int(missing.sum())} 个命中句无 LLM 结果，先跑 llm_judge")
    hits["flag"] = hits.key.map(lambda k: res[k]["ai_flag"])
    hits["cats"] = hits.key.map(lambda k: res[k]["cats"])
    bad = (~hits.flag.isin([0, 1]))
    if bad.any():
        raise ValueError(f"{int(bad.sum())} 个句子为失败结果（ai_flag=-1），先补跑 llm_judge")
    hits["cset"] = hits.cats.map(lambda s: {c for c in str(s).split(";") if c in PRIORITY})

    def main_cat(cs):
        return next((c for c in PRIORITY if c in cs), "")
    hits["main"] = hits.cset.map(main_cat)

    conf = hits[hits.flag == 1].copy()
    log.append(f"命中句 {len(hits):,}，LLM 确认 {len(conf):,}，词频合计 "
               f"确认 {conf.n.sum():,} / 词典原始 {hits.n.sum():,}")

    # ---------- 企业-年聚合 ----------
    conf["main_group"] = conf.main.map(
        lambda c: "deploy_w" if c == "deploy" else
                  "supply_w" if c == "supply" else "talk_w")
    g = conf.groupby(["stkcd", "year"])
    agg = pd.DataFrame({
        "ai_freq_llm": g["n"].sum(),                      # 确认词频（主口径分子）
        "n_conf_sent": g.size(),                          # 确认句数
        "deploy_w": g.apply(lambda x: x.loc[x.main_group == "deploy_w", "n"].sum()),
        "supply_w": g.apply(lambda x: x.loc[x.main_group == "supply_w", "n"].sum()),
        "talk_w": g.apply(lambda x: x.loc[x.main_group == "talk_w", "n"].sum()),
    })
    for c in PRIORITY:  # 非互斥
        agg[f"{c}_freq_llm"] = conf.groupby(["stkcd", "year"]).apply(
            lambda x: x.loc[x.cset.map(lambda s: c in s), "n"].sum())
    agg["talk_freq_llm"] = conf.groupby(["stkcd", "year"]).apply(
        lambda x: x.loc[x.cset.map(lambda s: bool(s & {"intent", "mention"})), "n"].sum())
    agg["raw_freq"] = hits.groupby(["stkcd", "year"])["n"].sum()  # 词典原始词频

    # disc_level：0 无 / 1 仅 mention / 2 intent / 3 supply 或 deploy
    def disc_level(cs):
        if cs & {"deploy", "supply"}:
            return 3
        if "intent" in cs:
            return 2
        return 1
    agg["disc_level"] = conf.groupby(["stkcd", "year"])["cset"].apply(
        lambda x: max(disc_level(s) for s in x))

    # ---------- 键宇宙补零（mda_text 全宇宙） ----------
    mt = pd.read_parquet(MDA_PARQUET, columns=["stkcd", "year"])
    uni = pd.DataFrame({
        "stkcd": mt["stkcd"].astype(str).str.zfill(6),
        "year": mt["year"].astype(int),
    }).drop_duplicates()
    log.append(f"键宇宙 {len(uni):,}")
    df = uni.merge(agg.reset_index(), how="left", on=["stkcd", "year"])
    num_cols = [c for c in df.columns if c not in ("stkcd", "year")]
    df[num_cols] = df[num_cols].fillna(0)
    df["disc_level"] = df["disc_level"].fillna(0).astype(int)

    # 命中句键必须全部落在宇宙内
    hit_keys = {(str(s).zfill(6), int(y)) for s, y in zip(hits.stkcd, hits.year)}
    uni_keys = set(zip(uni.stkcd, uni.year))
    outside = hit_keys - uni_keys
    assert not outside, f"{len(outside)} 个命中句键不在宇宙: {sorted(outside)[:5]}"

    # ---------- 词典面板并表（字符分母 + 宽口径稳健性） ----------
    df = df.merge(pd.read_parquet(AI_FREQ_PARQUET)[["stkcd", "year", "n_char", "n_sent",
                                                    "tab_freq", "ai_sent"]],
                  how="left", on=["stkcd", "year"])

    df.to_parquet(AI_VARIABLES_PARQUET, index=False)
    log.append(f"写入 {AI_VARIABLES_PARQUET}  形状 {df.shape}")

    # ---------- 快检 ----------
    log.append("披露层级分布: " + df.disc_level.value_counts().sort_index().to_json())
    ident = bool(((df.deploy_w + df.supply_w + df.talk_w - df.ai_freq_llm).abs() < 1e-9).all())
    log.append(f"恒等检查 deploy_w + supply_w + talk_w == ai_freq_llm：{ident}")
    top = df.nlargest(10, "ai_freq_llm")[["stkcd", "year", "ai_freq_llm", "deploy_w",
                                          "supply_w", "talk_w", "disc_level"]]
    log.append("Top10 确认词频企业-年：\n" + top.to_string(index=False))
    return {"keys": len(df), "confirmed_sent": int(len(conf)), "identity_ok": ident}


if __name__ == "__main__":
    run()
