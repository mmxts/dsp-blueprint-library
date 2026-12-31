"""用临时样例库点击真实 Qt 页面并保存证据。仅显式指定 --shell-links 时打开系统应用。"""

from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QSignalBlocker, QThreadPool, Qt, QTimer, qVersion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dspm.auth import hash_password
from dspm.config import save_local_config
from dspm.desktop.api import ApiClient
from dspm.desktop.app import LoginDialog, MainWindow
from dspm.desktop.main import remote_data_dir
from dspm.desktop.library import LibraryPanel
from dspm.desktop.theme import apply_theme, asset_path
from dspm.desktop.widgets import BlueprintCard
from dspm.server import create_server

SAMPLE_NAME = "星海蓝图设计工坊"
BILI_UID = "999999999999999"
URL = "https://space.bilibili.com/" + BILI_UID


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def powershell(script, **variables):
    """只在 Windows 上探测本次测试指定的目标，不采集系统窗口内容。"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                    "$ErrorActionPreference = 'Stop'\n" + script],
                   env={**os.environ, **variables}, check=True, timeout=55)


def check_exe(exe, data_dir):
    # 使用独立目录。只关闭此次启动的进程，绝不按名称终止其他实例。
    powershell(r"""
        $p = Start-Process -FilePath $env:DSPM_SMOKE_EXE -PassThru -ArgumentList @(
            '--data-dir', ('"' + $env:DSPM_SMOKE_DATA + '"'))
        try {
            $null = $p.Handle  # 保存进程句柄，退出后仍可读取 ExitCode。
            for ($i = 0; $i -lt 120; $i++) {
                $p.Refresh()
                if ($p.HasExited) { throw 'App closed before the main window appeared' }
                if ($p.MainWindowHandle -ne 0 -and $p.MainWindowTitle.StartsWith('DSP ') -and
                    (Test-Path "$env:DSPM_SMOKE_DATA\dspm.db") -and $p.Responding) {
                    if (-not $p.CloseMainWindow() -or -not $p.WaitForExit(10000) -or $p.ExitCode -ne 0) {
                        throw 'App did not close normally'
                    }
                    exit 0
                }
                Start-Sleep -Milliseconds 250
            }
            throw 'No responsive main window'
        } finally {
            if (-not $p.HasExited) { $p.Kill() }
        }
    """, DSPM_SMOKE_EXE=str(exe.resolve(strict=True)), DSPM_SMOKE_DATA=str(data_dir))


def check_browser():
    # 在一次性的 Windows 运行器上，检查传到系统浏览器的实际 URL，不要求外站可联网。
    powershell(r"""
        for ($i = 0; $i -lt 25; $i++) {
            $browsers = Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe' OR Name='firefox.exe'"
            if ($browsers | Where-Object { $_.CommandLine -like "*$env:DSPM_SMOKE_URL*" }) {
                exit 0
            }
            Start-Sleep -Milliseconds 400
        }
        throw 'The browser launch URL could not be verified'
    """, DSPM_SMOKE_URL=URL)


def check_directory(folder):
    powershell(r"""
        $shell = New-Object -ComObject Shell.Application
        for ($i = 0; $i -lt 25; $i++) {
            foreach ($window in $shell.Windows()) {
                try { $url = $window.LocationURL } catch { continue }
                if ($url -and ([uri]$url).LocalPath.TrimEnd('\') -eq $env:DSPM_SMOKE_DIR) {
                    $window.Quit()
                    exit 0
                }
            }
            Start-Sleep -Milliseconds 400
        }
        throw 'Explorer did not reach the test folder'
    """, DSPM_SMOKE_DIR=str(folder.resolve()))


def sample_connections(store, uid):
    """两个关注对象、一个粉丝，交换人数或名单都会让验证失败。"""
    people = {"following": {}, "followers": {}}
    for kind, account, name, icon, bio in (
        ("following", "orbit", "星环制造局", "planetary-icon-80", "专注小型产线和紧凑布局。"),
        ("following", "harbor", "流星港", "tower-icon-2-80px", "分享跨星系物流方案。"),
        ("followers", "sail", "光帆旅行者", "rocket", "正在搭建第一座戴森球。"),
    ):
        peer = store.create_user(account, hash_password(secrets.token_urlsafe()), name)
        png = asset_path(f"icons/{icon}.png").read_bytes()
        store.update_user(peer, bio=bio, avatar="data:image/png;base64," + base64.b64encode(png).decode("ascii"))
        if kind == "following":
            store.follow(uid, peer, True)
        else:
            store.follow(peer, uid, True)
        people[kind][name] = peer
    return people


def exercise(window, uid, people, output, shell_links, checks):
    dialogs = []
    expected_dialog = None
    screenshot = None
    observed = []

    def inspect_dialog():
        for widget in QApplication.topLevelWidgets():
            if not isinstance(widget, (QMessageBox, QFileDialog)) or not widget.isVisible():
                continue
            try:
                if widget.windowTitle() != expected_dialog:
                    dialogs.append(widget.windowTitle())
                elif isinstance(widget, QFileDialog):
                    # 只核对实际打开的目录，文件选择器含系统路径，不保存其截图。
                    observed.append(Path(widget.directory().absolutePath()))
                elif screenshot and widget.grab().save(str(output / screenshot)):
                    observed.append(widget.text())
                else:
                    dialogs.append("Rules screenshot failed")
            finally:
                widget.reject()

    guard = QTimer(window)
    guard.timeout.connect(inspect_dialog)
    guard.start(100)

    def ready(page):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            # 等待回环 HTTP 时让出执行权，避免 Qt 等待函数占住后台 Python 线程。
            QApplication.processEvents()
            time.sleep(0.005)
            require(not dialogs, f"Unexpected dialog: {dialogs}")
            if (window.stack.currentWidget() is page
                    and not getattr(getattr(page, "request", None), "loading", False)):
                return
        raise RuntimeError(f"Page not ready: {type(page).__name__}")

    def reach(widget):
        parent = widget.parentWidget()
        while parent:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(widget)
            parent = parent.parentWidget()
        QTest.qWait(40)
        center = widget.rect().center()
        hit = window.childAt(widget.mapTo(window, center))
        require(widget.isEnabled() and widget.visibleRegion().contains(center)
                and (hit is widget or (hit and widget.isAncestorOf(hit))),
                f"Unreachable control: {widget.objectName() or widget.accessibleName() or type(widget).__name__}")

    def click(widget):
        if isinstance(widget, str):
            items = [b for b in window.stack.currentWidget().findChildren(QPushButton)
                     if b.isVisible() and widget in b.text()]
            require(len(items) == 1, f"Expected one visible button: {widget}")
            widget = items[0]
        reach(widget)
        QTest.mouseClick(widget, Qt.LeftButton)
        QTest.qWait(30)
        require(not dialogs, f"Unexpected dialog: {dialogs}")

    def open_dialog(button, title, image=None):
        nonlocal expected_dialog, screenshot
        screenshot = image
        observed.clear()
        expected_dialog = title
        try:
            click(button)
            require(len(observed) == 1, f"Expected one dialog: {title}")
            return observed[0]
        finally:
            expected_dialog = None

    def snapshot(name):
        with ExitStack() as restore:
            # 只在截图时替换临时目录前缀。实际点击、读写仍使用原来的隔离目录。
            if window.current_key in ("settings", "detail"):
                root = str(window.data_dir.parent)
                for kind in (QLabel, QLineEdit):
                    for field in window.stack.currentWidget().findChildren(kind):
                        value = field.text()
                        if root in value:
                            restore.enter_context(QSignalBlocker(field))
                            restore.callback(field.setText, value)
                            field.setText(value.replace(root, "示例目录"))
                            if isinstance(field, QLineEdit):
                                field.setCursorPosition(0)
            # 异步加载完成后，等下一轮布局事件定位标签和分页控件。
            QTest.qWait(120)
            require(window.grab().save(str(output / (name + ".png"))), "Screenshot failed")
        checks.append(name)
        print("OK", name, flush=True)

    def check_settings():
        ready(window.settings_page)
        scrolls = window.settings_page.findChildren(QScrollArea)
        require(window.current_key == "settings" and len(scrolls) == 1, "Expected one settings scroll area")
        scroll = scrolls[0]
        require(scroll.horizontalScrollBar().maximum() == 0, "Settings require horizontal scrolling")
        controls = [b for b in scroll.widget().findChildren(QPushButton) if b.isVisible()]
        # 对写操作仅检查可达性，不在此触发目录选择、同步或迁移。
        for text in ("我的个人主页", "立即同步订阅", "选择空文件夹并迁移", "完整备份", "从备份恢复"):
            matches = [b for b in controls if text in b.text()]
            require(len(matches) == 1, f"Missing or duplicate settings control: {text}")
            reach(matches[0])
        scroll.verticalScrollBar().setValue(0)
        fields = [edit for edit in scroll.widget().findChildren(QLineEdit)
                  if edit.isVisible() and edit.text() == BILI_UID]
        require(len(fields) == 1 and fields[0].isEnabled() and not fields[0].isReadOnly(),
                "Expected one editable Bilibili UID in settings")
        return scroll

    def check_connections(kind, object_name, screenshot):
        expected = people[kind]
        entry = profile.scroll.widget().findChild(QPushButton, object_name)
        require(profile.scroll.horizontalScrollBar().maximum() == 0, "Profile requires horizontal scrolling")
        require(entry is not None and f"{len(expected)} 人" in entry.accessibleName()
                and any(label.text() == str(len(expected)) for label in entry.findChildren(QLabel)),
                f"Incorrect {kind} count")
        click(entry)
        page = window.connections_page

        def check_list():
            ready(page)
            require(window.current_key == "connections" and page.kind == kind, f"Wrong list: {kind}")
            require(page.scroll.horizontalScrollBar().maximum() == 0, f"{kind} requires horizontal scrolling")
            names = " ".join(label.text() for label in page.scroll.widget().findChildren(QLabel) if label.isVisible())
            for group in people.values():
                for name in group:
                    require((name in names) == (name in expected), f"Unexpected {kind} membership: {name}")
            links = [b for b in page.scroll.widget().findChildren(QPushButton)
                     if b.isVisible() and b.text() == "去主页 →"]
            require(len(links) == len(expected), f"Wrong number of {kind} links")
            return links

        links = check_list()
        snapshot(screenshot)
        for name, peer in expected.items():
            target = next((link for link in links if name in link.accessibleName()), None)
            require(target is not None, f"Missing profile link for {name}")
            click(target)
            ready(profile)
            content = profile.scroll.widget()
            require(profile.uid == peer and any(name in label.text() for label in content.findChildren(QLabel)),
                    f"Opened wrong {kind} profile")
            require(not any(content.findChild(QPushButton, key) for key in ("profileFollowing", "profileFollowers")),
                    "Private list on another profile")
            click(profile.back_button)
            links = check_list()
        click(page.back_button)
        ready(profile)
        require(profile.uid == uid and profile.active_tab == 0, f"Did not return from {kind} to my profile")
        checks.append(f"{kind}-profile-and-back")

    window.announcement.stop()
    window.resize(1120, 720)
    window.show()
    catalog = window.catalog_page
    ready(catalog)
    snapshot("01-catalog")
    cards = catalog.scroll.widget().findChildren(BlueprintCard)
    require(catalog.width() == 916 and len(cards) == 3
            and catalog.scroll.horizontalScrollBar().maximum() == 0, "Small window layout")
    require(len({c.y() for c in cards}) == 1, "Expected one row with three cards")
    sidebar = window.sidebar
    badge = sidebar.sponsor_badge
    require(sidebar.uname.text() == SAMPLE_NAME and badge.isVisible()
            and sidebar.uname.geometry().bottom() < badge.y()
            and badge.width() >= badge.sizeHint().width()
            and sidebar.contentsRect().contains(badge.geometry()), "Clipped name or sponsor badge")
    checks.append("eight-character-name-and-badge")
    click(cards[0])
    ready(window.detail_page)
    click("查看作者主页")
    profile = window.profile_page
    ready(profile)
    require(profile.uid == uid and profile.active_tab == 0, "Unexpected author")
    checks.append("detail-to-author")
    bar = profile.scroll.widget().tabBar()
    require([bar.tabText(i) for i in range(bar.count())] == ["我的主页", "投稿管理", "举报与反馈", "我的订阅"],
            "Unexpected profile tabs")
    QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(1).center())
    ready(profile)
    require(profile.active_tab == 1, "Could not switch profile tab")
    click(window.sidebar.nav_buttons["settings"])
    settings = check_settings()
    snapshot("02-settings")
    bar = settings.verticalScrollBar()
    bar.setValue(settings.widget().findChild(LibraryPanel).y())
    snapshot("02-settings-local")
    bar.setValue(bar.maximum())
    snapshot("02-settings-migration")
    checks.append("single-settings-page")
    click("我的个人主页")
    ready(profile)
    require(profile.uid == uid and profile.active_tab == 0, "Profile did not return to overview")
    snapshot("03-profile")
    check_connections("following", "profileFollowing", "03-following")
    check_connections("followers", "profileFollowers", "03-followers")
    if shell_links:
        click("复制链接")
        require(QApplication.clipboard().text() == URL, "Copied URL does not match the UID")
        checks.append("clipboard-url")
        click("space.bilibili.com/")
        check_browser()
        checks.append("browser-url")
    # 上方的「返回设置」是正常的来源导航，只检查主页内容内的操作入口。
    require(not any("设置" in b.text() for b in profile.scroll.widget().findChildren(QPushButton) if b.isVisible()),
            "Settings must only open from the sidebar")
    click(window.sidebar.nav_buttons["settings"])
    check_settings()
    checks.append("profile-to-settings")
    if shell_links:
        click("打开数据目录")
        check_directory(window.data_dir)
        checks.append("explorer-directory")
    click(window.sidebar.nav_buttons["personal"])
    personal = window.personal_page
    ready(personal)
    require(personal.allow_favorites.isChecked(), "Favorites disabled for new account")
    snapshot("04-favorites")
    click(personal.tabs[1])
    ready(personal)
    require(personal.recording.isChecked(), "History disabled for new account")
    snapshot("05-history")

    store = window.backend.store
    for index, title in enumerate(("光帆轨道--42", "星环一期", "极轨双环--86"), 10):
        store.insert_blueprint({"fingerprint": f"{index:064x}", "kind": "dyson_sphere", "title": title,
                                "author_id": uid, "uploader_id": uid, "author_name": SAMPLE_NAME,
                                "price": 0, "category": "单层"})
    click(sidebar.nav_buttons["catalog"])
    ready(catalog)
    click(catalog.kind_buttons["dyson_sphere"])
    ready(catalog)
    combo = catalog.equivalent_combo
    require(combo.findData("42") >= 0 and combo.findData("unknown") >= 0, "Missing sphere facets")
    combo.setCurrentIndex(combo.findData("42"))
    ready(catalog)
    cards = catalog.scroll.widget().findChildren(BlueprintCard)
    require(len(cards) == 1 and cards[0].bp.get("dyson_equivalent") == 42, "Wrong sphere filter")
    snapshot("06-equivalent")
    click(cards[0])
    ready(window.detail_page)
    require(window.detail_page._bp.get("dyson_equivalent_source") == "title", "Missing sphere metadata")
    fields = window.detail_page.scroll.widget()
    require(any(x.text() == "单层" for x in fields.findChildren(QLabel)), "Missing legacy category")
    path, = (x for x in fields.findChildren(QLineEdit) if x.accessibleName() == "订阅目标目录")
    require(path.isReadOnly() and path.toolTip() == path.text(), "Subscription destination not readable")
    snapshot("06-equivalent-detail")
    copy_dir = fields.findChild(QPushButton, "copySyncDirectory")
    require(copy_dir is not None and path.text(), "Missing sync path or copy button")
    if shell_links:
        click(copy_dir)
        require(QApplication.clipboard().text() == path.text(), "Incomplete sync path in clipboard")
        checks.append("clipboard-sync-directory")
    else:
        reach(copy_dir)
    hints = [x for x in fields.findChildren(QLabel) if x.isVisible()]
    retry = next((x for x in hints if "自动同步失败" in x.text()), None)
    require(any("修改同步地址" in x.text() for x in hints) and retry is not None, "Missing sync instructions")
    window.detail_page.scroll.ensureWidgetVisible(retry)
    snapshot("06-sync-directory")
    back = window.detail_page.back_button
    require("返回蓝图广场" in back.text() and back.height() >= 42 and back.width() >= 158,
            "Missing prominent return button")
    click(back)
    ready(catalog)
    require(combo.currentData() == "42", "Returning lost the sphere filter")
    checks.append("return-to-filtered-catalog")

    click(sidebar.nav_buttons["submit"])
    ready(window.submit_page)
    snapshot("06-submit")
    folder = open_dialog("选择文件…", "选择蓝图文件")
    require(folder.samefile(window.data_dir.parent / "game" / "Blueprint"), "Wrong initial blueprint directory")
    checks.append("submit-current-directory")

    author, reporter = people["following"].values()
    judge = next(iter(people["followers"].values()))
    bid = store.insert_blueprint({"fingerprint": f"{20:064x}", "title": "引力矩阵 · 每分钟 1200",
                                  "author_id": author, "uploader_id": author,
                                  "author_name": store.get_user(author)["display_name"]})
    case_report = store.create_report(store.get_user(reporter), bid, "产量与标注不符",
                                      "满载测试 10 分钟，输出约 960 个/分，未达到标注的 1,200 个/分。")
    case = store.create_arbitration(case_report["id"], store.get_user(author),
                                    "标注产量按满级增产剂计算，未喷涂时会低于标注值。")
    cid = case["id"]
    store.vote_arbitration(cid, store.get_user(judge), 1, "复测后确认原说明里缺少增产条件。")
    store.comment_arbitration(cid, reporter, "已补测，切换增产剂后达到标注产量。")
    court = window.arbitration_page
    court.open_case(cid)
    ready(court)
    require(court.case_id == cid and court.cases[cid]["comment_count"] == 1, "Missing case discussion")
    snapshot("07-arbitration")
    rules = open_dialog("评审规则", "评审规则", "07-rules.png")
    require(all(term in rules for term in ("文明交流", "禁止辱骂", "参与争吵", "封禁")),
            "Missing conduct rules or consequences")
    checks.append("07-rules")
    bar = court.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    snapshot("07-discussion")
    click("投票理由")
    require(any(x.isVisible() and "复测后确认" in x.text() for x in court.scroll.widget().findChildren(QLabel)),
            "Vote reasons did not open")
    snapshot("07-votes")
    store.admin_close_arbitration(cid)
    court.open_case(cid)
    ready(court)
    require(court.cases[cid]["status"] == "decided" and court.cases[cid]["result"] == "problem",
            "Early admin settlement should use the existing weighted vote")
    court.scroll.verticalScrollBar().setValue(0)
    snapshot("07-settled")

    store.update_user(uid, points=1000)
    window.set_user(window.api.me()["user"])
    window.show_page("wallet")
    page = window.wallet_page
    ready(page)
    tile = page.findChild(QPushButton, "shopPreview_frame_orbit")
    require(tile is not None, "Avatar frame missing from shop")
    click(tile)
    action = page.findChild(QPushButton, "shopAction_frame_orbit")
    require(action is not None and store.get_user(uid)["points"] == 1000, "Preview charged points")
    reach(action)
    snapshot("08-shop")
    for code in ("frame_orbit", "border_gold", "effect_aurora", "title_traveler"):
        window.api.post("/api/shop/buy", {"code": code})
        window.api.post("/api/shop/equip", {"code": code})
    window.set_user(window.api.me()["user"])
    require(len(window.user["equipped"]) == 4, "Missing equipment after reloading account")
    window.show_page("me")
    ready(profile)
    snapshot("08-equipped")
    catalog.reset_filters(refresh=False)
    window.show_page("catalog")
    ready(catalog)
    snapshot("08-borders")
    require(not dialogs, f"Unexpected dialog: {dialogs}")
    guard.stop()


def exercise_remote(root, output, checks):
    """独立的服务端和客户端目录，原生窗口经 HTTP 登录，无共享 Store。"""
    from dspm.store import Store

    data = root / "service"
    secret = secrets.token_urlsafe()
    db = Store(data / "dspm.db")
    uid = db.create_user("owner", hash_password(secret), "远程管理员", role="admin")
    db.insert_blueprint({"fingerprint": "f" * 64, "title": "远程样例 · 光帆产线",
                         "author_id": uid, "uploader_id": uid, "author_name": "远程管理员"})
    server = create_server(data, host="127.0.0.1", port=0, remote=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api = ApiClient(f"http://127.0.0.1:{server.server_port}", remote=True)
        client = remote_data_dir(root / "client", api.base)
        backend = SimpleNamespace(local_enabled=False, remote=True, stop=api.close)
        window = MainWindow(api, backend, client)
        try:
            window.resize(1120, 720)
            window.show()
            dlg = LoginDialog(window)
            dlg.show()
            QTest.qWait(100)
            require(not dlg.remember.isVisible() and not window.needs_setup, "Unsafe remote login options")
            require(dlg.grab().save(str(output / "09-login.png")), "Remote login screenshot")
            checks.append("09-login")
            dlg.login_username.setText("owner")
            dlg.login_password.setText(secret)
            QTest.keyClick(dlg.login_password, Qt.Key_Return)
            require(dlg.user and dlg.user["id"] == uid, "Remote login failed")
            window.set_user(dlg.user)
            dlg.deleteLater()
            window.show_page("catalog")
            deadline = time.monotonic() + 12
            while window.catalog_page.request.loading:
                require(time.monotonic() < deadline, "Remote catalog timeout")
                QApplication.processEvents()
                time.sleep(0.005)
            QTest.qWait(100)
            cards = window.catalog_page.scroll.widget().findChildren(BlueprintCard)
            require(len(cards) == 1 and cards[0].bp["title"].startswith("远程样例"), "Remote catalog missing")
            window.show_page("settings")
            QTest.qWait(100)
            fields = {e.accessibleName(): e.text() for e in window.settings_page.findChildren(QLineEdit)}
            require(fields.get("服务器地址") == api.base and "游戏目录" not in fields, "Local controls exposed")
            require(window.grab().save(str(output / "09-remote.png")), "Remote settings screenshot")
            checks.append("09-remote")
            window.logout()
            require(not api.me()["user"] and not (client / "dspm.db").exists()
                    and not list(client.glob("*cookies*")), "Remote session or local library survived")
            checks.append("remote-login-catalog-logout")
        finally:
            window.close()
            QThreadPool.globalInstance().waitForDone(10000)
    finally:
        server.app.stop()
        server.shutdown()
        server.server_close()
        thread.join()


def run_ui(data, args, checks):
    # 明确指定测试目录，设置页不必查找玩家的游戏安装位置或蓝图目录。
    game = data.parent / "game"
    blueprints = game / "Blueprint"
    blueprints.mkdir(parents=True)
    save_local_config(data, {"game_dir": str(game), "manual_blueprint_dir": str(blueprints)})
    token = secrets.token_urlsafe()
    server = create_server(data, port=0, desktop_token=token, auto_sync=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api = ApiClient(f"http://127.0.0.1:{server.server_port}", desktop_token=token)
        uid = api.setup_admin("sample", SAMPLE_NAME, secrets.token_urlsafe())["user"]["id"]
        api.post("/api/account/profile", {"bilibili_uid": BILI_UID, "bio": "在群星间建工厂"})
        store = server.app.store
        store.set_sponsor(uid, True)
        people = sample_connections(store, uid)
        for index, title in enumerate(("钛合金生产线", "引力矩阵生产线", "太阳帆生产线")):
            store.insert_blueprint({"fingerprint": f"{index:064x}", "title": title,
                                    "author_id": uid, "uploader_id": uid, "author_name": SAMPLE_NAME,
                                    "price": 0, "buildings": 120 + index, "category": "生产线"})
        window = MainWindow(api, server.app, data)
        try:
            exercise(window, uid, people, args.output, args.shell_links, checks)
        finally:
            window.close()
            QThreadPool.globalInstance().waitForDone(10000)
    finally:
        server.app.stop()
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exe", type=Path, help="用临时数据目录验证独立的 Windows EXE")
    parser.add_argument("--shell-links", action="store_true",
                        help="仅限一次性 Windows 运行器，实际打开网页和资源管理器并验证目标")
    args = parser.parse_args()
    if (args.exe or args.shell_links) and sys.platform != "win32":
        parser.error("--exe and --shell-links require Windows")
    if args.shell_links and os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        parser.error("--shell-links requires a disposable GitHub-hosted runner")
    args.output.mkdir(parents=True, exist_ok=True)
    # Windows 的系统文件选择器会暂停 Qt 定时器。只让验证进程使用可自动检查和关闭的 Qt 对话框。
    QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
    app = QApplication([])
    apply_theme(app)
    report = {"system": platform.system(), "python": platform.python_version(),
              "qt": qVersion(), "platform": app.platformName(), "passed": [], "complete": False}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            os.environ.update(DSPM_DATA=str(root / "data"), DSP_GAME_DIR=str(root / "game"), DSPM_UPDATE_URL="")
            if args.exe:
                require(app.platformName() == "windows", "Expected native Windows Qt")
                check_exe(args.exe, root / "packaged")
                report["passed"].append("packaged-exe")
            run_ui(root / "data", args, report["passed"])
            exercise_remote(root, args.output, report["passed"])
            report["complete"] = True
    finally:
        (args.output / "checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
