"""Windows 跨版本往返检查。只在临时目录创建样例库，输出不含目录和账号信息。"""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

BASELINE = "0fa897d8d32f3e473a15381ae39c6a69eff871b7"
SCRIPT = Path(__file__).resolve()
SOURCE = SCRIPT.parents[1]


def originals(folder):
    return {p.name: p.read_bytes() for p in (folder / "uploads").iterdir()}


def verify(folder, *, restored=False):
    from dspm import personal
    from dspm.store import Store

    db = Store(folder / "dspm.db")
    assert db.count_users() == 3 and db.get_user(1)["bio"] == "保留这条签名"
    assert [u["id"] for u in db.list_following(1)] == [2]
    assert [u["id"] for u in db.list_followers(1)] == [3]
    sphere, = db.list_blueprints(kind="dyson_sphere")["items"]
    bid = sphere["id"]
    assert db.is_subscribed(1, bid)
    state = personal.detail_state(db, 1, bid)
    assert state["favorited"] and state["history_enabled"] == (not restored)
    assert db.active_sync_user_id() == (None if restored else 1)
    with db.conn() as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert c.execute("SELECT COUNT(*) FROM blueprints").fetchone()[0] == 5
        assert c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == int(not restored)
        visits = c.execute("SELECT user_id,blueprint_id FROM blueprint_history").fetchall()
        assert [tuple(row) for row in visits] == ([] if restored else [(1, bid)])
    if restored:
        assert db.get_setting("active_user_id") is None
        assert not (folder / "local.json").exists()
    else:
        assert (folder / "local.json").read_bytes() == (folder.parent / "expected.json").read_bytes()
    expected = originals(folder.parent / "original")
    assert len(expected) == 5 and originals(folder) == expected
    return db, sphere


def backup(folder, archive):
    from dspm.backup import create_backup

    report = create_backup(folder, archive)
    assert report["blueprints"] == 5
    with zipfile.ZipFile(archive) as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {"manifest.json", "dspm.db", *("uploads/" + n for n in originals(folder))}


def setup(root):
    from dspm import auth, importer, personal
    from dspm.config import save_local_config
    from dspm.store import Store

    folder = root / "original"
    db = Store(folder / "dspm.db")
    for i in (1, 2, 3):
        db.create_user(f"sample{i}", auth.hash_password(secrets.token_hex()), f"样例{i}",
                       role="admin" if i == 1 else "member")
    db.update_user(1, bio="保留这条签名")
    db.create_session(1, secrets.token_hex(), login=True)
    db.follow(1, 2, True)
    db.follow(3, 1, True)
    imported = importer.import_directory(db, folder / "uploads", Path("tests/fixtures"),
                                         author_id=1, author_name="样例1")
    assert imported["imported"] == 5
    sphere, = db.list_blueprints(kind="dyson_sphere")["items"]
    assert "dyson_equivalent" not in sphere
    bid = sphere["id"]
    db.update_blueprint(bid, title="单层--42")
    db.set_subscription(1, bid, True)
    personal.favorite(db, 1, bid, True)
    personal.set_recording(db, 1, True)
    personal.record_visit(db, 1, bid)
    save_local_config(folder, {"unit_pref": "sec", "manual_blueprint_dir": str(root / "sample")})
    shutil.copyfile(folder / "local.json", root / "expected.json")
    backup(folder, root / "old.zip")
    verify(folder)


def upgrade(root):
    from dspm.backup import restore_backup

    restore_backup(root / "old.zip", root / "restored-new")
    live = shutil.copytree(root / "original", root / "upgraded")
    for folder in (root / "restored-new", live):
        db, sphere = verify(folder, restored=folder != live)
        assert sphere["title"] == "单层--42"
        assert (sphere["dyson_equivalent"], sphere["dyson_equivalent_source"]) == (42, "title")
    db.update_blueprint(sphere["id"], dyson_equivalent=77)
    report = db.create_report(db.get_user(2), sphere["id"], "样例反馈")
    case = db.create_arbitration(report["id"], db.get_user(1), "样例申诉")
    db.comment_arbitration(case["id"], 3, "样例讨论")
    db.ensure_shop_items()
    price = next(it["price"] for it in db.list_shop_items() if it["code"] == "border_gold")
    db.add_points(1, price + 17)
    from types import SimpleNamespace
    from dspm import cloud

    service = SimpleNamespace(store=db, remote=True, upload_dir=live / "uploads")
    assert cloud.library(service, 1)["count"] == 5
    assert cloud.put(service, 2, _private_item())["status"] == "saved"
    db.buy_shop_item(1, "border_gold")
    db.equip_item(1, "border_gold")
    backup(live, root / "new.zip")


