# PR #1 指定实例试部署手册

**尚未部署。** [#31](https://github.com/mmxts/dsp-blueprint-library/issues/31) 只涉及维护者指定的一台实例和 [PR #1 的最后一次提交](https://github.com/mmxts/dsp-blueprint-library/commit/01366ca2c1c9c58dbbe929cb6566e29f263022e5)。维护者尚未提供完整连接条件。Windows CI 只在回环环境中演练，不能证明目标实例、证书或外部网络可用。

## 1. 私下确认授权和目标

维护者和操作人先在私下渠道核对目标实例标识、Windows 环境、登录方式与主机身份、允许访问的来源、专用 HTTPS 入口、证书管理人、测试时段和撤场负责人。明确授权范围包括哪些目录、监听端口、网关和访问规则。任何一项与实际环境不符都停止操作。不要修改其他实例或共用站点。

在授权前只准备离线材料。不要把地址、实例标识、远程连接信息、证书私钥、凭据或真实用户数据写进仓库、Issue、PR、构建参数或验证记录。

## 2. 在可信 Windows 工作机核验固定版本

使用 Git、Python 3.11 x64 和包含本手册及打包工具的完整检出。该检出还必须有 PR #1 原提交及其全部源码对象。PR #1 通过合并提交 bc8e98f 纳入主分支，浅克隆可能缺少父提交。缺少对象时，先从可信仓库补齐原 PR 历史，再离线核验。以下 PowerShell 命令从工具所在仓库根目录执行。

```powershell
$Commit = '01366ca2c1c9c58dbbe929cb6566e29f263022e5'
$Actual = git --no-replace-objects rev-parse --verify "$Commit^{commit}"
if ($LASTEXITCODE -ne 0 -or $Actual -ne $Commit) { throw 'PR #1 提交未核实' }
git --no-replace-objects cat-file -e "$Commit^{tree}"
if ($LASTEXITCODE -ne 0) { throw '缺少 PR #1 源码树' }
```

从可信的 Windows CI 运行下载并展开 `windows-evidence`，取出 `pr1-server.zip` 和 `deployment.json`。核对 CI 来源、报告中的 `revision` 和 `sha256`。其中 `complete` 为真仅代表回环演练完成，`online_verified` 仍为假。不要只依赖与包一起收到的摘要。可在可信检出中自行重建到新文件，获取独立的对照摘要。请预先创建存放文件和解包目录的父目录。

```powershell
# 仅在自行重建时执行
$Package = Read-Host '输入尚不存在的 ZIP 文件完整路径'
python -X utf8 -B tools/pr1_bundle.py build "$Package"
if ($LASTEXITCODE -ne 0) { throw '打包失败' }
```

核验及解包时，使用上一步选定的包和一个尚不存在的目录。工具使用本机 Git 中的固定版源码核对包内容。任何摘要、文件或版本不一致均停止，不用通用解压工具绕过校验。

```powershell
$Package = Read-Host '输入待核验 ZIP 文件完整路径'
$Expected = Read-Host '输入已独立核实的 SHA-256'
if ((Get-FileHash -LiteralPath $Package -Algorithm SHA256 -ErrorAction Stop).Hash -ne $Expected.Trim()) {
    throw '包摘要不符'
}
$Stage = Read-Host '输入尚不存在的解包目录完整路径'
python -X utf8 -B tools/pr1_bundle.py extract "$Package" "$Stage"
if ($LASTEXITCODE -ne 0) { throw '源码核对或解包失败' }
```

包只提供 `dspm` 和 `dspbp` 下的 57 个 Python 源文件。Windows 客户端另取维护者核实的 PR #1 测试版，或由维护者从上述固定提交构建。不要替换为后续 Beta、合并后的主分支或其他版本。另从该提交准备公开样例 `tests/fixtures/blueprint1.txt`，无需复制任何玩家的本机库。

## 3. 授权后在指定实例准备服务

1. 再次核对实例身份和变更范围。保存拟变更的专用网关配置和访问规则副本，记录原有监听状态。若选定端口已占用，请维护者重新分配，保留原进程。
2. 在新的受限目录中分别放置已核验的服务源码、独立测试库和私有备份。若通过工作机转运，按相对路径逐文件比对解包前后的源码清单及 SHA-256，排除额外文件。禁止使用链接目录或接入正式库。
3. 使用独立的非管理员 Windows 服务账号。仅授予 Python 和源码读取执行权限、测试库及必要临时目录读写权限。备份目录和网关密钥分别由授权备份人员和网关管理人保管。服务账号无权改写程序或读取网关私钥。
4. 在可信 Python 3.11 x64 环境中，从核验后的源码根目录启动。此目录下应直接看到 `dspm` 和 `dspbp`。服务只用 Python 标准库，无需安装桌面组件。确认无额外的 Python 模块搜索路径。首次运行由操作人使用受限账号在私有控制台初始化空库，交互输入专用管理员名和独立强密码。不要把密码作为命令行参数。

```powershell
$Service = Read-Host '输入核验后服务源码根目录的完整路径'
Set-Location -LiteralPath $Service -ErrorAction Stop
$Library = Read-Host '输入专用测试库的新目录完整路径'
if (Test-Path -LiteralPath $Library) { throw '首次初始化必须使用新目录' }
New-Item -ItemType Directory -Path $Library -ErrorAction Stop | Out-Null
python -X utf8 -B -m dspm.cli init-admin --data-dir "$Library"
if ($LASTEXITCODE -ne 0) { throw '初始化失败，先检查新库状态' }
```

再次启动只执行下面的服务命令，核对 `$Library` 指向已初始化的独立库。保持注册关闭，不启用旧网页、本机模式或游戏同步。先在受控前台运行，确认只监听本机回环。若委托已有进程管理器托管，固定相同的账号、工作目录、解释器、参数和停止方式。

```powershell
$Port = [int](Read-Host '输入已批准的未占用回环端口')
if ($Port -lt 1 -or $Port -gt 65535) { throw '端口无效' }
python -X utf8 -B -m dspm.cli serve --remote --data-dir "$Library" --port $Port
```

## 4. 限制访问并准备测试账号

按[远程桌面模式](remote.md)配置同机 HTTPS 网关。只开放获准测试来源的专用入口，应用监听端口保持对外关闭。先只允许维护者连接，核实证书域名、有效期、完整信任链及客户端信任。遇到证书错误立即停止，不能关闭校验或改用跨机明文。

- 仅转发 `/api/`，保留方法、路径、参数、响应码和客户端传入的 `Authorization`、`X-DSPM-Remote`、`Content-Type`。上游 `Host` 对应真实回环监听和端口。禁止补写身份、重定向和 API 缓存。
- 使用完整请求长度，必要时先缓冲，JSON 请求体上限 24 MiB。限制登录频率、并发及超时。网关不记录认证头、请求体、响应体、查询串和邀请码路径，不提供源码、库、备份或日志下载。
- 在获准 Windows 客户端使用完整解压的固定版 EXE。每个测试角色使用独立工作目录。入口是维护者私下确认的 HTTPS 根地址，不含账号、密码、路径或参数。

```powershell
$Client = Read-Host '输入已核实的 PR #1 客户端 EXE 完整路径'
$Origin = Read-Host '输入已批准的 HTTPS 根地址'
$ClientData = Read-Host '输入该测试角色独立的新工作目录'
if (-not $Origin.StartsWith('https://') -or (Test-Path -LiteralPath $ClientData)) {
    throw '请核对 HTTPS 入口和新工作目录'
}
& $Client --server "$Origin" --data-dir "$ClientData"
```

管理员登录后，在「管理端 → 用户」选择「新建作者账号」。该版本默认给新建账号开通上传资格，必须在交付测试账号前选中该行，点击「收回上传资格」，确认等级为 5 且没有上传权限。单独私下交付临时凭据。

管理员再从「发布蓝图」选择上述风电样例，按样例勾选「非制造型蓝图」，将「使用积分」从默认值改为 **0**。使用清晰的测试标题，提交一份后核对详情显示免费，记录蓝图指纹。管理员退出后再向指定测试来源开放。

## 5. Windows 桌面端四项验收

使用普通测试账号在另一台获准 Windows 客户端实际操作。下表只记录指定实例的实测结果，未执行的格子留空。CI 的回环截图和 `deployment.json` 单独保存。

| 项目 | 通过条件 | 时间 | 结果 | 脱敏证据编号 |
| --- | --- | --- | --- | --- |
| 登录 | 可信入口可达，普通账号登录成功，无管理入口及上传资格 | | | |
| 浏览 | 蓝图广场可找到免费样例，详情标题、指纹前 16 位与预期一致 | | | |
| 订阅 | 订阅后能在「我的订阅」查到，积分不变。另存到新文件后核对蓝图内容，游戏目录不发生自动同步 | | | |
| 退出 | 主动退出后回到未登录状态，重新启动仍需登录，无法继续访问个人订阅 | | | |

记录网关证书与来源限制核验结论、四项验收结果及回退复测结果。截图裁掉地址、账号、路径及任务栏信息。公开材料仅保留版本、时间、通过项、脱敏错误类别和证据编号。不要附原日志、控制台全文、数据库、备份包或网络请求记录。

## 6. 停写、回退与撤场

1. 关闭本次测试入口，通知测试者退出，等在途请求结束。停止本次服务，前台运行时按 Ctrl+C。确认进程和监听均已退出，关闭该实例的自动重启。保留原目录不动。
2. 用有权限的备份人员账号，在同一固定版源码根目录运行以下命令。指定刚停写的测试库、新的私有 ZIP 文件和新的恢复目录，三者互不嵌套。便携备份包含账号密码哈希、订阅和原件，按敏感数据保护。它排除会话、审计日志及浏览历史，不能替代单独保存的网关配置和必要审计材料。

```powershell
$Library = Read-Host '输入刚停写的测试库完整路径'
$Snapshot = Read-Host '输入新的私有备份 ZIP 完整路径'
$Restored = Read-Host '输入尚不存在的恢复目录完整路径'
if ((Test-Path -LiteralPath $Snapshot) -or (Test-Path -LiteralPath $Restored)) { throw '请改用新路径' }
python -X utf8 -B -c "import sys; from dspm.backup import create_backup; print(create_backup(*sys.argv[1:]))" "$Library" "$Snapshot"
if ($LASTEXITCODE -ne 0) { throw '备份失败，保留停写现场' }
Get-FileHash -LiteralPath $Snapshot -Algorithm SHA256
python -X utf8 -B -c "import sys; from dspm.backup import restore_backup; print(restore_backup(*sys.argv[1:]))" "$Snapshot" "$Restored"
if ($LASTEXITCODE -ne 0) { throw '恢复失败，不得切换目录' }
```

3. 比对两次输出的蓝图数、文件数和字节数。按第 3 节为受限服务账号单独授予恢复目录及其子项的读写权限，保持程序目录只读，不开放备份目录。确认该账号可读写恢复库和 uploads 后，用它从恢复副本启动同版服务，先仅允许维护者复测。确认需要重新登录、原件一致、已订阅状态保留。回退至先前检查点时使用对应的已核验备份，事先确认会丢失检查点后的改动。保留失败现场，切勿覆盖原库。
4. 任一验收失败时先关闭测试入口。首次试部署没有可用旧版时直接撤场。有已批准的旧配置时，恢复这次变更涉及的专用配置和规则，核对原有业务未变。未经维护者确认不要重新对外开放。
5. 测试结束后停掉本次进程，撤销专用访问许可和临时凭据，确认外部入口已不可用。按维护者批准的保留期限处理隔离测试库、恢复副本、备份和客户端工作目录。此固定版不会自动销毁灰测账号。
