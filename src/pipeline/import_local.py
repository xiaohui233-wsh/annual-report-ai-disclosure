# -*- coding: utf-8 -*-
"""本地年报导入：多格式文件登记入台账。

文件名信息不可靠是本项目的约定：导入时仅做"尽力推断"（六位代码 + 四位年份
的正则），推断不出的条目由界面让用户手动补填代码/年份后确认入台账；
管线侧从不解析文件名，只认台账。

两种入口共用一套登记逻辑：
- Web 上传：collect_api 收到上传文件字节后调 register_bytes()
- 命令行整目录导入：python -m src.pipeline.import_local <目录>，推断失败的
  文件会列出但不登记，提示改走界面补填
"""
import re
import shutil
from pathlib import Path

from src.store import manifest
from src.config import REPORT_DIR, ensure_dirs
from src.pipeline.readers import SUPPORTED_FORMATS

# 文件名推断：六位代码（A股段）+ 四位年份（19xx/20xx）
_STKCD = re.compile(r"(?<!\d)[0-9]{6}(?!\d)")
_YEAR = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")


def infer_meta(filename: str) -> tuple[str | None, int | None]:
    """从文件名尽力推断 (股票代码, 年份)；推不出返回 None。"""
    m = _STKCD.search(filename)
    stkcd = m.group(0) if m else None
    ym = _YEAR.search(filename)
    year = int(ym.group(0)) if ym else None
    return stkcd, year


def register_bytes(filename: str, content: bytes, stkcd: str, year: int,
                   title: str = "", announce_date: str = "",
                   source: str = "local") -> dict:
    """把一份上传文件落盘并写入台账，返回台账记录。

    文件按 report_id 存目录（保留原始扩展名），避免依赖原始文件名。
    """
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in SUPPORTED_FORMATS:
        raise ValueError(f"不支持的格式 .{ext}（支持：{'/'.join(SUPPORTED_FORMATS)}）")
    ensure_dirs()
    rid = manifest.new_id()
    dest_dir = REPORT_DIR / rid
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"report.{ext}"
    dest.write_bytes(content)
    row = {
        "report_id": rid,
        "stkcd": str(stkcd).zfill(6),
        "year": int(year),
        "title": title or Path(filename).stem,
        "announce_date": announce_date,
        "source": source,
        "format": ext,
        "path": dest.relative_to(REPORT_DIR).as_posix(),
        "status": "active",
    }
    manifest.add([row])
    return row


def import_directory(src_dir: str, log_sink: list[str] | None = None) -> dict:
    """整目录导入：登记推断成功的文件，列出推断失败的文件名。"""
    log = log_sink if log_sink is not None else []
    root = Path(src_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"目录不存在：{root}")
    ok, failed = 0, []
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.suffix.lower().lstrip(".") not in SUPPORTED_FORMATS:
            continue
        stkcd, year = infer_meta(f.name)
        if not stkcd or not year:
            failed.append(f.name)
            continue
        register_bytes(f.name, f.read_bytes(), stkcd, year)
        ok += 1
        if ok % 50 == 0:
            log.append(f"已登记 {ok} 份……")
    log.append(f"导入完成：登记 {ok} 份，推断失败 {len(failed)} 份")
    if failed:
        log.append("推断失败（请走界面手动补填代码/年份）：" + "；".join(failed[:20]))
    return {"registered": ok, "failed": failed}


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        print("用法：python -m src.pipeline.import_local <年报目录>")
        raise SystemExit(1)
    import_directory(sys.argv[1])
