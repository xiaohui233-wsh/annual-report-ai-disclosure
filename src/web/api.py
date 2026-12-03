# -*- coding: utf-8 -*-
"""
REST API 聚合器：按功能域拆到各模块，这里只负责挂载。

- collect_api   年报获取：在线下载、本地上传/目录导入、台账管理
- pipeline_api  识别流程：单步/一键全跑、进度轮询
- results_api   结果可视化：图表数据、表格分页、命中句明细、导出
- system_api    系统自检
"""
from __future__ import annotations

from fastapi import APIRouter

from src.web import collect_api, pipeline_api, results_api, system_api

router = APIRouter()
router.include_router(system_api.router)
router.include_router(collect_api.router)
router.include_router(pipeline_api.router)
router.include_router(results_api.router)
