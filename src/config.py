# -*- coding: utf-8 -*-
"""平台全局配置：路径派生与 settings.yaml 装载。业务路径一律从本文件读取。"""
from pathlib import Path

import yaml

# 项目根目录：src/ 的上一级
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 运行数据目录（gitignore，全部可再生）
DATA_DIR = PROJECT_ROOT / "data"
REPORT_DIR = DATA_DIR / "reports"    # 年报原文（保留原始下载格式）
TEMP_DIR = DATA_DIR / "temp"         # 管线中间切片
CLEAN_DIR = DATA_DIR / "clean"       # 正式输出（指标表）

# 元数据台账：管线寻址的唯一依据
MANIFEST_PATH = DATA_DIR / "manifest.csv"

# 中间切片与输出文件名
MDA_PARQUET = TEMP_DIR / "mda_text.parquet"
SEGMENTS_PARQUET = TEMP_DIR / "qa_segments.parquet"
LABELS_PARQUET = TEMP_DIR / "ai_sentence_labels.parquet"
LLM_CACHE_JSONL = TEMP_DIR / "_llm_results.jsonl"
AI_FREQ_PARQUET = CLEAN_DIR / "ai_freq.parquet"
AI_VARIABLES_PARQUET = CLEAN_DIR / "ai_variables.parquet"
MDA_META_CSV = CLEAN_DIR / "mda_meta.csv"

# 词典目录
LEXICON_DIR = PROJECT_ROOT / "src" / "lexicon"

# 配置文件
SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"

# LLM 判断的 prompt 版本：缓存与规则绑定，改规则必须同步改这里
PROMPT_VERSION = "v5-20261203"


def load_settings() -> dict:
    """读取 config/settings.yaml。"""
    with SETTINGS_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def ensure_dirs() -> None:
    """确保运行数据目录存在。"""
    for p in (DATA_DIR, REPORT_DIR, TEMP_DIR, CLEAN_DIR):
        p.mkdir(parents=True, exist_ok=True)
