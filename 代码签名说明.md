# 夜灵 AI Face Studio 代码签名说明

**版本：4.2 · 2026-12-21 · 适用于 v6.2.3（含 v6.2.2 / v6.2.1 / v6.1.0 / v6.0.1 / v6.0.0 / v5.2.2 签名口径）**

## 一、当前签名状态

v6.2.3 安装包（`dist/夜灵 AI Face Studio 安装程序.exe`，2026-12-21 02:47:54 构建，1,190,864,906 B / SHA256 `9a265a055909a27c64c023ccf767ddf5f969ea6748d6c360853993530eed232a`）**未进行代码签名**。历史 v6.2.2/v6.2.1/v6.1.0/v6.0.1/v6.0.0/v5.2.2 包同样未签名。

## 二、未签名的影响

1. **Windows SmartScreen 提示**：用户双击未签名的安装程序时，Windows 可能弹出“已被 Windows 保护”对话框，用户需点击“更多信息” → “仍要运行”才能继续安装。
2. **发布者显示为“未知”**：安装过程中的 UAC 提示及程序属性中，发布者将显示为“未知发布者”或“未验证的发布者”。
3. **企业环境策略限制**：部分企业终端安全策略会禁止运行未签名的可执行文件，导致安装被阻断。

## 三、建议动作

如需避免上述问题，建议采取以下任一措施：

| 方案 | 说明 | 适用场景 |
|------|------|----------|
| 采购 OV/EV 代码签名证书 | 使用 DigiCert、Sectigo 等 CA 颁发的代码签名证书，对 `dist/夜灵 AI Face Studio 安装程序.exe` 进行 Authenticode 签名 | 面向企业用户或需消除 SmartScreen 提示的场景 |
| 在发布说明中声明未签名 | 在 `发布说明.md` 中明确标注“安装包未代码签名，Windows SmartScreen 可能提示，用户需手动确认运行” | 个人用户或非企业环境场景 |

## 四、签名后的操作（如采购证书）

若已获得代码签名证书，执行以下步骤：

```powershell
# 使用 signtool 进行签名（需安装 Windows SDK）
signtool sign /f <证书文件.pfx> /p <证书密码> /t http://timestamp.digicert.com "dist\夜灵 AI Face Studio 安装程序.exe"

# 验证签名
signtool verify /v "dist\夜灵 AI Face Studio 安装程序.exe"

# 签名后重新计算 SHA256 并更新校验文件
(Get-FileHash 'dist\夜灵 AI Face Studio 安装程序.exe' -Algorithm SHA256).Hash.ToLower() > dist\SHA256.txt
# 格式：<hash>  夜灵 AI Face Studio 安装程序.exe
```

签名后，**必须**重新运行 `tools/verification/_verify_w3_release.py` 确保 W3 校验仍为 5/5 PASS（签名不会改变文件哈希，但需确认 SHA256.txt 与实际文件一致）。

## 五、声明

本版本 v5.2.2 安装包（含 2026-12-20 第 9 次构建）**未代码签名**。用户在首次运行安装程序时，如遇到 Windows SmartScreen 提示，请点击“更多信息” → “仍要运行”继续安装。这不影响软件功能，只是 Windows 对未签名可执行文件的默认安全提示。

---

© 2026 夜灵工作室（NightSpirit Studio）。保留所有权利。