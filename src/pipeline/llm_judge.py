# -*- coding: utf-8 -*-
"""llm_judge：全量命中句 LLM 审核（v5 规则，可断点续跑）。

迁移自课程项目 07_llm_annotate.py（prompt 与 JSON 输出规范）与
10_llm_full.py（并发 + JSONL 断点缓存 + 失败重试）。改造点：
- key 与接口地址/模型名从 .env 读取（去掉 winreg 注册表回退）；
- 去掉高峰时段闸门、法定节假日表与防休眠（Web 界面手动控制即可）；
- 输出统一落 data/temp/_llm_results.jsonl，键 = stkcd|year|seg_id。

稳定性工程：temperature=0、JSON mode、输出字段锁死；标注指南全文进
system prompt（含排除清单）；逐句请求 + JSONL 缓存断点续跑。

用法：
  python -m src.pipeline.llm_judge                # 全量
  python -m src.pipeline.llm_judge --limit 100    # 只跑前 100 句（试点）
  python -m src.pipeline.llm_judge --workers 16   # 并发数，默认取 settings.yaml
"""
import argparse
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

from src.config import LABELS_PARQUET, LLM_CACHE_JSONL, PROMPT_VERSION, load_settings

# ---------- v5 标注指南（迁移自课程 07，缓存与规则绑定 PROMPT_VERSION） ----------
ALLOWED = ("deploy", "supply", "intent", "mention")

SYSTEM = """你是上市公司年报文本的独立标注员，对给定句子做 AI 内容标注。只依据句子文本判断，禁止假设句外信息。

【任务A】判断该句是否包含与人工智能技术相关的实质内容（ai_flag：1 含，0 不含）。
句中出现下列 AI 技术词（或其产品名）且是在说这件事本身，才算 AI 内容：
人工智能、AI、大模型、深度学习、机器学习、神经网络、机器视觉、工业视觉、智能驾驶、
辅助驾驶、自动驾驶、无人驾驶、智能座舱、具身智能、多模态、智能体、AGI、RAG、智算中心、
智能算力、算力、人形机器人、语音识别、图像识别、知识图谱、NLP、LLM、AIGC、生成式人工智能、
ChatGPT、DeepSeek、生物特征识别（指纹/人脸/虹膜识别）等。
【严格排除】以下词即使出现也不算 AI：智能电网、智能家居、智能制造、智慧城市、智慧工厂、
智能工厂、智能仓储、智能穿戴、智能手表、智能手机、智能终端、数字孪生、缺陷检测、工业大脑、
城市大脑、智能物流、自动化、信息化、数字化、图像传感（摄像头/传感器硬件）——
除非句中同时出现上述 AI 技术词。

【任务B】对句中每一处 AI 提及，判断其言行类别（category）。五类定义与边界：

- deploy：本公司（含子公司）在自身经营、生产、研发、管理中已应用或正在应用 AI。
  证据词形：已应用/已上线/已投产/已部署/建成/量产/本地化部署；"应用/借助/利用/采用 AI 技术
  做某事"也判 deploy。
  注意：仅凭"实现了、推动、引领、承担、通过备案"不足以判 deploy——必须有正在使用或
  已建成的证据；"积极探索……（未来）落地"是 intent 不是 deploy。
- supply：本公司对外提供含 AI 能力的产品、方案或服务：推出/发布/上线 AI 产品、销售 AI
  解决方案、产品内嵌 AI 能力或直接服务 AI 场景（如激光雷达感知方案、指纹识别方案、
  AI 芯片设计、智能座舱方案）。仅为 AI 产业提供通用零部件或结构件（不含 AI 能力）不算。
- intent：计划、拟、未来将、积极探索、布局中、研发/建设中尚未落地。
  注意：样机试制、调试验收、备案、审批完成但尚未投入实际使用或未推向市场的，
  仍属 intent 不是 deploy；与高校/实验室合作研究属研发布局，也是 intent，
  除非句中有已建成或已应用的成果证据。
- mention：仅提及技术本身、行业趋势、政策动向、其他机构动向，无本公司 AI 行为；
  或 AI 词出现在机构名称等专名中（如"人工智能学院"）；
  纯风险提示句（AI 的技术/合规/伦理/数据安全风险，无公司行动）也归 mention。

主语规则：判 deploy/supply/intent 时行为主语必须是本公司或其子公司/项目；主语是政府、
行业、客户或竞争对手的，一律 mention（风险披露除外）。

【deploy 与 supply 的判别规则】先回答一个问题：AI 能力体现在公司"卖出去的东西"上，
还是公司"自己经营中使用"？
- 卖出去的（产品/解决方案/服务/客户/订单/收入/覆盖某行业场景） -> supply；
  "结合 AI 技术实现了XX监测/预警/检测（描述产品功能或技术成果）"若面向客户或行业
  应用场景，也判 supply。
- 自己用的（内部生产/管理/研发/运营系统/降本增效） -> deploy。
- 一句话里两类都有 -> 分别标注，不合并。
- 仅"智能"二字而无具体 AI 技术词的句子（如"智能化转型""智能工厂"），ai_flag=0。
- VR/AR 作为技术领域提及视为 AI 内容（与词表口径一致），无公司动作时判 mention。

【示例】
1. "公司基于机器视觉和深度学习技术建成智能激光焊接平台，已应用于船舶制造" -> deploy
2. "公司推出行业大模型解决方案，已在多家银行客户落地" -> supply
3. "随着自动驾驶技术的发展，各地先后出台支持政策" -> mention
4. "公司将积极探索人形机器人技术的革新，持续加大研发投入" -> intent
5. "通过应用人工智能技术，公司建立了会员数据分析管理系统" -> deploy
6. "渣土车监管系统解决方案通过视频 AI 技术智能检测车辆冲洗情况" -> supply

【输出】仅输出一个 JSON 对象（不要输出其他文字）：
{"ai_flag": 0或1,
 "mentions": [{"term": "AI词", "category": "deploy|supply|intent|mention"}],
 "rationale": "不超过30字的理由"}
若句子无 AI 内容，ai_flag=0 且 mentions 为空数组。"""

