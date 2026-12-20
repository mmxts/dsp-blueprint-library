// DSPM Dyson Apply — 戴森球一键盘应用插件（BepInEx 5）
//
// 桌面程序点「在游戏里应用」时，会把蓝图码写进
//   <数据根>\DysonBluePrint\.dspm-apply-request.json
// 插件每 0.5 秒看一眼：有就调用游戏自己的
//   new DysonBlueprintData().FromBase64String(code, 类型, DysonSphere, 层)
// 应用到「戴森球面板选中的球」，没开面板就用玩家当前星系的球。
//
// 结果写到 .dspm-apply-status.json（ts / state / message）给桌面程序看。
// 单层壳（类型 1）要先在游戏里点选一个层级，插件会等选中层再应用。

using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using BepInEx;
using Microsoft.Win32;
using UnityEngine;

namespace DSPMDysonApply
{
    [BepInPlugin("dspm.dyson.apply", "DSPM Dyson Apply", "0.1.0")]
    public class DSPMDysonApplyPlugin : BaseUnityPlugin
    {
        [Serializable]
        public class ApplyRequest
        {
            public string code;
            public string ts;
            public string name;
        }

        [Serializable]
        public class ApplyStatus
        {
            public string ts;
            public string state;    // waiting / ok / error
            public string message;
            public string time;
        }

        private string requestPath;
        private string statusPath;
        private bool initialized;
        private string lastTs;        // 已经出结果的请求（不再重试）
        private string activeTs;      // 正在等条件的请求
        private bool active;
        private float deadline;
        private float nextPoll;
        private float nextRefresh;
        private string lastWaiting;

        private void Awake()
        {
            Logger.LogInfo("DSPM Dyson Apply loaded.");
            RefreshPaths();
        }

        // 找桌面程序的数据目录：优先看正在运行的 DSP蓝图库.exe（<exe所在>\data\dyson_apply），
        // 再看注册表（桌面程序可能写不进去）、已知路径、%LOCALAPPDATA% 兜底。
        // （不再放游戏数据目录：H:\DSP BP 下写文件会 Permission denied）
        private static readonly string[] KnownApplyDirs = new string[]
        {
            @"G:\desktop\DSH全局工作区\项目\戴森球计划蓝图管理平台\dist\DSP蓝图库\data\dyson_apply",
            @"G:\desktop\DSH全局工作区\项目\戴森球计划蓝图管理平台\data\dyson_apply",
        };

        private static string FindProtocolDirFromAppProcess()
        {
            try
            {
                Process[] procs = Process.GetProcessesByName("DSP蓝图库");
                for (int i = 0; i < procs.Length; i++)
                {
                    Process p = procs[i];
                    try
                    {
                        string fn = p.MainModule.FileName;
                        if (!string.IsNullOrEmpty(fn))
                        {
                            string cand = Path.Combine(Path.GetDirectoryName(fn), "data", "dyson_apply");
                            if (Directory.Exists(cand)) return cand;
                        }
                    }
                    catch (Exception)
                    {
                    }
                    finally
                    {
                        p.Dispose();
                    }
                }
            }
            catch (Exception)
            {
            }
            return null;
        }

