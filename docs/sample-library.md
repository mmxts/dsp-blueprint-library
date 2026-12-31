# Windows 测试专用蓝图库

在独立 Windows 测试账号下，从源码根目录打开 PowerShell。下面的命令为[测试蓝图 #29](https://github.com/mmxts/dsp-blueprint-library/issues/29)创建一个临时库，成功后才会启动桌面端。首次启动按提示创建专用测试管理员。

```powershell
$sample = python -m dspm.sample_library
if ($LASTEXITCODE -eq 0 -and $sample) {
    Write-Output $sample
    python -m dspm.cli desktop --data-dir "$sample"
}
```

测试打包版时，在成功生成后使用 `& ".\DSP蓝图库.exe" --data-dir "$sample"` 代替上面的桌面启动命令，按实际位置调整 EXE 路径。不要省略目录参数。桌面端启动时会登记当前 Windows 用户的游戏插件通信目录，测试时不要启动游戏或同时运行正式客户端。

## 验收清单

每条蓝图的详情都标有测试目的，分类为“功能测试”，价格为零。只使用源码中 `tests/fixtures` 的以下文件。

| 原件 | 测试标题 | 预期行为 |
| --- | --- | --- |
| blueprint1.txt | 【测试】工厂检索 | 搜索“工厂检索”，进入详情再返回，搜索条件保留。 |
| blueprint2.txt | 【测试】工厂收藏 | 加入收藏后能从收藏页打开，取消后从收藏页消失。 |
| blueprint3.txt | 【测试】工厂订阅 | 订阅并多次同步只生成一份文件，退订移除未被编辑的同步副本。 |
| blueprint_dyson.txt | 【测试】戴森球筛选--42 | 切换到戴森球，按当量 42 筛选命中。42 仅是标题解析样例。 |
| blueprint_mecha.mecha | 【测试】机甲导出 | 另存为 .mecha 后，用 PowerShell 的 `Get-FileHash` 比对导出件和原件，两者一致。 |

## 隔离和重测

生成器每次在系统临时目录新建一个 `DSPM-test-*` 文件夹，输出其中的 `library` 完整路径。测试库不含预设账号，游戏目录和同步目录分别指向同一测试文件夹中的 `game` 和 `game\Blueprint`。请保持这两项设置不变。勿将测试库导入正式库，勿向测试库添加真实用户资料。

如需重置，关闭测试客户端后重新生成即可。原有目录不会被清空或覆盖。临时文件可能由系统清理，不能用于存放正式资料。

Windows 自动验证命令为 `python -m unittest discover -s tests -p "test_sample_library.py" -v`，覆盖五份原件、逐条说明、当量筛选、多次生成的目录隔离，以及损坏样例导致生成失败的情况。