# ---------- 请求封装 ----------
STATS = {"ok": 0, "fail": 0, "tok_in": 0, "tok_out": 0}
SLOCK = threading.Lock()


def llm_config() -> dict:
    """从 .env 与 settings.yaml 组装 LLM 调用配置。"""
    base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/chat/completions").strip()
    model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    cfg = load_settings().get("llm", {})
    return {"url": base, "model": model, "key": key,
            "workers": int(cfg.get("workers", 16)),
            "max_tokens": int(cfg.get("max_tokens", 800)),
            "timeout": int(cfg.get("timeout", 90)),
            "retry_rounds": int(cfg.get("retry_rounds", 3))}


def call_one(cfg: dict, text: str) -> dict:
    """单句 LLM 判断：内含 4 次快速重试，失败返回 ai_flag=-1。"""
    payload = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"句子：{text}"},
        ],
        "temperature": 0,
        "max_tokens": cfg["max_tokens"],
        "response_format": {"type": "json_object"},
    }
    last = ""
    for _ in range(4):
        try:
            r = requests.post(cfg["url"], headers={"Authorization": f"Bearer {cfg['key']}"},
                              json=payload, timeout=cfg["timeout"])
            r.raise_for_status()
            body = r.json()
            ch = body["choices"][0]
            content = (ch["message"].get("content") or "").strip()
            if not content:
                raise ValueError(f"空 content（finish={ch.get('finish_reason')}）")
            obj = json.loads(content)
            mentions = [{"term": str(m.get("term", ""))[:30], "category": m["category"]}
                        for m in obj.get("mentions", [])
                        if m.get("category") in ALLOWED and m.get("term")]
            with SLOCK:
                STATS["ok"] += 1
                STATS["tok_in"] += body.get("usage", {}).get("prompt_tokens", 0)
                STATS["tok_out"] += body.get("usage", {}).get("completion_tokens", 0)
            return {"ai_flag": int(obj.get("ai_flag", 0)),
                    "cats": ";".join(m["category"] for m in mentions),
                    "rationale": str(obj.get("rationale", ""))[:60]}
        except Exception as e:
            last = str(e)[:100]
            time.sleep(1.5)
    with SLOCK:
        STATS["fail"] += 1
    return {"ai_flag": -1, "cats": "", "rationale": f"ERROR:{last}"}