        private static string ResolveProtocolDir()
        {
            string fromProc = FindProtocolDirFromAppProcess();
            if (!string.IsNullOrEmpty(fromProc)) return fromProc;
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(@"Software\DSPM"))
                {
                    if (key != null)
                    {
                        string v = key.GetValue("DysonApplyDir") as string;
                        if (!string.IsNullOrEmpty(v) && Directory.Exists(v)) return v;
                    }
                }
            }
            catch (Exception)
            {
            }
            for (int i = 0; i < KnownApplyDirs.Length; i++)
            {
                if (Directory.Exists(KnownApplyDirs[i])) return KnownApplyDirs[i];
            }
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrEmpty(local)) return Path.Combine(local, "DSPM", "dyson-apply");
            return null;
        }

        private void RefreshPaths()
        {
            try
            {
                string dir = ResolveProtocolDir();
                if (string.IsNullOrEmpty(dir)) return;
                string rp = Path.Combine(dir, "request.json");
                string sp = Path.Combine(dir, "status.json");
                if (rp != requestPath)
                {
                    requestPath = rp;
                    statusPath = sp;
                    try
                    {
                        Directory.CreateDirectory(dir);
                    }
                    catch (Exception)
                    {
                    }
                    Logger.LogInfo("DSPM protocol dir: " + dir);
                }
                initialized = true;
            }
            catch (Exception ex)
            {
                Logger.LogWarning("DSPM init failed: " + ex.Message);
            }
        }

        private void Update()
        {
            // 注意：不要每帧找进程！Process.GetProcessesByName + MainModule 很贵，
            // 每帧调一次会把游戏干到十几帧（2026-12-19 实测）。只在没找到目录或每隔一阵再看。
            float now = Time.realtimeSinceStartup;
            if (now >= nextRefresh)
            {
                nextRefresh = now + 30f;
                bool dirMissing = string.IsNullOrEmpty(requestPath) ||
                                  !Directory.Exists(Path.GetDirectoryName(requestPath));
                if (!initialized || dirMissing) RefreshPaths();
            }
            if (!initialized) return;
            if (now < nextPoll) return;
            nextPoll = now + 0.5f;
            if (!File.Exists(requestPath)) return;

            ApplyRequest req = null;
            try
            {
                string raw = File.ReadAllText(requestPath, Encoding.UTF8);
                req = JsonUtility.FromJson<ApplyRequest>(raw);
            }
            catch (Exception)
            {
                return; // 可能正好在写，下一轮再看
            }
            if (req == null || string.IsNullOrEmpty(req.code) || string.IsNullOrEmpty(req.ts)) return;
            if (req.ts == lastTs) return;

            if (!active || req.ts != activeTs)
            {
                active = true;
                activeTs = req.ts;
                deadline = now + 180f;
                lastWaiting = "";
                Logger.LogInfo("DSPM request " + req.ts + " received.");
            }
            if (now > deadline)
            {
                Finish(req.ts, "error", "等了 3 分钟没应用上：可能没进存档，或者没找到戴森球。回软件重新点一次。");
                return;
            }

            try
            {
                TryApply(req, now);
            }
            catch (Exception ex)
            {
                Finish(req.ts, "error", "出错：" + ex.Message);
            }
        }

        private void WriteStatus(string ts, string state, string message)
        {
            try
            {
                ApplyStatus s = new ApplyStatus();
                s.ts = ts;
                s.state = state;
                s.message = message;
                s.time = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
                string tmp = statusPath + ".tmp";
                File.WriteAllText(tmp, JsonUtility.ToJson(s), new UTF8Encoding(false));
                if (File.Exists(statusPath)) File.Delete(statusPath);
                File.Move(tmp, statusPath);
            }
            catch (Exception ex)
            {
                Logger.LogWarning("DSPM status write failed: " + ex.Message);
            }
        }

        private void Waiting(string ts, string message)
        {
            if (message == lastWaiting) return;
            lastWaiting = message;
            WriteStatus(ts, "waiting", message);
        }

        private void Finish(string ts, string state, string message)
        {
            lastTs = ts;
            active = false;
            WriteStatus(ts, state, message);
            Logger.LogInfo("DSPM apply " + state + ": " + message);
            try
            {
                if (File.Exists(requestPath)) File.Delete(requestPath);
            }
            catch (Exception)
            {
            }
        }

        private void TryApply(ApplyRequest req, float now)
        {
            if (GameMain.data == null)
            {
                Waiting(req.ts, "游戏还在载入…");
                return;
            }

            DysonSphere sphere = null;
            DESelection selection = null;
            try
            {
                if (UIRoot.instance != null && UIRoot.instance.uiGame != null
                    && UIRoot.instance.uiGame.dysonEditor != null)
                {
                    selection = UIRoot.instance.uiGame.dysonEditor.selection;
                    if (selection != null) sphere = selection.viewDysonSphere;
                }
            }
            catch (Exception)
            {
                selection = null;
            }

            if (sphere == null)
            {
                try
                {
                    if (GameMain.data.localStar != null && GameMain.data.dysonSpheres != null)
                    {
                        int idx = GameMain.data.localStar.index;
                        if (idx >= 0 && idx < GameMain.data.dysonSpheres.Length)
                            sphere = GameMain.data.dysonSpheres[idx];
                    }
                }
                catch (Exception)
                {
                    sphere = null;
                }
            }
            if (sphere == null)
            {
                Waiting(req.ts, "还没找到戴森球：按 Y 打开戴森球面板，点选一个有戴森球的星系（或者回到有戴森球的当前星系）。");
                return;
            }

            string code = req.code.Trim();
            int q = code.IndexOf('"');
            if (q < 6)
            {
                Finish(req.ts, "error", "蓝图码格式不对（没有引号）。");
                return;
            }
            string[] parts = code.Substring(5, q - 5).Split(',');
            if (parts.Length < 4)
            {
                Finish(req.ts, "error", "蓝图码头部不全。");
                return;
            }
            int typeInt;
            if (!int.TryParse(parts[3].Trim(), out typeInt))
            {
                Finish(req.ts, "error", "读不出戴森球蓝图类型。");
                return;
            }
            if (typeInt < 1 || typeInt > 4)
            {
                Finish(req.ts, "error", "未知戴森蓝图类型：" + typeInt);
                return;
            }

            DysonSphereLayer layer = null;
            if (typeInt == 1)
            {
                try
                {
                    if (selection != null && selection.viewDysonSphere == sphere)
                        layer = selection.singleSelectedLayer;
                }
                catch (Exception)
                {
                    layer = null;
                }
                if (layer == null)
                {
                    Waiting(req.ts, "单层壳蓝图：按 Y 打开戴森球面板，点选目标层级（或先新建一层），就会自动应用。");
                    return;
                }
            }

            DysonBlueprintDataIOError err = new DysonBlueprintData().FromBase64String(
                code, (EDysonBlueprintType)typeInt, sphere, layer);
            if ((int)err == 0)
            {
                string star = "";
                try
                {
                    if (sphere.starData != null) star = sphere.starData.name;
                }
                catch (Exception)
                {
                }
                Finish(req.ts, "ok", "已应用到戴森球" + (star != "" ? "（" + star + "）" : "") + "。");
            }
            else
            {
                Finish(req.ts, "error", "游戏拒绝了这张蓝图：错误码 " + ((int)err) + "（" + err + "）。");
            }
        }
    }
}
