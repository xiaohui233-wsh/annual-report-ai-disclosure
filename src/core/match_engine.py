# -*- coding: utf-8 -*-
"""AI 词命中与言行判定的共享匹配引擎（迁移自课程项目 lib/match_engine.py）。

词典扫描与命中句判定的口径一致来源：
- 词命中：最长优先（组合词先于内嵌短词）；含 ASCII 的词条要求命中处
  左右邻字符不是 ASCII 字母/数字（词边界），消除 ARM->AR、email->AI 类假命中。
- 小句切分：，,；; 与句末标点（段层已按句末切句，句内再切小句）。
- 言行判定（对每个 AI 词命中 occurrence）：
  1) 小句内取行为词，类别优先级 deploy > supply > risk > intent，无行为词为 mention；
  2) 前瞻标记覆盖完成义：小句含拟/计划/未来将等，deploy 降为 intent；
  3) 行业/政府主语守卫：小句以行业、市场、政府等开头，deploy/supply 降为 mention；
  4) 让步守卫：小句以虽然/尽管等开头，行为词仅在小句内含公司指称时才计；
  5) deploy 归属三档：主口径 = 行为词与 AI 同小句，或同句含 deploy 且
     句内/前句有公司指称；严格档 = 同小句且小句内含公司指称。
"""
import re
from pathlib import Path

import pandas as pd

# 新结构：词典位于 src/lexicon/（本文件在 src/core/ 下）
LEXICON_DIR = Path(__file__).resolve().parent.parent / "lexicon"

# 词边界字符集：ASCII 字母与数字（含 GLM-4 这类尾数字词条）
_BOUND = r"A-Za-z0-9"
_LETTER = re.compile(f"[{_BOUND}]")
# 小句分隔：逗号、顿号性分号与句末标点（句末标点正常已被段层用尽，防御性保留）
_CLAUSE = re.compile(r"[，,；;。！？]+")


def _is_asciiish(term: str) -> bool:
    """词条含 ASCII 字母或数字即为 ASCII 词条，需要词边界校验。"""
    return any(_LETTER.match(ch) for ch in term)


class TermMatcher:
    """词表编译与命中抽取。"""

    def __init__(self, terms_csv: Path | None = None):
        path = terms_csv or (LEXICON_DIR / "ai_terms_v2.csv")
        t = pd.read_csv(path, dtype={"term": str})
        t = t.assign(_len=t["term"].str.len()).sort_values("_len", ascending=False)
        # 最长优先：Python 正则交替式按序取首个可匹配分支
        self._rx = re.compile("|".join(re.escape(x) for x in t["term"]), re.IGNORECASE)
        self._meta = {row.term: row for row in t.itertuples(index=False)}
        self._lower = {}
        for row in t.itertuples(index=False):
            self._lower.setdefault(row.term.lower(), row)

    def find(self, text: str, boundary: bool = True) -> list[dict]:
        """返回命中列表。boundary=False 复现裸子串口径（修正前对照用）。

        全大写词条（GAN、AI、FPGA 等）要求精确大小写：IGNORECASE 会让 GAN
        命中氮化镓 GaN（半导体材料，非 AI）。含小写词条（chatbot、Llama、
        OpenAI 等）保持大小写不敏感。
        """
        out = []
        for m in self._rx.finditer(text):
            raw = m.group(0)
            meta = self._meta.get(raw) or self._lower.get(raw.lower())
            if meta is None:  # 理论不可达：命中必来自词表
                continue
            if meta.term.isupper() and raw != meta.term:
                continue
            if boundary and _is_asciiish(meta.term):
                left = text[m.start() - 1] if m.start() > 0 else ""
                right = text[m.end()] if m.end() < len(text) else ""
                if (left and _LETTER.match(left)) or (right and _LETTER.match(right)):
                    continue
            out.append({
                "term": meta.term, "start": m.start(), "end": m.end(),
                "generative": int(meta.generative), "family": meta.family,
            })
        return out


def split_clauses(text: str) -> list[tuple[int, int]]:
    """小句区间 [start, end)，按 ，,；; 与句末标点切分。"""
    spans, pos = [], 0
    for m in _CLAUSE.finditer(text):
        if m.start() > pos:
            spans.append((pos, m.start()))
        pos = m.end()
    if pos < len(text):
        spans.append((pos, len(text)))
    return spans