def rollback(root):
    from dspm.backup import restore_backup

    restore_backup(root / "new.zip", root / "restored-old")
    verify(root / "restored-old", restored=True)
    db, sphere = verify(root / "upgraded")
    # 旧版不会写当量字段，验证改名后新版仍然保留手填值。
    db.update_blueprint(sphere["id"], title="旧版改名--99")


def _private_item():
    import base64
    from dspm.cloud_format import identify

    raw = b"DSPMechaAppearance-roundtrip"
    kind, fp = identify(raw)
    return dict(kind=kind, fingerprint=fp, name="私有机甲", reference_only=False,
                data=base64.b64encode(raw).decode("ascii"))


def final_check(root):
    from dspm.economy import equipped_of

    for restored in (False, True):
        db, sphere = verify(root / ("restored-old" if restored else "upgraded"), restored=restored)
        assert sphere["title"] == ("单层--42" if restored else "旧版改名--99")
        assert (sphere["dyson_equivalent"], sphere["dyson_equivalent_source"]) == (77, "manual")
        case, = db.list_arbitration_cases()
        comment, = db.list_arbitration_comments(case["id"])["items"]
        assert (comment["user_id"], comment["text"], case["juror_count"]) == (3, "样例讨论", 0)
        user = db.get_user(1)
        assert user["points"] == 17 and equipped_of(user)["blueprint_border"] == "border_gold"
        assert [item["code"] for item in db.list_shop_items(1) if item["owned"]] == ["border_gold"]
        assert sphere["author_blueprint_border"] == "border_gold"
        from types import SimpleNamespace
        from dspm import cloud

        service = SimpleNamespace(store=db, remote=True)
        refs = cloud.entries(service, 1)["items"]
        assert len(refs) == 5 and all(item["reference"] for item in refs)
        private, = cloud.entries(service, 2)["items"]
        assert cloud.restore(service, 2, private["id"])["data"] == _private_item()["data"]
        assert not cloud.entries(service, 3)["items"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("此检查仅在 Windows 运行。")
    with tempfile.TemporaryDirectory(prefix="dsp-roundtrip-") as tmp:
        root = Path(tmp).resolve()
        old = root / "baseline"
        archive = root / "baseline.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), BASELINE,
                        "dspm", "dspbp", "tests/fixtures"], cwd=SOURCE, check=True, timeout=60)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(old)
        env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, TEMP=tmp, TMP=tmp, APPDATA=tmp,
                   LOCALAPPDATA=tmp, DSPM_DATA=tmp, DSP_GAME_DIR="", DSPM_UPDATE_URL="")
        # 每步启动独立解释器，避免复用上一版本的模块和 SQLite 连接。
        runner = ("import runpy,sys; from pathlib import Path; sys.path.insert(0,str(Path.cwd())); "
                  "runpy.run_path(sys.argv[1])[sys.argv[2]](Path(sys.argv[3]))")
        for src, step in ((old, "setup"), (SOURCE, "upgrade"), (old, "rollback"), (SOURCE, "final_check")):
            subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", runner, str(SCRIPT), step, str(root)],
                           cwd=src, env=env, check=True, timeout=90)
    result = {"complete": True, "baseline": BASELINE, "passed": [
        "旧库副本升级和标题当量回填", "新版恢复旧备份，旧版打开新版库并恢复新备份",
        "云备份引用和私有原件随整库快照保留，分账号隔离",
        "旧版改名保留手填当量", "订阅、关注、收藏、讨论、积分与装扮保留",
        "恢复后无会话、历史或本机配置", "五份原件逐字节一致，SQLite 完整性检查通过",
    ]}
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "roundtrip.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
