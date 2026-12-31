"""固定版远程服务的停写备份、独立恢复和回退演练。调用方提供全新的临时目录。"""

from contextlib import contextmanager
from pathlib import Path
import secrets
import threading

from dspm import auth, server
from dspm.backup import BackupError, create_backup, restore_backup
from dspm.desktop.api import ApiClient
from dspm.store import Store


def _check(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def _running(data):
    srv = server.create_server(data, host="127.0.0.1", port=0, remote=True, local_enabled=False, auto_sync=False)
    # 等处理请求的线程也结束，确保没有仍在提交的事务或未关闭的文件句柄。
    srv.daemon_threads = False
    worker = threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True)
    worker.start()
    api = ApiClient(f"http://127.0.0.1:{srv.server_port}", remote=True)
    try:
        yield api
    finally:
        api.close()
        srv.shutdown()
        worker.join()
        srv.server_close()
        srv.app.stop()


def exercise(service: Path, fixture: Path) -> list[str]:
    service.mkdir(mode=0o700)
    live = service / "live"
    archive = service / "snapshot.zip"
    restored = service / "restored"
    original = Store(live / "dspm.db")
    password = secrets.token_urlsafe(24)
    uid = original.create_user("trial", auth.hash_password(password), "演练", role="admin")
    payload = fixture.read_text(encoding="utf-8-sig").strip()
    with _running(live) as api:
        api.login("trial", password)
        bp = api.post("/api/blueprints", {"title": "备份前", "category": "样例", "text": payload})["blueprint"]
        bid = bp["id"]
        download = f"/api/blueprints/{bid}/download"
        expected = api.get_raw(download)
        _check(expected == payload.encode("utf-8"), "备份前原件与样例不一致")
        # 另建未退出的远程会话，确认备份和恢复不会把它带入新服务。
        original.create_session(uid, auth.remote_session_key(auth.new_session_token()), activate=False)

    with original.conn() as db:
        session, = db.execute("SELECT token FROM sessions WHERE user_id=?", (uid,)).fetchall()
    _check(original.get_user_by_session(session[0]) is not None, "停写前的会话未生效")
    summary = create_backup(live, archive)
    _check(summary["blueprints"] == 1 and summary["files"] == 2, "备份清单异常")

    original.update_blueprint(bid, title="备份后")
    _check(original.get_blueprint(bid)["title"] == "备份后", "未能模拟变更")
    try:
        restore_backup(archive, live)
    except BackupError:
        pass
    else:
        raise RuntimeError("恢复未拒绝非空目录")

    _check(restore_backup(archive, restored) == summary, "恢复清单与备份不一致")
    recovered = Store(restored / "dspm.db")
    with recovered.conn() as db:
        _check(not db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone(), "恢复库残留旧会话")
        _check(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "恢复库完整性异常")
    with _running(restored) as api:
        _check(api.me()["user"] is None, "恢复后意外自动登录")
        _check(api.login("trial", password)["user"]["id"] == uid, "恢复后无法重新登录")
        _check(api.blueprint(bid)["title"] == "备份前", "未恢复至备份时的版本")
        _check(api.get_raw(download) == expected, "恢复后原件字节发生变化")
        api.logout()
        _check(api.me()["user"] is None, "恢复后无法退出")
    _check(original.get_blueprint(bid)["title"] == "备份后"
           and original.get_user_by_session(session[0]) is not None, "回退过程改写了原目录")
    return ["停写后备份样例库", "拒绝覆盖原目录", "独立恢复并核验数据库完整性",
            "恢复后清除旧会话并重新登录", "回退至原版本并逐字节核对蓝图"]