class Rules:
    """言行规则表（speech_act_v2.csv）的编译与判定。"""

    # 类别优先级：数字小者优先（deploy 最强）
    PRIORITY = {"deploy": 1, "supply": 2, "risk": 3, "intent": 4}

    def __init__(self, rules_csv: Path | None = None):
        path = rules_csv or (LEXICON_DIR / "speech_act_v2.csv")
        r = pd.read_csv(path, dtype={"pattern": str, "role": str, "category": str}).dropna(subset=["pattern"])
        self._acts = {}
        for row in r[r["role"] == "act"].itertuples(index=False):
            self._acts.setdefault(row.category, []).append(row.pattern)
        for cat in self._acts:
            self._acts[cat].sort(key=len, reverse=True)
        self.prospective = self._compile(r, "prospective")
        self.concession = self._compile(r, "concession")
        self.subject_guard = self._compile(r, "subject_guard")
        self.company = self._compile(r, "company")

    @staticmethod
    def _compile(r: pd.DataFrame, role: str) -> re.Pattern:
        pats = r.loc[r["role"] == role, "pattern"].tolist()
        return re.compile("|".join(re.escape(x) for x in sorted(pats, key=len, reverse=True)))

    def _clause_acts(self, ctext: str) -> list[str]:
        """小句内命中的行为类别，按优先级排序。"""
        found = []
        for cat, pats in self._acts.items():
            if any(p in ctext for p in pats):
                found.append(cat)
        return sorted(found, key=lambda c: self.PRIORITY[c])

    def classify(self, text: str, hits: list[dict], prev_company: bool = False) -> list[dict]:
        """对每个 AI 命中给言行标签。

        返回字段：term/start/end/label/category/deploy_strict/evidence。
        label 与 category 相同，deploy 在严格档不满足时主口径仍为 deploy；
        deploy_strict 标记严格档（同小句公司指称）是否成立。
        行为词被守卫降级时 label=mention，evidence 记录原因。
        """
        clauses = split_clauses(text)
        sent_company = bool(self.company.search(text))
        # 行为类别逐小句预计算；句级 deploy 供主口径的"同句+指称"路线
        clause_info = []
        for cs, ce in clauses:
            ctext = text[cs:ce]
            acts = self._clause_acts(ctext)
            pros = bool(self.prospective.search(ctext))
            concess = bool(self.concession.match(ctext.lstrip()))
            trend = bool(self.subject_guard.match(ctext.lstrip()))
            comp = bool(self.company.search(ctext))
            clause_info.append((cs, ce, acts, pros, concess, trend, comp))
        sent_deploy = "deploy" in self._clause_acts(text)
        out = []
        for h in hits:
            mid = (h["start"] + h["end"]) / 2
            info = next(((cs, ce, *rest) for cs, ce, *rest in clause_info if cs <= mid < ce),
                        clause_info[-1] if clause_info else (0, len(text), [], False, False, False, False))
            cs, ce, acts, pros, concess, trend, comp = info
            cat = acts[0] if acts else "mention"
            strict_ok = False
            evidence = []
            if pros and cat == "deploy":
                # 前瞻覆盖完成义：拟/计划/未来将等出现的小句，deploy 判为 intent
                cat = "intent"
                evidence.append("前瞻覆盖")
            if concess and not comp and cat != "mention":
                # 让步小句无公司指称：行为描述的是行业/他人，降为 mention
                cat = "mention"
                evidence.append("让步无指称")
            if trend and cat in ("deploy", "supply"):
                # 行业/政府主语守卫：降为 mention
                cat = "mention"
                evidence.append("行业主语")
            if cat == "deploy":
                # 主口径路线一：行为词与 AI 同小句即计；严格档还需小句内公司指称
                strict_ok = comp
            elif cat == "mention" and sent_deploy and (sent_company or prev_company):
                # 主口径路线二：小句无行为词，但同句含 deploy 且句内/前句有公司指称
                cat = "deploy"
                evidence.append("句级deploy+指称")
            out.append({**h, "label": cat, "category": cat,
                        "deploy_strict": bool(cat == "deploy" and strict_ok),
                        "evidence": ";".join(evidence)})
        return out

    def has_company(self, text: str) -> bool:
        return bool(self.company.search(text))
