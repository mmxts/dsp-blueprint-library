"""从项目自带的五份样例创建独立测试蓝图库，每次使用新的临时目录。"""

import argparse
import sqlite3
import tempfile
from pathlib import Path

from dspbp.codec import BlueprintError, read_blueprint_bytes

from .config import save_local_config
from .importer import import_directory
from .paths import is_link_or_junction
from .store import Store

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
SAMPLES = {
    "blueprint1.txt": ("工厂检索", "搜索“工厂检索”，进入详情并返回，核对搜索条件。"),
    "blueprint2.txt": ("工厂收藏", "加入收藏，从收藏打开详情，再取消收藏。"),
    "blueprint3.txt": ("工厂订阅", "订阅、重复同步再退订，检查测试目录里没有重复副本。"),
    "blueprint_dyson.txt": ("戴森球筛选--42", "按当量 42 筛选。数值来自测试标题，不代表游戏测算。"),
    "blueprint_mecha.mecha": ("机甲导出", "另存为 .mecha 文件，与项目中的机甲样例逐字节比对。"),
}


def create_sample_library() -> Path:
    """只返回完整的测试库，不接受现有库、源数据目录或账号参数。"""
    with tempfile.TemporaryDirectory(prefix="dspm-prepare-") as tmp:
        stage = Path(tmp)
        source = stage / "samples"
        source.mkdir()
        # 不扫描整个 fixtures，防止将本地新增的文件一起装入测试库。
        for name in SAMPLES:
            path = FIXTURES / name
            if path.resolve(strict=True) != path or is_link_or_junction(path) or not path.is_file():
                raise ValueError(f"需要项目自带的普通样例文件：{name}")
            (source / name).write_bytes(read_blueprint_bytes(path))

        data = stage / "library"
        db = Store(data / "dspm.db")
        report = import_directory(db, data / "uploads", source, author_name="功能测试")
        if report["by_kind"] != {"factory": 3, "dyson_sphere": 1, "mecha": 1}:
            raise ValueError("测试蓝图不完整或类型错误，请恢复项目自带的五份样例。")
        for item in db.list_blueprints()["items"]:
            title, purpose = SAMPLES[item["file_name"]]
            db.update_blueprint(item["id"], title="【测试】" + title, description="测试目的：" + purpose,
                                category="功能测试", category_path="功能测试", price=0)

        # 让本机同步和文件选择都落在本次新建的测试目录中。
        root = Path(tempfile.mkdtemp(prefix="DSPM-test-")).resolve()
        game = root / "game"
        folder = game / "Blueprint"
        folder.mkdir(parents=True)
        save_local_config(data, {"game_dir": str(game), "manual_blueprint_dir": str(folder)})
        return data.rename(root / "library")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        data = create_sample_library()
    except (BlueprintError, OSError, ValueError, sqlite3.Error) as exc:
        parser.error(f"未生成测试库：{exc}")
    print(data)


if __name__ == "__main__":
    main()
