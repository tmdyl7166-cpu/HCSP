"""把安装向导面向普通用户的两份纯文本转换为 Inno Setup 可识别的 RTF。

背景：Inno Setup 的 LicenseFile / InfoBeforeFile 直接加载 Markdown 时不会把
``#``、``**``、``-`` 等标记渲染成格式，普通用户看到的是 Markdown 源码。
本脚本从干净的纯文本源生成带字体与 Unicode 转义的 RTF，避免 Markdown 直显。

用法（构建前由人工或构建脚本触发，离线、仅标准库）::

    .\\.venv-build\\Scripts\\python.exe packaging\\make_installer_rtf.py

输入：
  - EULA.md（法律许可，剥除 Markdown 语法后作为许可协议页）
  - 本文件内的 INSTALL_INFO（产品安装信息页）

输出：
  - packaging/license.rtf
  - packaging/install_info.rtf
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"


def rtf_escape(text: str) -> str:
    """非 ASCII 字符转 RTF Unicode 转义；ASCII 控制字符转空格。"""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in "{}\\":
            out.append("\\" + ch)
        elif code < 32:
            out.append(" ")
        elif code < 128:
            out.append(ch)
        else:
            out.append(f"\\u{code}?")
    return "".join(out)


def md_line_to_rtf(line: str) -> str:
    """把一行 Markdown 转成 RTF 片段（标题加粗，行内强调去掉标记）。"""
    stripped = line.rstrip()
    heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
    if heading:
        body = heading.group(2)
        body = re.sub(r"\*\*(.+?)\*\*", r"\1", body)
        return f"\\b {rtf_escape(body)}\\b0"
    body = re.sub(r"\*\*(.+?)\*\*", r"\1", stripped)
    body = re.sub(r"`([^`]+)`", r"\1", body)
    body = re.sub(r"^\s*[-*]\s+", "", body)
    return rtf_escape(body)


def build_rtf(blocks: list[str]) -> str:
    parts: list[str] = []
    for line in blocks:
        if not line.strip():
            parts.append("\\par")
            continue
        parts.append(md_line_to_rtf(line))
        parts.append("\\par")
    body = " ".join(parts)
    return (
        "{\\rtf1\\ansi\\deff0"
        "{\\fonttbl{\\f0\\fnil\\fcharset134 Microsoft YaHei;}}"
        "\\f0\\fs22 " + body + "}"
    )


def eula_blocks() -> list[str]:
    text = (ROOT / "EULA.md").read_text("utf-8")
    blocks: list[str] = []
    for raw in text.splitlines():
        if raw.strip() == "---":
            continue
        blocks.append(raw)
    return blocks


INSTALL_INFO = """夜灵 AI Face Studio 安装信息

产品用途
夜灵 AI Face Studio 是一套安装在本机 Windows 电脑上的 AI 图像与视频处理工作台，支持人脸合成、视频处理、实时合成与虚拟摄像头输出。素材与授权信息默认在本机处理，可按需要接入本地模型或自行配置的云端 API。

主要功能
图片 AI 合成、视频分片处理、AR 实时合成、虚拟摄像头输出、AI 工作台方案预览与返工闭环。

安装内容
主程序、本机运行所需依赖、人脸检测/识别/交换/增强等随包模型，以及功能说明书。无需预装 Python。

支持的系统
Windows 10 / 11 64 位。建议内存 8 GB 以上；本地大模型与视频处理建议 16 GB 以上。支持 CPU 运行，独立显卡可改善处理速度。

模型与 API
人脸基础模型随包内置，安装后离线即可完成基础换脸；基础分析用本地视觉大模型在首次使用时按需下载。若使用云端 API，需在软件内自行填写服务地址与密钥，仅在显式配置后才会向你指定的端点发送必要信息。

用户数据保留
你的项目、输出成果、用户模型、普通设置、日志与备份默认保存在本机。卸载时仅移除程序文件与程序专用缓存、固定激活记录，保留你的作品与项目数据。

首次启动与授权
首次启动在独立授权窗口输入动态验证码或固定激活码。固定激活码通过后本机留存记录，后续启动免输入；动态验证码仅当前会话有效，关闭后不保留。

使用注意
请仅处理你已获得本人授权的素材。合成效果取决于素材质量、光线、姿态、遮挡与本机性能，本软件不承诺在任意机器上达到特定画质水平。安装完成后可在软件内打开完整功能说明书。
"""


def main() -> int:
    license_rtf = build_rtf(eula_blocks())
    (PACKAGING / "license.rtf").write_text(license_rtf, encoding="utf-8", newline="\n")

    info_rtf = build_rtf(INSTALL_INFO.splitlines())
    (PACKAGING / "install_info.rtf").write_text(info_rtf, encoding="utf-8", newline="\n")

    print("已生成 packaging/license.rtf 与 packaging/install_info.rtf")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