def run(limit: int = 0, workers: int = 0, log_sink: list[str] | None = None) -> dict:
    """LLM 全量判断主流程：断点续跑（JSONL 增量落盘）+ 失败句末尾重试。"""
    log = log_sink if log_sink is not None else []
    cfg = llm_config()
    if workers:
        cfg["workers"] = workers
    assert cfg["key"], "缺 DEEPSEEK_API_KEY：请复制 .env.example 为 .env 并填写密钥"

    hits = pd.read_parquet(LABELS_PARQUET, columns=["stkcd", "year", "seg_id", "text"])
    rows = [{"key": f"{str(r.stkcd).zfill(6)}|{r.year}|{r.seg_id}",
             "text": str(r.text)} for r in hits.itertuples()]
    if limit:
        rows = rows[:limit]

    cache: dict[str, dict] = {}
    if LLM_CACHE_JSONL.exists():
        for line in LLM_CACHE_JSONL.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                cache[rec["key"]] = rec["res"]
            except json.JSONDecodeError:
                continue
    todo = [r for r in rows if r["key"] not in cache]
    log.append(f"prompt={PROMPT_VERSION}  句子 {len(rows):,}  缓存 {len(cache)}  待跑 {len(todo):,}")
    if todo:
        fh = LLM_CACHE_JSONL.open("a", encoding="utf-8")
        lock = threading.Lock()
        t0 = time.time()
        done_n = 0

        def work(row):
            return row["key"], call_one(cfg, row["text"])

        with ThreadPoolExecutor(max_workers=cfg["workers"]) as ex:
            futs = [ex.submit(work, r) for r in todo]
            for fut in as_completed(futs):
                k, res = fut.result()
                with lock:
                    cache[k] = res
                    fh.write(json.dumps({"key": k, "res": res}, ensure_ascii=False) + "\n")
                    done_n += 1
                    if done_n % 200 == 0 or done_n == len(todo):
                        fh.flush()
                        rate = done_n / (time.time() - t0) * 60
                        eta = (len(todo) - done_n) / max(rate, 1) / 60
                        log.append(f"  {done_n:,}/{len(todo):,}  {rate:.0f}句/分钟  "
                                   f"失败{STATS['fail']}  剩余≈{eta:.1f}h")
        fh.close()

        # 失败句自动重跑（最多 retry_rounds 轮）
        for rnd in range(cfg["retry_rounds"]):
            fails = [r for r in rows if r["key"] in cache and cache[r["key"]]["ai_flag"] == -1]
            if not fails:
                break
            log.append(f"第 {rnd + 1} 轮重跑失败句 {len(fails)}")
            fh = LLM_CACHE_JSONL.open("a", encoding="utf-8")
            with ThreadPoolExecutor(max_workers=8) as ex:
                for k, res in ex.map(work, fails):
                    with lock:
                        cache[k] = res
                        fh.write(json.dumps({"key": k, "res": res}, ensure_ascii=False) + "\n")
            fh.flush()
            fh.close()

    n_flag1 = sum(1 for r in rows if cache.get(r["key"], {}).get("ai_flag") == 1)
    n_fail = sum(1 for r in rows if cache.get(r["key"], {}).get("ai_flag") == -1)
    log.append(f"完成：确认 AI 句 {n_flag1:,}/{len(rows):,}，失败 {n_fail}，"
               f"tokens {STATS['tok_in']:,} in / {STATS['tok_out']:,} out")
    return {"rows": len(rows), "confirmed": n_flag1, "failed": n_fail}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 句（0=全量）")
    ap.add_argument("--workers", type=int, default=0, help="并发数（0=取 settings.yaml）")
    args = ap.parse_args()
    run(limit=args.limit, workers=args.workers)
