# 年报文本 AI 披露识别平台

面向沪深 A 股制造业上市公司的年报文本人工智能披露测量平台：从年报获取到披露指标输出，
一条链路完成「获取 -> 切分 -> 识别 -> 判断 -> 聚合」，并提供 Web 操作界面与结果可视化。

识别方法采用「词典扫描 + 规则归类 + LLM 终审」的文本测度框架：MD&A 切分、AI 词典匹配、
言行判定、LLM 句级审核，配合元数据台账寻址与多格式读入。

## 一句话定位

`年报多渠道获取 + 元数据台账 + MD&A 切分 + AI 词典/LLM 双口径识别 + 可视化与导出`

## 功能特性

- **年报获取**：巨潮资讯（主渠道）与沪深交易所官网（备用渠道）按序回退，按股票代码 +
  年份下载年报；本地导入支持 pdf / txt / docx / md 多格式；文件名不可靠，
  代码、年份、标题、披露日期全部记录在元数据台账，管线只按台账寻址。
- **MD&A 切分**：兼容证监会年报准则的多版式标题（第X节/中文序号/纯编号/目录粘连等），
  增量重切与问题池回灌。
- **词典识别**：326 词 AI 词典最长优先匹配（含 ASCII 词边界），言行规则判定
  deploy / supply / intent / mention 与披露层级。
- **LLM 判断**：命中句全量 LLM 审核（temperature=0、JSON mode、指南全文进 system prompt），
  线程池并发、JSONL 断点续跑、失败句自动重试。
- **结果可视化**：年度披露趋势、披露层级分布、分类词频、Top10 企业-年（ECharts）；
  明细表分页筛选；命中句词典 vs LLM 双口径对照；一键导出 CSV / Excel。

## 架构

```text
数据源（巨潮资讯 / 深交所 / 上交所 + 本地上传）
        ↓ 多渠道回退 · 多格式抽取（pdfplumber / python-docx）
元数据台账 data/manifest.csv（代码/年份/标题/披露日期/来源/格式/路径）
        ↓ 按台账寻址
MD&A 切分 -> 质检与句段层 -> AI 词典扫描 -> 命中句层 -> LLM 判断 -> 企业-年聚合
        ↓
data/clean/ai_variables.parquet（企业-年披露指标）
        ↓
FastAPI + Jinja2 + Alpine.js / ECharts 前端
```

## 技术栈

`Python · FastAPI · Jinja2 · Alpine.js · ECharts · pandas · pdfplumber · python-docx · DeepSeek LLM`

## 快速开始

```bash
# 0. 克隆仓库
git clone <本仓库地址>
cd <仓库目录>

# 1. 安装依赖
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 2. 配置环境变量（复制 .env.example 为 .env，LLM 判断需要密钥）
#    DEEPSEEK_API_KEY=sk-...
#    可选：LLM_BASE_URL / LLM_MODEL（默认 DeepSeek 官方接口）

# 3. 启动
python scripts/app.py
```

浏览器打开 `http://127.0.0.1:8780`：

- `/collect` 年报获取：在线下载 / 本地上传 / 整目录导入，台账管理
- `/pipeline` 识别流程：单步执行或一键全跑，进度日志实时滚动
- `/results` 结果可视化：四张图表 + 明细表 + 命中句对照 + CSV/Excel 导出
- `/system` 系统自检：依赖、密钥、数据目录、词典、渠道连通性

## 使用流程

1. 在「年报获取」页输入股票代码与年份区间下载年报（或上传本地文件；
   文件名无法识别代码/年份时在表格中补填后确认导入）。
2. 在「识别流程」页点「一键全跑」；首次使用建议在「LLM 试跑句数上限」填 20 做小批量试点。
   LLM 步中断后重跑会自动跳过已完成句（断点续跑）。
3. 在「结果可视化」页查看图表与明细，点击行查看命中句的词典/LLM 双口径对照，
   筛选后导出 CSV / Excel。

## 界面预览

### 年报获取（`/collect`）

在线下载（股票代码 + 年份区间，按渠道顺序回退）、本地上传、整目录导入，
以及统一寻址用的年报台账（代码/年份/标题/披露日期/来源/格式/状态）。

![年报获取页](docs/collect.png)

### 识别流程（`/pipeline`）

完整链路：MD&A 切分 -> 质检与句段层 -> AI 词典扫描 -> 命中句层 -> LLM 判断 -> 企业-年聚合，
支持单步执行、一键全跑、指定企业-年试跑与断点续跑。

![识别流程页](docs/pipeline.png)

### 结果可视化（`/results`）

年度披露趋势、披露层级分布、分类词频（词典 vs LLM 确认）与 Top10 确认词频企业-年。

![结果可视化页](docs/results.png)

## AI 词典来源

326 词 AI 词典（`src/lexicon/ai_terms_v2.csv`）与言行规则表
（`src/lexicon/speech_act_v2.csv`）针对沪深 A 股制造业上市公司年报（2018—2024 年）
构建，思路为「权威来源为骨架、语料挖掘为补充」：

- 国家知识产权局《关键数字技术专利分类体系（2023）》人工智能分支的技术术语，
  对应一级分类：人工智能关键技术 127 词、通用技术 61 词、硬件平台 28 词；
- 国家标准 GB/T 41867—2022《信息技术 人工智能 术语》的规范表述；
- 《生成式人工智能服务管理暂行办法》相关条款中的法定用语；
- 欧盟统计局（Eurostat）企业 AI 使用调查的英文表述，覆盖年报中的英文写法；
- 对 2018—2024 年沪深 A 股制造业上市公司年报 MD&A 语料挖掘增补的
  AI 术语常见别称（110 词）。

词典自带词边界标记（`ascii_word` 列）与生成式标记（`generative` 列），
匹配时区分整词与子串以控制误命中；每个词条在 `source` 列记录来源出处，
可按来源追溯与筛选。

## 目录结构

```text
src/
  config.py          全局配置装载与路径派生
  core/              词典匹配引擎（词边界、小句切分、言行判定）
  lexicon/           AI 词典与言行规则表（CSV 资产）
  store/             元数据台账
  pipeline/          下载器与识别管线
    channels/        下载渠道（cninfo / szse / sse）
    readers.py       多格式文本抽取
    extract_mda.py   MD&A 切分
    qa_segments.py   质检 + 句段标注层
    ai_freq.py       词典扫描
    hit_sentences.py 命中句层
    llm_judge.py     LLM 判断（并发 + 断点续跑）
    aggregate.py     企业-年聚合
    runner.py        流程编排
  web/               FastAPI 路由与后台任务
web/                 页面模板与静态资源
scripts/app.py       启动入口
config/settings.yaml 年份窗口、渠道顺序、LLM 并发等
```

## 说明

- 运行产生的年报原文、中间切片、识别结果均在 `data/` 下，`.gitignore` 已排除；
  删除 `data/` 不影响程序运行，全部可再生。
- 命令行调试各步：`python -m src.pipeline.extract_mda`、
  `python -m src.pipeline.ai_freq` 等（见各模块 `__main__`）。
- 上交所渠道的公告查询可用，但其 PDF 下载有反爬 JS 挑战，实际下载由
  巨潮/深交所渠道承接；渠道顺序可在 `config/settings.yaml` 调整。

## 许可

本项目基于 [MIT License](LICENSE) 开源。
