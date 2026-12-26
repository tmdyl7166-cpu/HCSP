# vendor/ 第三方二进制

> 职责：存放不自建、按许可分发的第三方组件原件。**不放源码改动**，需要改就走 patch 并记录来源与许可。

## 1. 现有内容

`vendor/obs-virtualcam/`

| 文件 | 说明 |
| --- | --- |
| `obs-virtualcam-module64.dll` | 虚拟摄像头 DirectShow 模块（64 位） |
| `virtualcam-install.bat` / `virtualcam-uninstall.bat` | 注册/注销滤镜 |
| `sha256.txt` | 原件哈希，安装前校验 |
| `COPYING` | 许可协议（GPL-2.0） |
| `README.md` | 该组件的使用与限制说明 |

## 2. 红线

- **不得修改 DLL 本体**；升级只能整包替换并更新 `sha256.txt`；
- 分发必须保留 `COPYING`，并在 `docs/legal/THIRD_PARTY_AND_MODEL_NOTICES.md` 登记；
- 程序里引用 `vendor/` 必须经 `app/core/paths.py` 的 `VENDOR_DIR`，禁止写相对路径。

## 3. 安装入口

用户可见入口是 `tools\install_virtualcam.bat`（2026-12-24 从根目录迁入 `tools/`），它会调用本目录的安装脚本。

## 4. 验证

```powershell
python tools\selftest_vcam.py
python tools\model_management\stamp_vendor_hash.py --check
```

## 5. 相关文档

- `docs/legal/THIRD_PARTY_AND_MODEL_NOTICES.md`
- `docs/TROUBLESHOOTING.md`（虚拟摄像头注册失败排查）
