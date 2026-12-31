"""仅在 Windows 运行 PR #1 回环验收和回退演练。没有远程目标参数。"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import pr1_bundle


def exercise(root, archive, output):
    source = root / "pr1"
    digest = pr1_bundle.build(archive)
    if pr1_bundle.extract(archive, source) != digest:
        raise RuntimeError("服务包核验失败。")

    # 桌面资源和样例仅供演练，不能写入服务包。
    assets = root / "resources.zip"
    subprocess.run(["git", "--no-replace-objects", "archive", "--format=zip", "-o", str(assets),
                    pr1_bundle.REVISION, "assets", "tests/fixtures/blueprint1.txt"],
                   cwd=pr1_bundle.ROOT, timeout=60, check=True)
    with zipfile.ZipFile(assets) as fixture:
        sample = fixture.extract("tests/fixtures/blueprint1.txt", root)
    env = dict(os.environ, NO_PROXY="127.0.0.1,localhost", HOME=str(root), APPDATA=str(root), LOCALAPPDATA=str(root),
               USERPROFILE=str(root), TEMP=str(root), TMP=str(root), DSPM_DATA=str(root / "unused"),
               DSP_GAME_DIR="", DSPM_UPDATE_URL="", QT_QPA_PLATFORM="windows", QT_SCALE_FACTOR="1")
    runner = """
import json, runpy, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
import dspm, dspbp
for mod in (dspm, dspbp):
    if not Path(mod.__file__).resolve().is_relative_to(Path.cwd()):
        raise RuntimeError("导入的代码不属于固定测试版。")
script, name, output, sample = sys.argv[1:]
operation = runpy.run_path(script)["exercise"]
service = Path.cwd().parent / name
fixture = Path(sample)
results = operation(service, fixture, Path(output)) if name == "handshake" else operation(service, fixture)
if not results:
    raise RuntimeError("没有演练结果。")
(service.parent / (name + ".json")).write_text(json.dumps(results), encoding="utf-8")
"""
    report = {"revision": pr1_bundle.REVISION, "sha256": digest, "target": "Windows x64 loopback",
              "online_verified": False}
    for name in ("recovery", "handshake"):
        if name == "handshake":
            # 先完成不带任何桌面资源的服务包回退测试。
            with zipfile.ZipFile(assets) as fixture:
                fixture.extractall(source, members=[p for p in fixture.namelist() if p.startswith("assets/")])
        script = Path(__file__).with_name("windows_" + name + ".py").resolve()
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", runner, str(script), name, str(output), sample],
                       cwd=source, env=env, check=True, timeout=120)
        report[name] = json.loads((root / (name + ".json")).read_text(encoding="utf-8"))
    if (root / "unused").exists():
        raise RuntimeError("演练使用了非指定数据目录。")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("仅支持 Windows。")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dspm-pr1-") as tmp:
        report = exercise(Path(tmp).resolve(), output / "pr1-server.zip", output)
    with (output / "deployment.json").open("x", encoding="utf-8") as out:
        json.dump(dict(report, complete=True), out, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
