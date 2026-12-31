# 桌面版持续集成

[Desktop CI](../.github/workflows/desktop-ci.yml) 在 PR 创建、重新打开和更新时验证拟合并的代码，也支持合并队列。每个 PR 只保留最新一轮运行。工作流不按改动路径过滤，文档变更也会产生必需的检查结果。

## 检查内容

| GitHub 托管环境 | Python | PySide6 Essentials | 检查 |
| --- | --- | --- | --- |
| Windows Server 2025 x64 | 3.11 | 6.10.2 | 新版 Qt、PyInstaller 6.19.0、原生窗口及系统链接 |

只使用 Windows x64。先编译 Python 源码并确认 Qt 能启动，再运行全量测试，将 `QT_SCALE_FACTOR` 设为 `1.5` 重跑 `test_*_ui.py`。两次分别验证 100% 和 150% 缩放，避免缺少依赖时整组界面测试被跳过。

Windows 还会用原生 Qt 平台重跑[各链接入口测试](../tests/test_link_navigation_ui.py)，检查点击后的用户、蓝图、标签页与地址。随后在运行器临时目录用 [DSP蓝图库.spec](../DSP蓝图库.spec) 打包，检查 EXE 使用临时库启动和正常退出，再用 [windows_smoke.py](../tools/windows_smoke.py) 在原生 Qt 窗口点击验证。该步骤会用样例账号检查浏览器网址和资源管理器打开的目录。若没有简体中文字体，工作流校验 [Noto Sans CJK SC](https://github.com/notofonts/noto-cjk/blob/f8d157532fbfaeda587e826d4cd5b21a49186f7c/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf) 的 SHA-256 后只在当前会话加载。

## 取得测试版

登录 GitHub，在 **Actions → Desktop CI** 选择对应提交或 PR 的运行，在 **Artifacts** 下载。文件保留 7 天。

- Windows 分别生成 `DSP-Blueprint-beta-user-win-x64-运行编号-尝试次数.zip` 和 `DSP-Blueprint-beta-admin-win-x64-运行编号-尝试次数.zip`。标准版仍参与验证。完整解压对应测试包，保留 `_internal` 目录，参见[灰测步骤](beta.md)。两份 Beta 未签名，不含账号和本机库。
- `windows-evidence-运行编号-尝试次数` 包含样例窗口的 PNG 截图和 `checks.json`。独立测试分支 `feat/windows-followup` 还包含 `roundtrip.json`、`design.json` 和 6 组[界面对照](design.md)。其[跨版本验证](../tools/windows_roundtrip.py)使用此分支历史中的 `0fa897d` 和本次提交，检查旧库升级、备份恢复、回滚和再次打开。原生验证失败时可查看已生成的记录，若进程过早退出请查阅对应步骤的日志。

CI 不调用本机安装脚本，不改已有 `dist`，不发布 Release。仅为检出代码授予仓库内容读取权限，禁用 Git 凭据持久化，不使用仓库密钥。更新依赖时核对 [GitHub 的 Action 固定版本建议](https://docs.github.com/en/actions/reference/security/secure-use)，同步更新工作流里的完整提交 SHA 和版本注释。

## 仓库管理员设置

1. 在 **Settings → Actions → General** 启用 Actions，允许使用官方 `actions/checkout`、`actions/setup-python`、`actions/upload-artifact`，并确保可用 GitHub 托管的 Windows x64 运行器。外部贡献者的首次运行可能需要维护者批准。
2. 待本仓库成功运行一次后，在 **Settings → Rules → Rulesets** 为目标分支启用分支规则，勾选要求通过 PR 合并和 **Require status checks to pass**，添加来自 GitHub Actions 的 **Desktop CI gate**。已有分支保护也可直接添加该检查。避免给日常合并配置绕过权限。
3. 合并前确认该检查已通过。Windows 检查失败、取消或跳过均无法通过。单独添加工作流不会自动禁止合并。参见 [GitHub 必需状态检查说明](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/collaborating-on-repositories-with-code-quality-features/troubleshooting-required-status-checks)。

个人 fork 的 `review/win-*` 分支会运行 Windows 验证及跨版本备份回滚，证据包含 `roundtrip.json`。原有的 `fix/desktop-review-12`、`feat/profile-settings` 和 `feat/windows-followup` 分支推送也会触发验证，便于首次投稿前检查。上游 PR 独立验证合并结果。工作流进入相应仓库的默认分支后，可在 **Actions → Desktop CI → Run workflow** 选择分支[手动运行](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)。
