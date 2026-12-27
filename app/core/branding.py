"""产品身份与宣传资料（统一单一来源，离线本地信息）。

本模块是开发者、联系方式、宣传语、业务范围与功能介绍的唯一代码入口；
界面（主界面 / 门禁 / 关于）与安装说明之外的代码都从这里读取，避免多处文案漂移。

规则：
- 未填写的字段留空，由展示层隐藏，不打入占位符；
- 不存放价格、收款账号、激活码或其他秘密；
- 功能描述只对应软件已具备的真实能力；业务范围单列，不与软件功能混写。
"""
from __future__ import annotations

from .paths import APP_NAME, APP_SUBTITLE, APP_VERSION, APP_ORGANIZATION

#: 开发者署名
DEVELOPER = "夜灵"

#: 一句话产品定位
PRODUCT_INTRO = "本地 AI 换脸与视频处理工作台 · 实时换脸 / 离线批量 / 模型中心"

#: 产品宣传主标题（广告词）
SLOGAN = "夜深孤人醉，灵归万重楼"

#: 对外联系地址（Telegram）
TELEGRAM_URL = "http://t.me/lygg999"
TELEGRAM_LABEL = "http://t.me/lygg999"

#: 业务范围（与软件自身功能区分开展示）
SERVICES: tuple[str, ...] = (
    "各类程序，软件，平台开发搭建",
    "国际收款商户，POS机定制代办",
    "美区数据，发信，通道代收",
)

#: 软件已具备的真实功能卡片描述（供主界面/关于区复用）
FEATURE_DESCRIPTIONS: tuple[str, ...] = (
    "人脸素材导入与身份识别，支持多人合影",
    "图片 / 视频 AI 合成，方案先行、确认后执行",
    "AR 自动合成与实时跟踪，短暂丢失保持与身份再确认",
    "批量任务排队、进度跟踪与成果登记",
    "本地模型随包基础换脸，可按需接入你自行配置的云端 API",
)

#: 版权信息
COPYRIGHT = f"© 2026 {DEVELOPER} · {APP_ORGANIZATION}"


def product_profile() -> dict:
    """汇总产品资料，供界面与报告统一读取。

    空字段由展示层判断后隐藏；``product_version`` 自动跟随程序版本，不手写第二份。
    """
    return {
        "product_name": APP_NAME,
        "product_version": APP_VERSION,
        "subtitle": APP_SUBTITLE,
        "developer_name": DEVELOPER,
        "developer_contact": TELEGRAM_URL,
        "contact_label": TELEGRAM_LABEL,
        "support_email": "",          # 未配置，展示层隐藏
        "official_website": "",       # 未配置，展示层隐藏
        "support_url": "",            # 未配置，展示层隐藏
        "copyright": COPYRIGHT,
        "slogan": SLOGAN,
        "advertisement_text": SLOGAN,
        "product_intro": PRODUCT_INTRO,
        "services": list(SERVICES),
        "feature_descriptions": list(FEATURE_DESCRIPTIONS),
    }
