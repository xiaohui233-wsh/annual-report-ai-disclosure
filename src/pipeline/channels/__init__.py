# -*- coding: utf-8 -*-
"""渠道注册表：按 settings.yaml 的 download_channels 顺序取渠道实例。"""
from __future__ import annotations

from src.config import load_settings

from .base import Announcement, Channel, filter_title
from .cninfo import CninfoChannel
from .sse import SseChannel
from .szse import SzseChannel

_CHANNELS: dict[str, type[Channel]] = {
    CninfoChannel.name: CninfoChannel,
    SzseChannel.name: SzseChannel,
    SseChannel.name: SseChannel,
}


def channel_names() -> list[str]:
    return list(_CHANNELS)


def ordered_channels(prefer: str = "") -> list[Channel]:
    """按配置顺序返回渠道；prefer 指定时把该渠道提到最前。"""
    names = list(load_settings().get("download_channels", []))
    names = [n for n in names if n in _CHANNELS]
    if prefer in _CHANNELS:
        names = [prefer] + [n for n in names if n != prefer]
    return [_CHANNELS[n]() for n in names]


__all__ = ["Announcement", "Channel", "filter_title", "channel_names", "ordered_channels"]
