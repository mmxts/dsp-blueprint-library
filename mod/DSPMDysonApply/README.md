# DSPMDysonApply — 戴森球一键应用 BepInEx 插件

这个插件让桌面程序里点「在游戏里应用」就能把一条 `DYBP:` 蓝图码应用到当前的戴森球上。

## 怎么用

1. 桌面程序里打开一张**戴森球**蓝图详情 → 点「在游戏里应用」。
2. 没装插件的话，程序会问要不要装；点「是」→ 装进游戏的 `BepInEx\plugins\DSPMDysonApply\DSPMDysonApply.dll`。
3. **重启游戏**让插件加载。再回到详情页点「在游戏里应用」。
4. 游戏里按 `Y` 打开戴森球面板（或在存档里）：
   - 类型 4（戴森球）/ 2（多层壳）/ 3（戴森云）：直接套用到当前选中的球（没开面板就是玩家所在星系的球）。
   - 类型 1（单层壳）：先在戴森球面板里**点选要用的层级**（或先新建一层），插件等你选了层再应用。

结果会在程序弹出的对话框里显示。插件最多等 3 分钟。

## 原理

调用游戏自己的导入函数（与游戏里「粘贴蓝图码」是同一套）：

```csharp
DysonBlueprintDataIOError err = new DysonBlueprintData().FromBase64String(
    code, (EDysonBlueprintType)typeInt, dysonSphere, layer);
```

`typeInt` 来自 `DYBP:` 头部第 4 个字段（逗号分隔，从 0 数第 3 个）：

| 值 | 枚举 | 意思 |
| --- | --- | --- |
| 1 | `SingleLayer` | 单层壳（要 `DysonSphereLayer`） |
| 2 | `Layers` | 多层壳 |
| 3 | `SwarmOrbits` | 戴森云 / 太阳帆轨道 |
| 4 | `DysonSphere` | 戴森球（壳 + 云） |

拿球的途径：

- 开着戴森球面板：`UIRoot.instance.uiGame.dysonEditor.selection.viewDysonSphere`
- 没开面板：`GameMain.data.dysonSpheres[GameMain.data.localStar.index]`（玩家所在星系的球）

单层壳的层：`UIRoot.instance.uiGame.dysonEditor.selection.singleSelectedLayer`。

## 文件协议（跟桌面程序的 `dspm/dysonmod.py` 对应）

放在 `<数据根>\DysonBluePrint\` 下（游戏里那个 `DysonBluePrint` 文件夹）：

- `.dspm-apply-request.json` — 桌面程序写：`{"code": "DYBP:...", "ts": "…", "name": "…"}`
- `.dspm-apply-status.json` — 插件写：`{"ts": "…", "state": "waiting|ok|error", "message": "…", "time": "…"}`

插件每 0.5 秒看一眼 request；`ts` 变了才开始处理。成功 / 失败后删掉 request 并写 status。
`waiting` 的几种情况：游戏没进存档、没有戴森球、单层壳还没选层。

这两个文件不是 `.txt`，不会被 Auxilaryfunction 的戴森球蓝图列表扫到。

## 编译

需要 .NET Framework 的 csc（Windows 自带）+ 游戏这几个 DLL：

- `BepInEx\core\BepInEx.dll`
- `DSPGAME_Data\Managed\Assembly-CSharp.dll`
- `DSPGAME_Data\Managed\UnityEngine.CoreModule.dll`
- `DSPGAME_Data\Managed\UnityEngine.JSONSerializeModule.dll`
- `DSPGAME_Data\Managed\UnityEngine.dll`
- `DSPGAME_Data\Managed\netstandard.dll`

源码就一个 `DSPMDysonApply.cs`，用 `tools\build_mod.ps1` 编译（会把 DLL 复制进 `dspm\mod\` 供桌面程序打包）。

## 说明

- 依赖 BepInEx 5（这台是 5.4.21，Unity 2022.3）。
- 只轮询、不 Harmony patch 任何东西；没有请求时什么也不做。
- 游戏版本更新如果改了 `DysonBlueprintData.FromBase64String` 的签名，会编译失败 / 运行报错，到时按新的 Assembly-CSharp 重新对一下。
