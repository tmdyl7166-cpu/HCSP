; 夜灵 AI Face Studio — Inno Setup 单文件安装程序
; 由 packaging/build_release.py 驱动：onedir 主程序 + 随包模型 + 清单 打包为 HCSP-Setup-<version>-x64.exe
; 主程序 EXE 与本安装程序是两个不同的产物：安装向导由 Inno 提供，主程序为 夜灵 AI Face Studio.exe。

#define AppName "夜灵 AI Face Studio"
#define AppPublisher "NightSpirit Studio"
#ifndef AppVersion
  #define AppVersion "7.0.0.2"
#endif
#ifndef PayloadDir
  #define PayloadDir "C:\HCSP_build\payload"
#endif
#ifndef ReleaseDir
  #define ReleaseDir "D:\A\HCSP\releases"
#endif

[Setup]
; 稳定 AppId：升级/修复安装都登记到同一卸载条目
AppId=67A8A00A-2D87-4712-B650-841298D6B7BD
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppVerName={#AppName} {#AppVersion}
; 默认装到当前用户可写目录，不强制管理员权限；允许向导中改为其他位置
DefaultDirName={localappdata}\NightSpiritAIFaceStudio
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=no
DisableStartupPrompt=yes
; 许可协议与产品信息使用 Inno 可识别的 RTF（由 packaging/make_installer_rtf.py 从干净文本生成），
; 不再直接展示 Markdown 源码。路径相对本 .iss 所在目录解析。
LicenseFile=license.rtf
InfoBeforeFile=install_info.rtf
; 输出
OutputDir={#ReleaseDir}
OutputBaseFilename=HCSP-Setup-v{#AppVersion}-x64
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\夜灵 AI Face Studio.exe
WizardStyle=modern
WizardResizable=no
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
; 仅删除安装时登记的程序文件；运行时产生的 Projects/Outputs/Settings/Logs/Cache/Backups 等用户数据默认保留
CloseApplications=force
RestartIfNeededByRun=no

[Tasks]
Name: "desktopicon"; Description: "Create desktop shortcut"; GroupDescription: "Additional icons:"

[Files]
; 主程序引导 EXE（onedir）
Source: "{#PayloadDir}\夜灵 AI Face Studio.exe"; DestDir: "{app}"; Flags: ignoreversion
; 主程序依赖目录（Python 运行时、Qt、OpenCV、NumPy、ONNX Runtime、FFmpeg、vendor 等）
Source: "{#PayloadDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: recursesubdirs ignoreversion
; 随包必需模型（人脸检测/识别/交换/增强 + OpenCV 后备网络）
Source: "{#PayloadDir}\Models\*"; DestDir: "{app}\Models"; Flags: recursesubdirs ignoreversion
; 发布清单（package/models/tools manifest 与 SHA256 校验和）
Source: "{#PayloadDir}\manifests\*"; DestDir: "{app}\manifests"; Flags: recursesubdirs ignoreversion
; MediaPipe Sidecar（独立 venv 组件；不存在时跳过，不影响主程序与核心换脸）
Source: "{#PayloadDir}\MediaPipeWorker\*"; DestDir: "{app}\MediaPipeWorker"; Flags: recursesubdirs ignoreversion skipifdoesntexist
; 注意：不复制 %LOCALAPPDATA%\HCSP\Tools（可选增强工具由首启自动补齐，不进安装包）

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\夜灵 AI Face Studio.exe"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\夜灵 AI Face Studio.exe"; Tasks: desktopicon

[Run]
; 仅在用户于完成页勾选后启动；静默安装不自动拉起
Filename: "{app}\夜灵 AI Face Studio.exe"; Description: "安装完成后启动 {#AppName}"; Flags: nowait postinstall skipifsilent
; 完成页提供“查看完整功能介绍”入口，用系统默认浏览器打开随包离线 HTML 说明书
Filename: "{app}\_internal\app\resources\功能说明书.html"; Description: "查看完整功能介绍"; Flags: shellexec postinstall skipifsilent

[UninstallRun]
; 卸载阶段先调用主程序清理：清除固定激活记录并写入“重装需固定激活”标记；
; 不删除 Projects/Outputs/用户模型/普通设置/日志/备份。
Filename: "{app}\夜灵 AI Face Studio.exe"; Parameters: "--uninstall-cleanup"; Flags: runhidden; RunOnceId: "hcsp-activation-cleanup"

[UninstallDelete]
; 卸载只清理程序侧空目录与固定激活记录；显式保留用户数据目录（存在内容时不删除）。
Type: filesandordirs; Name: "{app}\manifests"
; 兜底：激活记录若未被卸载清理参数删除，显式移除该单文件（不删除整个 Settings 目录）。
Type: files; Name: "{app}\Settings\activation.json"
