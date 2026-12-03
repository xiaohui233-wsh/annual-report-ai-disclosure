# -*- coding: utf-8 -*-
"""runner：识别流程编排。单步函数供 Web 后台任务直接调用，run_all 一键全跑。

步骤：切 MD&A -> QA+句段 -> 词典扫描 -> 命中句层 -> LLM 判断 -> 聚合。
"""
from __future__ import annotations

from src.pipeline import aggregate, ai_freq, extract_mda, hit_sentences, llm_judge, qa_segments

STEPS = ("mda", "qa", "freq", "hits", "llm", "aggregate")
STEP_LABELS = {
    "mda": "切分 MD&A",
    "qa": "质检与句段切分",
    "freq": "AI 词典扫描",
    "hits": "命中句层",
    "llm": "LLM 判断",
    "aggregate": "企业-年聚合",
}


def run_step(step: str, log_sink: list[str] | None = None, **kwargs) -> dict:
    """执行单步。kwargs 转发各步参数（如 llm 的 limit、mda 的 full/keys）。"""
    log = log_sink if log_sink is not None else []
    log.append(f"=== {STEP_LABELS.get(step, step)} 开始 ===")
    if step == "mda":
        return extract_mda.run(log_sink=log, **kwargs)
    if step == "qa":
        return qa_segments.run(log_sink=log, **kwargs)
    if step == "freq":
        return ai_freq.run(log_sink=log, **kwargs)
    if step == "hits":
        return hit_sentences.run(log_sink=log, **kwargs)
    if step == "llm":
        return llm_judge.run(log_sink=log, **kwargs)
    if step == "aggregate":
        return aggregate.run(log_sink=log, **kwargs)
    raise ValueError(f"未知步骤：{step}")


def run_all(log_sink: list[str] | None = None, llm_limit: int = 0) -> dict:
    """一键全跑：按序执行全部步骤；llm_limit>0 时 LLM 只跑前 N 句（试点模式）。"""
    log = log_sink if log_sink is not None else []
    results = {}
    results["mda"] = run_step("mda", log)
    results["qa"] = run_step("qa", log)
    results["freq"] = run_step("freq", log)
    results["hits"] = run_step("hits", log)
    results["llm"] = run_step("llm", log, limit=llm_limit)
    results["aggregate"] = run_step("aggregate", log)
    log.append("=== 全流程完成 ===")
    return results
