"""Windows 友好的原子替换。

`os.replace(tmp, dst)` 在 Windows 上遇到杀毒软件/搜索索引器短暂占用目标或临时文件时
会抛 `PermissionError: [WinError 5] 拒绝访问`；瞬时重试即可通过，不应因此让整个任务失败。
"""
from __future__ import annotations

import os
import time


def replace_with_retry(src: str, dst: str, attempts: int = 12, delay: float = 0.05) -> None:
    """`os.replace` 遇 PermissionError 时短暂退避重试；其它错误与最终失败原样抛出。"""
    tries = max(1, int(attempts))
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i >= tries - 1:
                raise
            time.sleep(float(delay) * (i + 1))
