"""HTTP 服务：静态网页 + JSON API。纯标准库 ThreadingHTTPServer。

页面在 dspm/web/，接口都在 /api/ 下面。本机一体化模式下还有 /api/local/*
（找蓝图目录、同步订阅、迁移目录）。--remote 仅提供远程桌面 API，由同机 HTTPS 网关转发。
"""

from __future__ import annotations

import base64
import ipaddress
import json
import math
import mimetypes
import re
import secrets
import threading
import time
import traceback
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, auth, discussion, economy, paths, permissions, personal, rates, sync
from .authors import expire_unclaimed_authors
from .bpcheck import (
    BlueprintTextError,
    inspect_blueprint_text,
    inspect_dyson_text,
    inspect_mecha_bytes,
)
from .config import DEFAULT_PORT, load_local_config
from .equivalent import DYSON_TITLE_LIMIT, equivalent_filter, manual_equivalent
from .kinds import KINDS, KIND_EXT
from .originals import ensure_original, read_original
from .migrate import (
    MigrationError,
    load_undo_record,
    migrate_with_undo,
    undo_last_migration,
)
from .profiles import bilibili_uid
from .store import InsufficientPoints, Store, StoreError, VersionConflict
from .tagging import DEFAULT_TAG_VIEWS, infer_final_product

WEB_DIR = Path(__file__).resolve().parent / "web"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff]{2,24}$")
MAX_BODY = 24 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra or {}


def public_user(u: dict | None) -> dict | None:
    if not u:
        return None
    lvl = permissions.level_of(u)
    ap = int(u.get("author_points") or 0)
    ae = int(u.get("author_exp") or 0)
    return {"id": u["id"], "username": u["username"],
            "display_name": u.get("display_name") or u["username"],
            "role": "admin" if lvl <= 2 else "member",
            "can_upload": _can_upload(u),
            "level": lvl,
            "is_author": bool(u.get("is_author")),
            "avatar": u.get("avatar") or "",
            "points": int(u.get("points") or 0),
            "sponsor_active": int(u.get("sponsor_since") or 0) > 0,
            "sponsor_since": int(u.get("sponsor_since") or 0),
            "author_points": ap,
            "author_exp": ae,
            "author_level": economy.author_level(ae),
            "author_level_name": economy.author_level_name(ae),
            "max_price": max(economy.max_price_for(ae), 100) if lvl <= 2 else economy.max_price_for(ae),
            "bio": u.get("bio") or "",
            "bilibili_uid": u.get("bilibili_uid") or "",
            "equipped": economy.equipped_of(u),
            "created_at": u.get("created_at")}


def _profile_user(u: dict) -> dict:
    """公开主页、关注名单和赞助者名单不需要钱包数据。"""
    profile = public_user(u)
    for key in ("points", "author_points", "max_price"):
        profile.pop(key, None)
    return profile


def _image_data(value: str, max_length: int) -> None:
    """只接受与声明格式相符的栅格图片，避免将其他内容交给桌面图片加载器。"""
    header, _, encoded = value.partition(",")
    if len(value) > max_length:
        raise ApiError(400, "图片太大，请压缩后重试。")
    try:
        image = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ApiError(400, "图片内容读不出来。") from exc
    valid = {
        "png": image.startswith(b"\x89PNG\r\n\x1a\n"),
        "jpeg": image.startswith(b"\xff\xd8\xff"),
        "jpg": image.startswith(b"\xff\xd8\xff"),
        "gif": image.startswith((b"GIF87a", b"GIF89a")),
        "webp": image.startswith(b"RIFF") and image[8:12] == b"WEBP",
    }
    if not any(header.lower() == f"data:image/{fmt};base64" and ok for fmt, ok in valid.items()):
        raise ApiError(400, "请选择有效的 PNG、JPG、GIF 或 WebP 图片。")


def _integer(value, message: str) -> int:
    # 兼容旧客户端传来的十进制字符串，拒绝布尔值、小数截断和超出 SQLite 范围的数。
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]{1,19}", value.strip()):
        value = int(value)
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ApiError(400, message)
    return value


def _flag(value) -> bool:
    if type(value) is bool or (type(value) is int and value in (0, 1)):
        return bool(value)
    raise ApiError(400, "开关值应为 true 或 false。")


def _positive_rate(value, label: str) -> float:
    try:
        rate = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ApiError(400, f"{label}要填数字。") from exc
    if isinstance(value, bool) or not math.isfinite(rate) or rate <= 0:
        raise ApiError(400, f"{label}要大于 0。")
    return rate


def _clean_inputs(raw) -> list[dict]:
    """工厂蓝图的输入物料：[{product, per_minute}, ...]；空行丢掉，数值必须 > 0。"""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ApiError(400, "输入物料要是一个列表。")
    if len(raw) > rates.MAX_RECIPE_ROWS:
        raise ApiError(400, f"输入物料最多填 {rates.MAX_RECIPE_ROWS} 行。")
    out: list[dict] = []
    seen: set[str] = set()
    for x in raw:
        if not isinstance(x, dict):
            continue
        name = str(x.get("product") or "").strip()[:30]
        if not name or name in seen:
            continue
        pm = _positive_rate(x.get("per_minute"), "输入数量")
        seen.add(name)
        out.append({"product": name, "per_minute": pm})
    return out


def _clean_outputs(raw) -> list[dict]:
    """工厂的多产物列表：[{product, per_minute}, ...]；至少要有一个，数值 > 0。"""
    if raw in (None, ""):
        raise ApiError(400, "请至少填一个产出物品。")
    if not isinstance(raw, list):
        raise ApiError(400, "产出物品要是一个列表。")
    if len(raw) > rates.MAX_RECIPE_ROWS:
        raise ApiError(400, f"产出物品最多填 {rates.MAX_RECIPE_ROWS} 行。")
    out: list[dict] = []
    seen: set[str] = set()
    for x in raw:
        if not isinstance(x, dict):
            continue
        name = str(x.get("product") or "").strip()[:30]
        if not name or name in seen:
            continue
        pm = _positive_rate(x.get("per_minute"), "产出速度")
        seen.add(name)
        out.append({"product": name, "per_minute": pm})
    if not out:
        raise ApiError(400, "请至少填一个产出物品。")
    return out


def _can_upload(u: dict | None) -> bool:
    return bool(u) and permissions.level_of(u) != 6 and (permissions.is_admin(u) or bool(u.get("can_upload"))
                        or bool(u.get("is_author")))


def _is_admin(u: dict | None) -> bool:
    return permissions.is_admin(u)


class App:
    def __init__(self, data_dir: str | Path, *, local_enabled: bool = True, auto_sync: bool = True,
                 sync_interval: float = 20.0, web_enabled: bool = False,
                 remote: bool = False, allow_registration: bool = False):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir = self.data_dir / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        self.store = Store(self.data_dir / "dspm.db")
        if not self.store.get_setting("formal_release_at"):
            self.store.set_setting("formal_release_at", str(int(time.time())))
        try:
            expire_unclaimed_authors(self.store)
        except Exception:
            pass
        try:
            if not self.store.list_tag_views():
                for i, view in enumerate(DEFAULT_TAG_VIEWS):
                    self.store.add_tag_view(view["name"], view["criteria"], position=i)
            if "非制造型蓝图" not in {v.get("name") for v in self.store.list_tag_views()}:
                extra = next(v for v in DEFAULT_TAG_VIEWS if v["name"] == "非制造型蓝图")
                self.store.add_tag_view(extra["name"], extra["criteria"],
                                        position=len(self.store.list_tag_views()))
        except Exception:
            pass
        try:
            self.store.ensure_shop_items()
        except Exception:
            pass
        try:
            self.store.recompute_all_author_exp()
        except Exception:
            pass
        self.remote = remote
        self.allow_registration = not remote or allow_registration
        self.local_enabled = bool(local_enabled) and not remote
        self.auto_sync = bool(auto_sync) and not remote
        self.web_enabled = bool(web_enabled) and not remote
        self.sync_interval = sync_interval
        self._stop = threading.Event()
        self._auto_sync_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # ----- background sync -----

    def start_background_sync(self) -> None:
        if not (self.local_enabled and self.auto_sync) or self._thread:
            return
        self._thread = threading.Thread(target=self._sync_loop, name="dspm-autosync", daemon=True)
        self._thread.start()

    def _sync_loop(self) -> None:
        while not self._stop.wait(self.sync_interval):
            try:
                with self._auto_sync_lock:
                    uid = self.store.active_sync_user_id()
                    if uid is not None:
                        sync.sync_subscriptions(self.store, uid, data_dir=self.data_dir)
            except Exception:
                self.log_error("auto sync failed")

    def stop(self) -> None:
        self._stop.set()

    def log_error(self, context: str) -> None:
        try:
            with (self.data_dir / "logs" / "error.log").open("a", encoding="utf-8") as f:
                f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {context}\n")
                f.write(traceback.format_exc())
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 路由表
# --------------------------------------------------------------------------- #

ROUTES: list[tuple[str, re.Pattern, callable]] = []


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return deco


def _new_invite_code(store: Store) -> str:
    for _ in range(50):
        code = auth.new_invite_code()
        if not any(i["code"] == code for i in store.list_invites()):
            return code
    raise StoreError("邀请码生成失败，再试一次。")


def _require_user(req: dict) -> dict:
    if not req["user"]:
        raise ApiError(401, "先登录。")
    if permissions.level_of(req["user"]) == 6:
        raise ApiError(403, "游客只能浏览。")
    return req["user"]


def _require_admin(req: dict) -> dict:
    u = _require_user(req)
    if not _is_admin(u):
        raise ApiError(403, "只有管理员能做这个。")
    return u


def _int_arg(args: dict, name: str, default=None):
    raw = (args.get(name) or [None])[0]
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if not -(2**63) <= value < 2**63:
        raise ApiError(400, "数值超出范围。")
    return value


# --------------------------------------------------------------------------- #
# 账号
# --------------------------------------------------------------------------- #

def _issue_session(app: App, uid: int, expected_password_hash: str | None = None) -> str:
    token = auth.new_session_token()
    app.store.create_session(
        uid, auth.remote_session_key(token) if app.remote else token,
        ttl=auth.REMOTE_TTL if app.remote else auth.TOKEN_TTL,
        expected_password_hash=expected_password_hash, login=True, activate=app.local_enabled)
    return token


@route("POST", r"/api/register")
def api_register(app: App, req: dict):
    if not app.allow_registration:
        raise ApiError(403, "服务器未开放注册，请联系管理员创建账号。")
    b = req["body"]
    username = str(b.get("username", "")).strip()
    password = b.get("password", "")
    if not isinstance(password, str):
        raise ApiError(400, "密码须为文本。")
    if not USERNAME_RE.match(username):
        raise ApiError(400, "用户名要 2~24 个字，只能用中文、字母、数字、_ 和 -。")
    if len(password) < 6:
        raise ApiError(400, "密码至少 6 位。")
    if not app.store.count_users():
        raise ApiError(409, "请先完成管理员初始化。")
    # 注册不需要邀请码；上传资格要另外填管理员发的上传邀请码。
    try:
        uid = app.store.create_user(username, auth.hash_password(password), b.get("display_name", ""))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    token = _issue_session(app, uid)
    app.store.audit(uid, "register", "open registration")
    return {"user": public_user(app.store.get_user(uid)), "token": token}


@route("POST", r"/api/login")
def api_login(app: App, req: dict):
    b = req["body"]
    username = str(b.get("username", "")).strip()
    password = b.get("password", "")
    if not isinstance(password, str):
        raise ApiError(400, "密码须为文本。")
    u = app.store.get_user_by_username(username)
    if not u or not auth.verify_password(password, u["password_hash"]):
        raise ApiError(401, "用户名或密码不对。")
    try:
        token = _issue_session(app, u["id"], u["password_hash"])
    except StoreError as exc:
        raise ApiError(401, "账号已变化，请重新登录。") from exc
    return {"user": public_user(u), "token": token}


@route("POST", r"/api/setup")
def api_setup(app: App, req: dict):
    """第一次用：库里一个用户都没有时，在网页上建第一个管理员。"""
    if app.remote:
        raise ApiError(403, "远程服务需要在服务器上先初始化管理员。")
    if app.store.count_users() > 0:
        raise ApiError(400, "已经初始化过了，直接登录。")
    b = req["body"]
    username = str(b.get("username", "")).strip()
    password = b.get("password", "")
    if not isinstance(password, str):
        raise ApiError(400, "密码须为文本。")
    if not USERNAME_RE.match(username):
        raise ApiError(400, "用户名要 2~24 个字，只能用中文、字母、数字、_ 和 -。")
    if len(password) < 6:
        raise ApiError(400, "密码至少 6 位。")
    try:
        uid = app.store.create_user(username, auth.hash_password(password), b.get("display_name", ""),
                                    role="admin", level=1, require_empty=True)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    token = _issue_session(app, uid)
    app.store.audit(uid, "setup", "first admin")
    return {"user": public_user(app.store.get_user(uid)), "token": token}


@route("POST", r"/api/logout")
def api_logout(app: App, req: dict):
    if req["token"]:
        # 等本轮写入完成，再登出，避免已选中该账号的后台任务在登出后继续写入。
        with app._auto_sync_lock:
            app.store.delete_session(req["token"])
    return {"ok": True}


@route("GET", r"/api/me")
def api_me(app: App, req: dict):
    u = req["user"]
    if not u:
        return {"user": None, "needs_setup": app.store.count_users() == 0}
    u = app.store.get_user(u["id"]) or u
    subs = app.store.list_subscribed(u["id"])
    uploads = app.store.list_blueprints(owner_id=u["id"], include_hidden=True,
                                        page_size=1, viewer_id=u["id"])
    return {"user": public_user(u),
            "subscription_count": len(subs),
            "upload_count": uploads["total"]}


@route("POST", r"/api/account/profile")
def api_account_profile(app: App, req: dict):
    u = _require_user(req)
    b = req["body"]
    fields: dict = {}
    if "display_name" in b:
        fields["display_name"] = b["display_name"]
    if "bio" in b:
        fields["bio"] = str(b.get("bio") or "").strip()[:300]
    if "bilibili_uid" in b:
        buid = bilibili_uid(b["bilibili_uid"])
        if buid is None:
            raise ApiError(400, "B 站 UID 须为 1～15 位正整数，留空可清除。")
        fields["bilibili_uid"] = buid
    if fields:
        try:
            app.store.update_user(u["id"], **fields)
        except StoreError as exc:
            raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "profile", ",".join(fields))
    return {"user": public_user(app.store.get_user(u["id"]))}


@route("POST", r"/api/account/avatar")
def api_account_avatar(app: App, req: dict):
    u = _require_user(req)
    avatar = str(req["body"].get("avatar") or "").strip()
    if avatar not in ("default:1", "default:2", "default:3"):
        _image_data(avatar, 1024 * 1024)
    app.store.update_user(u["id"], avatar=avatar)
    app.store.audit(u["id"], "avatar", "default" if avatar.startswith("default:") else "upload")
    return {"user": public_user(app.store.get_user(u["id"]))}


@route("GET", r"/api/levels")
def api_levels(app: App, req: dict):
    names = permissions.get_level_names(app.store)
    return {"levels": [{"level": k, "name": names[k]} for k in sorted(names)]}


@route("GET", r"/api/me/wallet")
def api_me_wallet(app: App, req: dict):
    u = _require_user(req)
    return app.store.get_wallet(u["id"])


@route("GET", r"/api/update/state")
def api_update_state(app: App, req: dict):
    from .updates import notes_for
    last = app.store.get_setting("last_announced_version")
    return {"version": __version__, "show_announcement": bool(last and last != __version__),
            "notes": notes_for(__version__),
            "feed_configured": bool(app.store.get_setting("update_feed_url"))}


@route("POST", r"/api/update/announced")
def api_update_announced(app: App, req: dict):
    app.store.set_setting("last_announced_version", __version__)
    return {"ok": True}


@route("GET", r"/api/update/check")
def api_update_check(app: App, req: dict):
    from .updates import check_for_update
    try:
        return check_for_update(app.store)
    except (OSError, ValueError, RecursionError) as exc:
        raise ApiError(400, "检查更新失败，请检查网络和更新源配置。") from exc


@route("POST", r"/api/checkin")
def api_checkin(app: App, req: dict):
    u = _require_user(req)
    try:
        got = app.store.checkin(u["id"])
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "checkin", str(got.get("gained")))
    return {"checkin": got, "user": public_user(app.store.get_user(u["id"]))}


@route("GET", r"/api/sponsors")
def api_sponsors(app: App, req: dict):
    q = (req["args"].get("q") or [""])[0]
    rows = [_profile_user(x) for x in app.store.list_sponsors(q)]
    return {"sponsors": rows, "total": len(rows)}


@route("GET", r"/api/shop")
def api_shop(app: App, req: dict):
    return {"items": app.store.list_shop_items(req["user"]["id"] if req["user"] else None),
            "wallet": (app.store.get_wallet(req["user"]["id"]) if req["user"] else None)}


@route("POST", r"/api/shop/buy")
def api_shop_buy(app: App, req: dict):
    u = _require_user(req)
    try:
        r = app.store.buy_shop_item(u["id"], str(req["body"].get("code") or ""))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "shop_buy", str(req["body"].get("code") or ""))
    return {"ok": True, **r, "user": public_user(app.store.get_user(u["id"]))}


@route("POST", r"/api/shop/equip")
def api_shop_equip(app: App, req: dict):
    u = _require_user(req)
    try:
        eq = app.store.equip_item(u["id"], req["body"].get("code") or None,
                                  req["body"].get("kind") or None)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"equipped": eq, "user": public_user(app.store.get_user(u["id"]))}


@route("POST", r"/api/account/password")
def api_account_password(app: App, req: dict):
    u = _require_user(req)
    b = req["body"]
    old = b.get("old_password", "")
    new = b.get("new_password", "")
    if not isinstance(old, str) or not isinstance(new, str):
        raise ApiError(400, "密码须为文本。")
    cur = app.store.get_user(u["id"])
    if not cur or not auth.verify_password(old, cur["password_hash"]):
        raise ApiError(400, "原密码不对。")
    if len(new) < 6:
        raise ApiError(400, "新密码至少 6 位。")
    if new == old:
        raise ApiError(400, "新密码不能和原密码一样。")
    try:
        app.store.set_password_hash(u["id"], auth.hash_password(new), keep_token=req.get("token") or "",
                                    expected_password_hash=cur["password_hash"])
    except StoreError as exc:
        raise ApiError(409, str(exc)) from exc
    app.store.audit(u["id"], "password", "changed")
    return {"ok": True}


@route("POST", r"/api/upload-invite")
def api_claim_upload_invite(app: App, req: dict):
    """普通用户填管理员发的上传邀请码，拿到上传资格。"""
    u = _require_user(req)
    code = str(req["body"].get("code", "")).strip()
    try:
        app.store.claim_upload_invite(u["id"], code)
    except StoreError as exc:
        raise ApiError(400, str(exc))
    app.store.audit(u["id"], "claim_upload_invite", "used")
    return {"user": public_user(app.store.get_user(u["id"]))}


# --------------------------------------------------------------------------- #
# 蓝图广场 / 详情 / 投稿
# --------------------------------------------------------------------------- #

def _equivalent_query(args: dict) -> str:
    try:
        return equivalent_filter((args.get("dyson_equivalent") or [""])[0])
    except ValueError as exc:
        raise ApiError(400, "当量筛选请使用 known、unknown、overflow 或非负整数。") from exc


def _equivalent_input(body: dict, kind: str) -> dict:
    # 省略表示保留手填值，显式清空表示恢复按标题识别。写入原件之前先校验。
    if "dyson_equivalent" not in body:
        return {}
    try:
        value = manual_equivalent(body["dyson_equivalent"])
    except ValueError as exc:
        raise ApiError(400, str(exc)) from exc
    if kind != "dyson_sphere":
        if value is not None:
            raise ApiError(400, "只有戴森球蓝图可以填写当量。")
        return {}
    return {"dyson_equivalent": value}


@route("GET", r"/api/blueprints")
def api_blueprints(app: App, req: dict):
    args = req["args"]
    viewer = req["user"]["id"] if req["user"] else None
    include_hidden = False
    if (args.get("all") or [""])[0] == "1":
        if not _is_admin(req["user"]):
            raise ApiError(403, "只有管理员能看全部。")
        include_hidden = True
    sort = (args.get("sort") or ["composite"])[0]
    kind = (args.get("kind") or [""])[0].strip().lower()
    if kind and kind not in KINDS:
        kind = ""
    result = app.store.list_blueprints(
        q=(args.get("q") or [""])[0].strip(),
        sort=sort, category=(args.get("category") or [""])[0].strip(),
        category_path=(args.get("category_path") or [""])[0].strip(),
        version_family=(args.get("version_family") or [""])[0].strip(),
        tag=(args.get("tag") or [""])[0].strip(),
        without_tag=(args.get("without_tag") or [""])[0].strip(),
        product=(args.get("product") or [""])[0].strip(),
        dyson_equivalent=_equivalent_query(args),
        kind=kind,
        author=(args.get("author") or [""])[0].strip(),
        author_id=_int_arg(args, "author_id", None),
        page=_int_arg(args, "page", 1), page_size=_int_arg(args, "page_size", 24),
        viewer_id=viewer, include_hidden=include_hidden,
    )
    result["stats"] = app.store.stats()
    result["categories"] = app.store.categories()
    # 表格等纯文本列表可跳过预览图读取，默认保留广场和旧客户端的响应。
    with_previews = (args.get("previews") or ["1"])[0] != "0"
    pv = app.store.get_previews([x["id"] for x in result["items"]]) if with_previews else {}
    for it in result["items"]:
        it["preview"] = pv.get(it["id"], "")
    return result


@route("GET", r"/api/facets")
def api_facets(app: App, req: dict):
    args = req["args"]
    kind = (args.get("kind") or [""])[0].strip().lower()
    if kind and kind not in KINDS:
        kind = ""
    return app.store.facets(kind=kind, q=(args.get("q") or [""])[0].strip())


@route("GET", r"/api/tag-views")
def api_tag_views(app: App, req: dict):
    return {"views": app.store.list_tag_views()}


@route("POST", r"/api/admin/tag-views")
def api_admin_tag_views(app: App, req: dict):
    u = _require_admin(req)
    views = req["body"].get("views")
    if not isinstance(views, list):
        raise ApiError(400, "views 要是列表。")
    clean = []
    for v in views:
        if not isinstance(v, dict) or not str(v.get("name") or "").strip():
            raise ApiError(400, "标签页要有名字。")
        clean.append({"id": v.get("id"), "name": str(v["name"]).strip()[:30],
                      "criteria": v.get("criteria") or {}})
    app.store.replace_tag_views(clean, created_by=u["id"])
    app.store.audit(u["id"], "set_tag_views", f"{len(clean)} views")
    return {"views": app.store.list_tag_views()}


@route("GET", r"/api/blueprints/(?P<id>\d+)")
def api_blueprint_detail(app: App, req: dict, id: str):
    viewer = req["user"]["id"] if req["user"] else None
    bp = app.store.get_blueprint(int(id), viewer)
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if bp["status"] != "published" and not permissions.can_edit_blueprint(req["user"], bp):
        raise ApiError(404, "这张蓝图已经下架了。")
    bp["preview"] = app.store.get_previews([bp["id"]]).get(bp["id"], "")
    bp["latest_version_id"] = app.store.latest_version(bp["id"])
    if viewer and permissions.level_of(req["user"]) != 6:
        bp.update(personal.detail_state(app.store, viewer, bp["id"]))
    return {"blueprint": bp}


# 收藏和浏览记录仅供当前登录账号访问，读取详情、打开对比本身均无写入副作用。
@route("GET", r"/api/me/(?P<collection>favorites|history)")
def api_personal_list(app: App, req: dict, collection: str):
    uid = _require_user(req)["id"]
    args = req["args"]
    return personal.list_personal(
        app.store, uid, history=collection == "history", page=_int_arg(args, "page", 1),
        page_size=_int_arg(args, "page_size", 20), q=(args.get("q") or [""])[0].strip(),
        kind=(args.get("kind") or [""])[0])


def _personal_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ApiError(400, "蓝图编号无效。")
    return value


def _personal_writer(req: dict) -> int:
    # 后台请求可能晚于账号切换。账号始终由会话决定，旧窗口的写入直接丢弃。
    uid = _require_user(req)["id"]
    expected = req.get("body", {}).get("expected_user_id", uid)
    if type(expected) is not int or expected != uid:
        raise ApiError(409, "账号已切换，请重新操作。")
    return uid


@route("POST", r"/api/me/favorites")
def api_favorite(app: App, req: dict):
    uid = _personal_writer(req)
    bid = _personal_id(req["body"].get("blueprint_id"))
    on = req["body"].get("on")
    if type(on) is not bool:
        raise ApiError(400, "请指定是否收藏。")
    try:
        saved = personal.favorite(app.store, uid, bid, on)
    except personal.FavoritesPaused as exc:
        raise ApiError(409, str(exc)) from exc
    if on and not saved:
        raise ApiError(404, "找不到可收藏的蓝图。")
    return {"favorited": saved}


@route("POST", r"/api/me/favorites/enabled")
def api_favorites_enabled(app: App, req: dict):
    uid = _personal_writer(req)
    enabled = req["body"].get("enabled")
    if type(enabled) is not bool:
        raise ApiError(400, "请指定是否允许新增收藏。")
    personal.set_favorites_enabled(app.store, uid, enabled)
    return {"favorites_enabled": enabled}


@route("POST", r"/api/me/history/recording")
def api_recording(app: App, req: dict):
    uid = _personal_writer(req)
    enabled = req["body"].get("enabled")
    if type(enabled) is not bool:
        raise ApiError(400, "请指定是否记录浏览。")
    personal.set_recording(app.store, uid, enabled)
    return {"history_enabled": enabled}


@route("POST", r"/api/me/history")
def api_record_visit(app: App, req: dict):
    uid = _personal_writer(req)
    bid = _personal_id(req["body"].get("blueprint_id"))
    return {"recorded": personal.record_visit(app.store, uid, bid)}


@route("DELETE", r"/api/me/history/(?P<id>[0-9]{1,19})")
def api_history_remove(app: App, req: dict, id: str):
    uid = _personal_writer(req)
    return {"removed": personal.forget(app.store, uid, _personal_id(int(id)))}


@route("DELETE", r"/api/me/history")
def api_history_clear(app: App, req: dict):
    uid = _personal_writer(req)
    if req["body"].get("confirm") is not True:
        raise ApiError(400, "请先确认清空本账号的浏览记录。")
    return {"removed": personal.forget(app.store, uid)}


@route("GET", r"/api/users/(?P<id>\d+)")
def api_user_profile(app: App, req: dict, id: str):
    uid = int(id)
    u = app.store.get_user(uid)
    if not u:
        raise ApiError(404, "没有这个用户。")
    viewer = req["user"]["id"] if req["user"] else None
    r = app.store.list_blueprints(author_id=uid, page=1, page_size=12, viewer_id=viewer)
    pv = app.store.get_previews([x["id"] for x in r["items"]])
    for it in r["items"]:
        it["preview"] = pv.get(it["id"], "")
    st = app.store.profile_stats(uid)
    st.update(app.store.follow_counts(uid))
    return {"user": public_user(u) if uid == viewer else _profile_user(u), "stats": st,
            "is_following": app.store.is_following(viewer, uid) if viewer and viewer != uid else False,
            "blueprints": r["items"], "blueprint_total": r["total"]}


@route("POST", r"/api/users/(?P<id>\d+)/follow")
def api_user_follow(app: App, req: dict, id: str):
    u = _require_user(req)
    on = req["body"].get("on")
    try:
        now = app.store.follow(u["id"], int(id), on if on is None else _flag(on))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "follow", f"{id} {now}")
    fc = app.store.follow_counts(int(id))
    return {"ok": True, "is_following": now, **fc}


@route("GET", r"/api/users/(?P<id>\d+)/following")
def api_user_following(app: App, req: dict, id: str):
    if not app.store.get_user(int(id)):
        raise ApiError(404, "没有这个用户。")
    return {"users": [_profile_user(u) for u in app.store.list_following(int(id))]}


@route("GET", r"/api/users/(?P<id>\d+)/followers")
def api_user_followers(app: App, req: dict, id: str):
    if not app.store.get_user(int(id)):
        raise ApiError(404, "没有这个用户。")
    return {"users": [_profile_user(u) for u in app.store.list_followers(int(id))]}


@route("POST", r"/api/blueprints/(?P<id>\d+)/preview")
def api_blueprint_preview(app: App, req: dict, id: str):
    u = _require_user(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if not permissions.can_edit_blueprint(u, bp):
        raise ApiError(403, "只有作者或上传者能改这张蓝图的预览图。")
    data = str(req["body"].get("preview") or "").strip()
    if data:
        _image_data(data, 2_000_000)
    app.store.set_preview(int(id), data)
    app.store.audit(u["id"], "preview", str(id))
    return {"ok": True}


@route("POST", r"/api/my/blueprints/(?P<id>\d+)/edit")
def api_my_blueprint_edit(app: App, req: dict, id: str):
    u = _require_user(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if not permissions.can_edit_blueprint(u, bp):
        raise ApiError(403, "只能改自己的蓝图。")
    b = req["body"]
    fields = _equivalent_input(b, bp["kind"])
    if "title" in b:
        t = str(b.get("title") or "").strip()
        limit = DYSON_TITLE_LIMIT if bp["kind"] == "dyson_sphere" else 200
        if not t or len(t) > limit:
            raise ApiError(400, f"标题要 1~{limit} 个字。")
        fields["title"] = t
    if "description" in b:
        fields["description"] = str(b.get("description") or "")[:8000]
    if "tags" in b:
        fields["tags"] = str(b.get("tags") or "").strip()[:300]
    if "price" in b:
        price = _integer(b.get("price"), "价格要是一个整数积分。")
        author = app.store.get_user(int(bp.get("author_id") or u["id"])) if bp.get("author_id") else u
        cap = economy.max_price_for(int((author or u).get("author_exp") or 0))
        if _is_admin(u):
            cap = max(cap, 100)
        if price < 0 or price > cap:
            raise ApiError(400, f"作者等级当前最多能设 {cap} 积分。")
        fields["price"] = price
    edit_kind = bp.get("kind") or "factory"
    tags_after = (fields["tags"].replace("，", ",").split(",") if "tags" in fields
                  else bp["tags_list"])
    edit_nonman = "非制造型蓝图" in {t.strip() for t in tags_after}
    if edit_kind == "factory" and not edit_nonman:
        if "outputs" in b:
            outs = _clean_outputs(b.get("outputs"))
            fields["outputs_json"] = json.dumps(outs, ensure_ascii=False)
            fields["final_product"] = outs[0]["product"]
            fields["per_minute"] = outs[0]["per_minute"]
        else:
            if "final_product" in b:
                fprod = str(b.get("final_product") or "").strip()
                if not fprod:
                    raise ApiError(400, "请填写最终产物。")
                fields["final_product"] = fprod[:30]
            if "per_minute" in b:
                pm = _positive_rate(b.get("per_minute"), "每分钟产量")
                fields["per_minute"] = pm
            if "final_product" in b or "per_minute" in b:
                fpa = fields.get("final_product", bp.get("final_product") or "")
                pma = float(fields.get("per_minute", bp.get("per_minute") or 0) or 0)
                fields["outputs_json"] = (
                    json.dumps([{"product": fpa, "per_minute": pma}], ensure_ascii=False)
                    if fpa and fpa != "未分类" and pma > 0 else "[]")
        if "inputs" in b:
            fields["inputs_json"] = json.dumps(_clean_inputs(b.get("inputs")), ensure_ascii=False)
    elif edit_kind == "factory":
        fields["final_product"] = ""
        fields["per_minute"] = 0.0
        fields["inputs_json"] = "[]"
        fields["outputs_json"] = "[]"
    app.store.update_blueprint(int(id), **fields)
    app.store.audit(u["id"], "my_edit_blueprint", f"bp={id}")
    return {"blueprint": app.store.get_blueprint(int(id), u["id"])}


@route("POST", r"/api/blueprints/(?P<id>\d+)/new-version")
def api_blueprint_new_version(app: App, req: dict, id: str):
    u = _require_user(req)
    old = app.store.get_blueprint(int(id), u["id"])
    if not old:
        raise ApiError(404, "没有这张蓝图。")
    if not permissions.can_edit_blueprint(u, old):
        raise ApiError(403, "只有作者能上传新版本。")
    new_id = _integer(req["body"].get("new_blueprint_id"), "要指定新版本蓝图。")
    try:
        app.store.add_blueprint_version(int(id), new_id, u["id"])
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "blueprint_version", f"old={id} new={new_id}")
    return {"ok": True, "new_blueprint_id": new_id}


@route("POST", r"/api/blueprints")
def api_upload(app: App, req: dict):
    u = _require_user(req)
    if not _can_upload(u):
        raise ApiError(403, "这个账号还没有上传资格。先在「投稿」页填管理员给你的上传邀请码。")
    b = req["body"]
    kind = str(b.get("kind") or "factory").strip().lower()
    if kind not in KINDS:
        raise ApiError(400, "蓝图类型只能是 工厂 / 戴森球 / 机甲。")
    equivalent = _equivalent_input(b, kind)
    file_name = str(b.get("file_name") or "")
    if kind != "dyson_sphere":
        file_name = file_name[:200]
    elif len(file_name) > DYSON_TITLE_LIMIT:
        raise ApiError(400, f"戴森球文件名最多 {DYSON_TITLE_LIMIT} 个字。")
    if kind == "mecha":
        b64 = b.get("content_base64")
        if not isinstance(b64, str) or not b64.strip():
            raise ApiError(400, "机甲蓝图要传 .mecha 文件（不能贴蓝图码）。")
        try:
            payload = base64.b64decode(b64.strip(), validate=True)
        except Exception as exc:
            raise ApiError(400, "机甲蓝图文件内容读不出来。") from exc
        try:
            meta = inspect_mecha_bytes(payload, file_name)
        except BlueprintTextError as exc:
            raise ApiError(400, str(exc))
        default_title = Path(file_name).stem or "未命名机甲蓝图"
        default_desc = ""
        size_bytes = len(payload)
    else:
        text = b.get("text")
        if not text and b.get("content_base64"):
            try:
                text = base64.b64decode(b["content_base64"].strip(), validate=True).decode("utf-8-sig")
            except Exception as exc:
                raise ApiError(400, "蓝图文件读不出来（要 UTF-8 文本）。") from exc
        if not isinstance(text, str) or not text.strip():
            raise ApiError(400, "蓝图内容是空的。上传 .txt 或者把蓝图码贴进来。")
        try:
            meta = (inspect_dyson_text(text) if kind == "dyson_sphere"
                    else inspect_blueprint_text(text))
        except BlueprintTextError as exc:
            raise ApiError(400, str(exc))
        payload = meta["text"].encode("utf-8")
        default_title = (meta["short_desc"] or Path(file_name).stem
                         or ("未命名戴森球蓝图" if kind == "dyson_sphere" else "未命名蓝图"))
        default_desc = meta["long_desc"] or ""
        size_bytes = len(payload)

    fp = meta["fingerprint"]
    existing = app.store.find_by_fingerprint(fp)
    if existing:
        if existing["status"] != "published" and not permissions.can_edit_blueprint(u, existing):
            raise ApiError(409, "已有相同蓝图，请联系管理员。")
        raise ApiError(409,
                       f"这张蓝图已经在库里了，作者是「{existing['author_name']}」。如果这图是你原创的，找管理员认领。",
                       {"duplicate": True, "blueprint_id": existing["id"],
                        "existing": {"id": existing["id"], "title": existing["title"],
                                     "author_name": existing["author_name"]}})

    title = str(b.get("title") or default_title).strip() or "未命名蓝图"
    if kind != "dyson_sphere":
        title = title[:100]
    elif len(title) > DYSON_TITLE_LIMIT:
        raise ApiError(400, f"戴森球标题最多 {DYSON_TITLE_LIMIT} 个字。")
    desc = str(b.get("description") or default_desc or "").strip()[:4000]
    category = str(b.get("category") or "未分类").strip()[:20] or "未分类"
    tags = str(b.get("tags") or "").strip()[:200]
    author_name = (u.get("display_name") or u["username"]).strip()[:40] or "佚名"
    price = _integer(b.get("price", 1), "价格要是一个整数积分。")
    max_price = economy.max_price_for(int(u.get("author_exp") or 0))
    if permissions.is_admin(u):
        max_price = max(max_price, 100)
    if price < 0 or price > max_price:
        raise ApiError(400, f"当前作者等级最多能把价格设成 {max_price} 积分。")
    inputs_json = "[]"
    outputs_json = "[]"
    is_nonmanufacturing = "非制造型蓝图" in {t.strip() for t in tags.replace("，", ",").split(",")}
    if kind == "factory" and not is_nonmanufacturing:
        if "outputs" in b:
            outs = _clean_outputs(b.get("outputs"))
            final_product = outs[0]["product"]
            per_minute = outs[0]["per_minute"]
            outputs_json = json.dumps(outs, ensure_ascii=False)
        else:
            # 兼容旧客户端：只传 final_product / per_minute，也转成产物列表保存。
            raw_product = b.get("final_product")
            if raw_product is not None and not str(raw_product).strip():
                raise ApiError(400, "请填写最终产物。")
            final_product = (str(raw_product or "").strip()[:30]
                             or infer_final_product(title, desc, meta.get("long_desc") or "", kind))
            if "per_minute" in b:
                per_minute = _positive_rate(b.get("per_minute"), "每分钟产量")
            else:
                per_minute = 0.0
            if final_product and final_product != "未分类" and per_minute > 0:
                outputs_json = json.dumps([{"product": final_product, "per_minute": per_minute}],
                                          ensure_ascii=False)
        inputs_json = json.dumps(_clean_inputs(b.get("inputs")), ensure_ascii=False)
    else:
        # 戴森球 / 机甲蓝图不填最终产物、不填产量、也没有输入物料。
        final_product = ""
        per_minute = 0.0
        inputs_json = "[]"
        outputs_json = "[]"

    data = {
        **equivalent,
        "fingerprint": fp, "title": title, "author_name": author_name,
        "author_id": u["id"], "uploader_id": u["id"], "description": desc,
        "category": category, "tags": tags,
        "file_name": file_name,
        "game_version": meta["game_version"], "data_version": meta["data_version"],
        "header_version": meta["header_version"], "buildings": meta["buildings"],
        "bounds": meta["bounds"], "size_bytes": size_bytes,
        "original_author": meta["declared_author"], "kind": kind, "status": "published",
        "price": price, "final_product": final_product, "per_minute": per_minute,
        "inputs_json": inputs_json, "outputs_json": outputs_json,
    }
    try:
        ensure_original(app.upload_dir, fp, kind, payload)
    except OSError as exc:
        raise ApiError(500, "原件保存失败，请检查磁盘空间、权限和同名文件。") from exc
    try:
        bid = app.store.insert_blueprint(data)
    except StoreError:
        # 并发撞车：返回已经存在的那张
        ex = app.store.find_by_fingerprint(fp)
        if not ex:
            raise
        if ex["status"] != "published" and not permissions.can_edit_blueprint(u, ex):
            raise ApiError(409, "已有相同蓝图，请联系管理员。")
        raise ApiError(409, "这张蓝图已经在库里了。",
                       {"duplicate": True, "blueprint_id": ex["id"]})
    app.store.audit(u["id"], "upload", f"bp={bid} fp={fp}")
    return {"blueprint": app.store.get_blueprint(bid, u["id"])}


@route("POST", r"/api/blueprints/(?P<id>\d+)/rating")
def api_rate(app: App, req: dict, id: str):
    u = _require_user(req)
    stars = _integer(req["body"].get("stars"), "星星要给 0~5 的整数。")
    try:
        bp = app.store.rate(u["id"], int(id), stars)
    except StoreError as exc:
        raise ApiError(400, str(exc))
    return {"blueprint": bp}


@route("DELETE", r"/api/blueprints/(?P<id>\d+)/rating")
def api_rate_clear(app: App, req: dict, id: str):
    u = _require_user(req)
    try:
        bp = app.store.clear_rating(u["id"], int(id))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"blueprint": bp}


def _read_original(app: App, bp: dict) -> bytes:
    try:
        return read_original(app.upload_dir, bp)
    except OSError as exc:
        raise ApiError(500, "蓝图原件无法读取或校验失败，请联系管理员。") from exc


@route("POST", r"/api/blueprints/(?P<id>\d+)/subscribe")
def api_subscribe(app: App, req: dict, id: str):
    u = _require_user(req)
    bid = int(id)
    cur = app.store.is_subscribed(u["id"], bid)
    on = req["body"].get("on")
    if on is None:
        on = not cur
    else:
        on = _flag(on)
    if on and not cur:
        bp = app.store.get_blueprint(bid, u["id"])
        if not bp or bp["status"] != "published":
            raise ApiError(400, "找不到可订阅的蓝图。")
        _read_original(app, bp)
    try:
        app.store.set_subscription(u["id"], bid, bool(on), charge=True)
    except InsufficientPoints as exc:
        raise ApiError(402, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(400, str(exc))
    out = {}
    if app.local_enabled:
        try:
            rep = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
            out["sync"] = {k: rep.get(k) for k in
                           ("installed", "unchanged", "total", "errors", "missing_source",
                            "blueprint_dir", "removed", "preserved")}
        except Exception as exc:
            app.log_error("sync after subscribe failed")
            out["sync_error"] = str(exc)
    bp = app.store.get_blueprint(bid, u["id"])
    # 允许退订已下架内容，但不能通过退订接口读到不可见详情。
    if bp and bp["status"] != "published" and not permissions.can_edit_blueprint(u, bp):
        bp = {"id": bid, "subscribed": False, "status": "hidden"}
    out["blueprint"] = bp
    return out


@route("POST", r"/api/reports")
def api_report_create(app: App, req: dict):
    u = _require_user(req)
    b = req["body"]
    bid = _integer(b.get("blueprint_id"), "要举报哪张蓝图？")
    reason = str(b.get("reason") or "").strip()
    if not reason:
        raise ApiError(400, "举报理由不能空。")
    try:
        rep = app.store.create_report(u, bid, reason, str(b.get("detail") or ""))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "report", f"bp={bid} report={rep.get('id')}")
    return {"report": rep}


@route("GET", r"/api/admin/reports")
def api_admin_reports(app: App, req: dict):
    _require_admin(req)
    status = (req["args"].get("status") or ["open"])[0]
    if status not in ("open", "resolved", "dismissed", "all"):
        status = "open"
    return {"reports": app.store.list_reports(status),
            "open": len(app.store.list_reports("open"))}


@route("POST", r"/api/admin/reports/(?P<id>\d+)/close")
def api_admin_report_close(app: App, req: dict, id: str):
    u = _require_admin(req)
    status = str(req["body"].get("status") or "resolved")
    try:
        rep = app.store.close_report(int(id), u["id"], status)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "report_close", f"report={id} {status}")
    return {"report": rep}


@route("GET", r"/api/my/feedback")
def api_my_feedback(app: App, req: dict):
    u = _require_user(req)
    return app.store.list_feedback_for_user(u["id"])


@route("POST", r"/api/reports/(?P<id>\d+)/new-version")
def api_report_new_version(app: App, req: dict, id: str):
    u = _require_user(req)
    new_id = _integer(req["body"].get("new_blueprint_id"), "要指定新版本蓝图。")
    # 旧客户端不传此字段。显式 null 表示创建草稿时还没有关联版本。
    condition = {}
    if "expected_new_blueprint_id" in req["body"]:
        expected = req["body"]["expected_new_blueprint_id"]
        if expected is not None and (type(expected) is not int or expected <= 0):
            raise ApiError(400, "原关联版本应为正整数或空值。")
        condition["expected_new_blueprint_id"] = expected
    try:
        rep = app.store.set_report_new_version(int(id), new_id, u, **condition)
    except VersionConflict as exc:
        raise ApiError(409, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "report_new_version", f"report={id} new={new_id}")
    return {"report": rep, "message": "新版本上传好了，举报者会收到提示。"}


@route("POST", r"/api/reports/(?P<id>\d+)/arbitration")
def api_report_arbitration(app: App, req: dict, id: str):
    uid = _personal_writer(req)
    try:
        case = app.store.create_arbitration(_integer(id, "举报编号无效。"), req["user"],
                                             str(req["body"].get("appeal_text") or ""))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(uid, "arbitration_open", f"report={id} case={case.get('id')}")
    return {"case": case}


@route("GET", r"/api/arbitration")
def api_arbitration_list(app: App, req: dict):
    viewer = (req.get("user") or {}).get("id")
    return {"cases": app.store.list_arbitration_cases(viewer_id=viewer)}


def _discussion_id(value) -> int:
    number = _integer(value, "讨论编号无效。")
    if number < 1:
        raise ApiError(400, "讨论编号无效。")
    return number


@route("POST", r"/api/arbitration/(?P<id>\d+)/vote")
def api_arbitration_vote(app: App, req: dict, id: str):
    uid = _personal_writer(req)
    body = req["body"]
    vote = _integer(body.get("vote"), "vote 要是 1 或 -1。")
    comment = body.get("comment")
    if comment is None:  # 旧客户端允许空理由传 null。
        comment = ""
    if (not isinstance(comment, str) or len(comment) > 500 or "\x00" in comment
            or any("\ud800" <= ch <= "\udfff" for ch in comment)):
        raise ApiError(400, "投票理由最多填写 500 个有效字符。")
    expected = body.get("expected_revision")
    if "expected_revision" in body and (type(expected) is not int or not 0 <= expected < 2**63):
        raise ApiError(400, "投票版本无效。")
    try:
        case = app.store.vote_arbitration(_discussion_id(id), req["user"], vote, comment.strip(),
                                          expected_revision=expected)
    except VersionConflict as exc:
        raise ApiError(409, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(uid, "arbitration_vote", f"case={id} vote={vote}")
    return {"case": case}


def _discussion_before(req: dict):
    args = req.get("args") or {}
    before = _int_arg(args, "before")
    if "before" in args and (before is None or before < 1):
        raise ApiError(400, "讨论分页编号无效。")
    return before


@route("GET", r"/api/arbitration/(?P<id>\d+)/comments")
def api_arbitration_comments(app: App, req: dict, id: str):
    viewer = (req.get("user") or {}).get("id")
    try:
        return app.store.list_arbitration_comments(_discussion_id(id),
                                                   _discussion_before(req), viewer_id=viewer)
    except StoreError as exc:
        raise ApiError(404, str(exc)) from exc


@route("POST", r"/api/arbitration/(?P<id>\d+)/comments")
def api_arbitration_comment(app: App, req: dict, id: str):
    uid = _personal_writer(req)
    body = req["body"]
    try:
        result = app.store.comment_arbitration(_discussion_id(id), uid,
                                               body.get("text"), body.get("request_id"))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    if result["created"]:
        app.store.audit(uid, "arbitration_comment", f"case={id} comment={result['id']}")
    return result


@route("GET", r"/api/arbitration/avatars")
def api_arbitration_avatars(app: App, req: dict):
    # 仅按当前页批量取公开头像，避免在每一条发言和每张票上重复传图。
    values = req["args"].get("users") or []
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,19}(?:,[0-9]{1,19}){0,19}", values[0]):
        raise ApiError(400, "请指定 1～20 个用户编号。")
    ids = list(dict.fromkeys(_integer(n, "用户编号无效。") for n in values[0].split(",")))
    if 0 in ids:
        raise ApiError(400, "用户编号无效。")
    return {"avatars": discussion.avatars(app.store, ids)}


def _discussion_target(body: dict) -> tuple[str, int, int]:
    kind = body.get("kind")
    target = body.get("target_id")
    revision = body.get("revision")
    if kind not in ("comment", "vote") or any(
            type(n) is not int or not 0 < n < 2**63 for n in (target, revision)):
        raise ApiError(400, "请指定发言类型、编号和版本。")
    return kind, target, revision


@route("POST", r"/api/arbitration/(?P<id>\d+)/delete")
def api_discussion_delete(app: App, req: dict, id: str):
    uid = _personal_writer(req)
    kind, target, revision = _discussion_target(req["body"])
    try:
        result = discussion.delete(app.store, uid, _discussion_id(id), kind, target, revision)
    except VersionConflict as exc:
        raise ApiError(409, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(uid, "discussion_delete", f"case={id} {kind}={target} revision={revision}")
    return result


@route("POST", r"/api/arbitration/(?P<id>\d+)/report")
def api_discussion_report(app: App, req: dict, id: str):
    uid = _personal_writer(req)
    kind, target, revision = _discussion_target(req["body"])
    try:
        result = discussion.report(app.store, uid, _discussion_id(id), kind, target, revision,
                                   req["body"].get("reason"))
    except VersionConflict as exc:
        raise ApiError(409, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    if result["created"]:
        app.store.audit(uid, "discussion_report", f"case={id} report={result['id']}")
    return result


@route("GET", r"/api/arbitration/blocks")
def api_discussion_blocks(app: App, req: dict):
    return discussion.blocks(app.store, _require_user(req)["id"])


@route("POST", r"/api/arbitration/blocks")
def api_discussion_block(app: App, req: dict):
    uid = _personal_writer(req)
    target = req["body"].get("target_id")
    blocked = req["body"].get("blocked")
    if type(target) is not int or not 0 < target < 2**63 or type(blocked) is not bool:
        raise ApiError(400, "请指定用户编号和是否加入黑名单。")
    return discussion.set_block(app.store, uid, target, blocked)


@route("GET", r"/api/admin/discussion-reports")
def api_admin_discussion_reports(app: App, req: dict):
    uid = _require_admin(req)["id"]
    return discussion.reports(app.store, uid, _discussion_before(req))


@route("POST", r"/api/admin/discussion-reports/(?P<id>\d+)/resolve")
def api_admin_discussion_resolve(app: App, req: dict, id: str):
    _require_admin(req)
    uid = _personal_writer(req)
    status = req["body"].get("status")
    if status not in ("resolved", "dismissed"):
        raise ApiError(400, "请选择处理或驳回。")
    try:
        result = discussion.resolve(app.store, uid, _discussion_id(id), status)
    except VersionConflict as exc:
        raise ApiError(409, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(uid, "discussion_resolve", f"report={id} {status}")
    return result


@route("POST", r"/api/admin/arbitration/(?P<id>\d+)/settle")
def api_admin_settle_arbitration(app: App, req: dict, id: str):
    _require_admin(req)
    uid = _personal_writer(req)
    try:
        case = app.store.admin_close_arbitration(_discussion_id(id), viewer_id=uid)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(uid, "arbitration_admin_settle", f"case={id}")
    return {"case": case}


@route("GET", r"/api/blueprints/(?P<id>\d+)/download")
def api_download(app: App, req: dict, id: str):
    u = _require_user(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if bp["status"] != "published" and not _is_admin(req["user"]):
        raise ApiError(404, "这张蓝图已经下架了。")
    data = _read_original(app, bp)
    try:
        app.store.use_blueprint(u["id"], int(id))
    except InsufficientPoints as exc:
        raise ApiError(402, str(exc)) from exc
    except StoreError as exc:
        raise ApiError(404, str(exc)) from exc
    kind = bp.get("kind") or "factory"
    name = sync.safe_file_name(f"{bp['author_name']} - {bp['title']}", 90) + KIND_EXT.get(kind, ".txt")
    req["_raw_file"] = (data, name)
    return None


@route("GET", r"/api/me/subscriptions")
def api_my_subscriptions(app: App, req: dict):
    u = _require_user(req)
    return {"items": app.store.list_subscribed(u["id"])}


@route("GET", r"/api/me/uploads")
def api_my_uploads(app: App, req: dict):
    u = _require_user(req)
    a = req["args"]
    page = _int_arg(a, "page", 1)
    page_size = _int_arg(a, "page_size", 20)
    kind = (a.get("kind") or [""])[0].strip().lower()
    if kind and kind not in KINDS:
        kind = ""
    r = app.store.list_blueprints(owner_id=u["id"], include_hidden=True,
                                  page=page, page_size=page_size, viewer_id=u["id"],
                                  q=(a.get("q") or [""])[0].strip(),
                                  sort=(a.get("sort") or ["composite"])[0],
                                  category_path=(a.get("category_path") or [""])[0].strip(),
                                  version_family=(a.get("version_family") or [""])[0].strip(),
                                  tag=(a.get("tag") or [""])[0].strip(),
                                  without_tag=(a.get("without_tag") or [""])[0].strip(),
                                  product=(a.get("product") or [""])[0].strip(),
                                  dyson_equivalent=_equivalent_query(a),
                                  kind=kind)
    pv = app.store.get_previews([x["id"] for x in r["items"]])
    for it in r["items"]:
        it["preview"] = pv.get(it["id"], "")
    return {"items": r["items"], "total": r["total"], "page": r["page"],
            "page_size": r["page_size"]}


# --------------------------------------------------------------------------- #
# 管理员
# --------------------------------------------------------------------------- #

@route("GET", r"/api/admin/invites")
def api_admin_invites(app: App, req: dict):
    _require_admin(req)
    return {"invites": app.store.list_invites()}


@route("POST", r"/api/admin/invites")
def api_admin_invite_create(app: App, req: dict):
    u = _require_admin(req)
    b = req["body"]
    note = str(b.get("note", "")).strip()[:60]
    days = b.get("expires_days")
    expires_at = None
    if days:
        days = _integer(days, "有效期要写天数。")
        expires_at = int(time.time()) + days * 86400
        if days < 0 or expires_at >= 2**63:
            raise ApiError(400, "有效期天数超出范围。")
    code = _new_invite_code(app.store)
    app.store.create_invite(code, u["id"], note, expires_at)
    app.store.audit(u["id"], "invite", "created")
    return {"code": code, "note": note, "expires_at": expires_at}


@route("DELETE", r"/api/admin/invites/(?P<code>[A-Za-z0-9\-]+)")
def api_admin_invite_revoke(app: App, req: dict, code: str):
    _require_admin(req)
    ok = app.store.revoke_invite(code)
    if not ok:
        raise ApiError(400, "只能删没用过的邀请码。")
    return {"ok": True}


@route("GET", r"/api/admin/users")
def api_admin_users(app: App, req: dict):
    _require_admin(req)
    return {"users": app.store.list_users()}


@route("POST", r"/api/admin/users/(?P<id>\d+)/upload")
def api_admin_user_upload(app: App, req: dict, id: str):
    u = _require_admin(req)
    target = app.store.get_user(int(id))
    if not target:
        raise ApiError(404, "没有这个用户。")
    if not permissions.is_top(u) and permissions.is_top(target):
        raise ApiError(403, "只有天尊本人能改最高权限账号。")
    on = _flag(req["body"].get("can_upload"))
    app.store.set_upload_permission(int(id), on)
    app.store.audit(u["id"], "set_upload", f"uid={id} on={on}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/users")
def api_admin_user_create(app: App, req: dict):
    u = _require_admin(req)
    b = req["body"]
    username = str(b.get("username", "")).strip()
    password = b.get("password", "")
    if not isinstance(password, str):
        raise ApiError(400, "密码须为文本。")
    if not USERNAME_RE.match(username):
        raise ApiError(400, "用户名要 2~24 个字，只能用中文、字母、数字、_ 和 -。")
    if len(password) < 6:
        raise ApiError(400, "密码至少 6 位。")
    try:
        uid = app.store.create_user(username, auth.hash_password(password), b.get("display_name", ""),
                                    can_upload=int(_flag(b.get("can_upload", False))),
                                    level=5)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "admin_create_user", f"uid={uid} name={username}")
    return {"user": public_user(app.store.get_user(uid))}


@route("POST", r"/api/admin/users/(?P<id>\d+)/edit")
def api_admin_user_edit(app: App, req: dict, id: str):
    u = _require_admin(req)
    target = app.store.get_user(int(id))
    if not target:
        raise ApiError(404, "没有这个用户。")
    if not permissions.is_top(u) and permissions.level_of(target) <= 1:
        raise ApiError(403, "这是最高权限账号，只有天尊本人能改。")
    b = req["body"]
    fields: dict = {}
    if "display_name" in b:
        fields["display_name"] = b["display_name"]
    if "can_upload" in b:
        fields["can_upload"] = int(_flag(b["can_upload"]))
    try:
        if b.get("password"):
            pwd = b["password"]
            if not isinstance(pwd, str) or len(pwd) < 6:
                raise ApiError(400, "密码至少 6 位。")
            app.store.set_password_hash(int(id), auth.hash_password(pwd), keep_token="", profile=fields)
        elif fields:
            app.store.update_user(int(id), **fields)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "admin_edit_user", f"uid={id}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/users/(?P<id>\d+)/level")
def api_admin_user_level(app: App, req: dict, id: str):
    u = _require_admin(req)
    if not permissions.is_top(u):
        raise ApiError(403, "只有天尊能改别人的权限等级。")
    target = app.store.get_user(int(id))
    if not target:
        raise ApiError(404, "没有这个用户。")
    level = _integer(req["body"].get("level"), "等级要是 1~6 的整数。")
    if level not in permissions.DEFAULT_LEVEL_NAMES:
        raise ApiError(400, "等级要是 1~6。")
    if int(target["id"]) == int(u["id"]):
        raise ApiError(400, "不能改自己的等级（天尊是最高）。")
    if level == 1 or permissions.level_of(target) == 1:
        raise ApiError(400, "不能再设置第二个天尊。")
    app.store.update_user(int(id), level=level)
    app.store.audit(u["id"], "set_level", f"uid={id} level={level}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/level-names")
def api_admin_level_names(app: App, req: dict):
    u = _require_user(req)
    if not permissions.is_top(u):
        raise ApiError(403, "只有天尊能改权限等级的名称。")
    names = req["body"].get("names") or {}
    if not isinstance(names, dict):
        raise ApiError(400, "等级名称格式不对。")
    got = permissions.set_level_names(app.store, names)
    app.store.audit(u["id"], "set_level_names", json.dumps(got, ensure_ascii=False))
    return {"levels": [{"level": k, "name": got[k]} for k in sorted(got)]}


@route("POST", r"/api/admin/users/(?P<id>\d+)/points")
def api_admin_user_points(app: App, req: dict, id: str):
    u = _require_admin(req)
    target = app.store.get_user(int(id))
    if not target:
        raise ApiError(404, "没有这个用户。")
    delta = _integer(req["body"].get("delta"), "delta 要整数。")
    reason = str(req["body"].get("reason") or "管理员调整")[:80]
    try:
        app.store.add_points(int(id), delta, reason)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "admin_points", f"uid={id} delta={delta}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/users/(?P<id>\d+)/sponsor")
def api_admin_user_sponsor(app: App, req: dict, id: str):
    u = _require_admin(req)
    if not app.store.get_user(int(id)):
        raise ApiError(404, "没有这个用户。")
    on = _flag(req["body"].get("on", True))
    try:
        app.store.set_sponsor(int(id), on)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "admin_sponsor", f"uid={id} on={int(on)}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/blueprints/(?P<id>\d+)/author")
def api_admin_author(app: App, req: dict, id: str):
    u = _require_admin(req)
    name = str(req["body"].get("author_name", "")).strip()[:40]
    if not name:
        raise ApiError(400, "作者名不能空。")
    bp = app.store.get_blueprint(int(id))
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    app.store.update_blueprint(int(id), author_name=name)
    app.store.audit(u["id"], "set_author", f"bp={id} name={name}")
    return {"blueprint": app.store.get_blueprint(int(id), u["id"])}


@route("POST", r"/api/admin/blueprints/(?P<id>\d+)/edit")
def api_admin_blueprint_edit(app: App, req: dict, id: str):
    u = _require_admin(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    b = req["body"]
    fields = _equivalent_input(b, bp["kind"])
    if "title" in b:
        title = str(b.get("title") or "").strip()
        limit = DYSON_TITLE_LIMIT if bp["kind"] == "dyson_sphere" else 200
        if not title or len(title) > limit:
            raise ApiError(400, f"标题要 1~{limit} 个字。")
        fields["title"] = title
    if "description" in b:
        fields["description"] = str(b.get("description") or "")[:8000]
    if "category_path" in b:
        cp = str(b.get("category_path") or "").strip()[:200]
        fields["category_path"] = cp
        fields["category"] = cp.split("/")[0] if cp else "未分类"
    if "tags" in b:
        fields["tags"] = str(b.get("tags") or "").strip()[:200]
    if "author_name" in b:
        name = str(b.get("author_name") or "").strip()[:40]
        if not name:
            raise ApiError(400, "作者名不能空。")
        fields["author_name"] = name
    if "kind" in b:
        k = str(b.get("kind") or "").strip().lower()
        if k not in KINDS:
            raise ApiError(400, "类型只能是工厂 / 戴森球 / 机甲。")
        if k != bp["kind"]:
            raise ApiError(400, "蓝图类型由原文件决定，更换类型请重新投稿。")
    if "status" in b:
        st = str(b.get("status") or "")
        if st not in ("published", "hidden"):
            raise ApiError(400, "状态只能是 published 或 hidden。")
        fields["status"] = st
    app.store.update_blueprint(int(id), **fields)
    app.store.audit(u["id"], "edit_blueprint", f"bp={id}")
    return {"blueprint": app.store.get_blueprint(int(id), u["id"])}


@route("POST", r"/api/admin/blueprints/(?P<id>\d+)/status")
def api_admin_status(app: App, req: dict, id: str):
    u = _require_admin(req)
    status = str(req["body"].get("status", ""))
    if status not in ("published", "hidden"):
        raise ApiError(400, "状态只能是 published 或 hidden。")
    bp = app.store.get_blueprint(int(id))
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    app.store.update_blueprint(int(id), status=status)
    app.store.audit(u["id"], "set_status", f"bp={id} {status}")
    return {"blueprint": app.store.get_blueprint(int(id), u["id"])}


# --------------------------------------------------------------------------- #
# 本机功能
# --------------------------------------------------------------------------- #

def _local_guard(app: App):
    if not app.local_enabled:
        raise ApiError(404, "本机功能未开启，请在本机使用桌面版。")


@route("GET", r"/api/local/status")
def api_local_status(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    st = sync.sync_status(app.data_dir, u["id"])
    cfg = load_local_config(app.data_dir)
    undo_rec = load_undo_record(app.data_dir)
    return {
        "enabled": True,
        "location": st["location"],
        "game_running": paths.is_game_running(),
        "last_sync_at": st.get("last_sync_at"),
        "items": st.get("items") or [],
        "auto_sync": app.auto_sync,
        "sync_interval": app.sync_interval,
        "game_dir_setting": cfg.get("game_dir", ""),
        "manual_blueprint_dir": cfg.get("manual_blueprint_dir", ""),
        "last_sync": st.get("last_sync"),
        "undo_migration": view_undo(undo_rec),
    }


def view_undo(rec: dict | None, *, error: str = "") -> dict | None:
    if not rec:
        return None
    return {
        "old_docs_root": rec.get("old_docs_root") or "",
        "new_docs_root": rec.get("new_docs_root") or "",
        "recorded_at": rec.get("recorded_at"),
        "error": error,
    }


@route("POST", r"/api/local/settings")
def api_local_settings(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    b = req["body"]
    changes = {}
    if "game_dir" in b:
        game = str(b.get("game_dir") or "").strip()
        if "\x00" in game:
            raise ApiError(400, "游戏目录含无效字符。")
        changes["game_dir"] = game
    if "manual_blueprint_dir" in b:
        v = str(b.get("manual_blueprint_dir") or "").strip()
        if v and ("\x00" in v or not Path(v).is_dir()):
            raise ApiError(400, f"这个目录不存在：{v}")
        changes["manual_blueprint_dir"] = v
    try:
        sync.update_local_settings(app.data_dir, **changes)
    except (ValueError, OSError) as exc:
        raise ApiError(400, f"本机设置未保存，请检查原配置和目录权限。{exc}") from exc
    app.store.audit(u["id"], "local_settings", ",".join(changes))
    return {"location": sync.get_locations(app.data_dir)}


@route("POST", r"/api/local/sync")
def api_local_sync(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    try:
        return sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
    except OSError as exc:
        raise ApiError(400, str(exc)) from exc


@route("POST", r"/api/local/migrate")
def api_local_migrate(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    b = req["body"]
    new_root = str(b.get("new_docs_root") or "").strip()
    if not new_root or "\x00" in new_root:
        raise ApiError(400, "请提供有效的新位置。")
    loc = sync.get_locations(app.data_dir)
    game_dir = b.get("game_dir") or loc.get("game_detected") or ""
    if not isinstance(game_dir, str) or not game_dir or "\x00" in game_dir or not Path(game_dir).is_dir():
        raise ApiError(400, "没找到戴森球计划的游戏目录。先在设置里选一下游戏目录。")
    try:
        report = migrate_with_undo(
            game_dir, new_root, app.data_dir,
            ignore_running_game=_flag(b.get("ignore_running_game", False)))
    except MigrationError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "migrate", "completed")
    out = report.__dict__.copy()
    out["location"] = sync.get_locations(app.data_dir)
    try:
        out["sync"] = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
    except Exception as exc:
        app.log_error("sync after migrate failed")
        out["sync_error"] = str(exc) or "本机同步未完成。"
    return out


@route("POST", r"/api/local/migrate/undo")
def api_local_migrate_undo(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    loc = sync.get_locations(app.data_dir)
    game_dir = loc.get("game_dir") or loc.get("game_detected") or ""
    if not game_dir:
        raise ApiError(400, "没找到游戏目录，没法撤销。")
    try:
        res = undo_last_migration(
            game_dir, app.data_dir,
            ignore_running_game=_flag(req["body"].get("ignore_running_game", False)))
    except MigrationError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "undo_migrate", "completed")
    out = {
        "ok": True,
        "restored_docs_root": res.get("restored_docs_root"),
        "restored_blueprint_dir": res.get("restored_blueprint_dir"),
        "path_backup": res.get("path_backup", ""),
        "location": sync.get_locations(app.data_dir),
    }
    try:
        out["sync"] = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
    except Exception as exc:
        app.log_error("sync after migration undo failed")
        out["sync_error"] = str(exc) or "本机同步未完成。"
    return out


# --------------------------------------------------------------------------- #
# 请求处理
# --------------------------------------------------------------------------- #

def _reject_constant(value):
    raise ValueError("JSON 不支持非有限数值。")


class Handler(BaseHTTPRequestHandler):
    server_version = "DSPM/" + __version__

    # 不把邀请码、查询串、单张蓝图或账号编号写入访问日志和异常上下文。
    def _log_path(self):
        path = getattr(self, "path", "").partition("?")[0]
        if path.startswith("/api/admin/invites/"):
            return "/api/admin/invites/:code"
        if not any(rx.fullmatch(path) for _, rx, _ in ROUTES):
            return "/" if path == "/" else "<other>"
        return re.sub(r"/[0-9]+(?=/|$)", "/:id", path)

    def log_error(self, fmt, *args):
        # 基类会包含未经筛选的请求行。
        self.log_message("HTTP 请求处理失败")

    def log_request(self, code="-", size="-"):
        method = self.command if self.command in {"GET", "POST", "PUT", "DELETE"} else "-"
        self.log_message("%s %s %s %s", method, self._log_path(), code, size)

    def log_message(self, fmt, *args):  # noqa: A003
        try:
            with (self.server.app.data_dir / "logs" / "server.log").open("a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {fmt % args}\n")
        except Exception:
            pass

    # -- helpers

    def _send(self, status: int, body: bytes, ctype: str, extra_headers: list | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, status: int, obj, extra_headers: list | None = None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra_headers)

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        if raw:
            c = cookies.SimpleCookie()
            try:
                c.load(raw)
                if "sid" in c and not c["sid"].value.startswith(auth.REMOTE_SESSION_PREFIX):
                    return c["sid"].value
            except Exception:
                pass
        return ""

    def _session_key(self) -> str:
        if not self.server.remote:
            return self._cookie_token()
        values = self.headers.get_all("Authorization", [])
        if not values:
            return ""
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", values[0])
        if len(values) != 1 or not match:
            raise ApiError(401, "请重新登录远程服务器。")
        return auth.remote_session_key(match[1])

    def _read_body(self) -> dict:
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) > 1:
            raise ApiError(400, "不支持这种请求体长度声明。")
        length = lengths[0] if lengths else "0"
        if not re.fullmatch("[0-9]{1,19}", length):
            raise ApiError(400, "请求体长度无效。")
        n = int(length)
        if n > MAX_BODY:
            raise ApiError(413, "上传的东西太大了（上限 24MB）。")
        if not n:
            return {}
        if self.headers.get_content_type() != "application/json":
            raise ApiError(415, "请求体需要使用 application/json。")
        raw = self.rfile.read(n)
        if len(raw) != n:
            raise ApiError(400, "请求体传输不完整。")
        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (ValueError, RecursionError) as exc:
            raise ApiError(400, "请求体不是有效 JSON。") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "请求体得是 JSON 对象。")
        return data

    def _check_api_request(self, path: str) -> None:
        # 显式区分两套协议。远程模式只收桌面 API 请求，凭据不使用 Cookie。
        remote = getattr(self.server, "remote", False)
        if self.headers.get_all("X-DSPM-Remote", []) != (["1"] if remote else []):
            raise ApiError(403, "服务器与客户端的连接模式不匹配。")
        if remote:
            if "Cookie" in self.headers or "X-DSPM-Desktop" in self.headers:
                raise ApiError(403, "远程服务不接受本机凭据。")
            if path == "/api/setup" or path.startswith(("/api/local/", "/api/update/")):
                raise ApiError(403, "远程模式不提供本机操作。")
        # 桌面模式的令牌只在内存里。即使知道本机端口也不能直接调用桌面端接口。
        expected = self.server.desktop_token
        if expected:
            token = self.headers.get("X-DSPM-Desktop", "")
            if not token.isascii() or not secrets.compare_digest(token, expected):
                raise ApiError(403, "请从当前桌面窗口操作。")

        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not hosts[0]:
            raise ApiError(400, "缺少有效的本机服务地址。")
        host = hosts[0].lower()
        if self.server.loopback:
            ip, port = self.server.server_address[:2]
            allowed = {f"{ip}:{port}", f"localhost:{port}"}
            if port == 80:
                allowed.update((ip, "localhost"))
            if host not in allowed or not ipaddress.ip_address(self.client_address[0]).is_loopback:
                raise ApiError(403, "本机服务地址不匹配。")
        elif path in ("/api/setup", "/api/update/check", "/api/update/announced"):
            raise ApiError(403, "此操作只能通过本机服务执行。")

        # 保留老客户端无浏览器头的调用。浏览器提供来源时一律核对，包含会结算积分的下载。
        site = self.headers.get("Sec-Fetch-Site")
        if site and site not in ("same-origin", "none"):
            raise ApiError(403, "不允许跨站访问。")
        for header in ("Origin", "Referer"):
            for source in self.headers.get_all(header, []):
                try:
                    url = urllib.parse.urlsplit(source)
                except ValueError as exc:
                    raise ApiError(403, "请求来源无效。") from exc
                schemes = ("http",) if self.server.loopback else ("http", "https")
                if url.scheme not in schemes or url.netloc.lower() != host:
                    raise ApiError(403, "请求来源不匹配。")

    # -- static

    def _serve_static(self, path: str) -> bool:
        if path == "/":
            path = "/index.html"
        rel = path.lstrip("/")
        # 只允许 web 根目录里的直接文件，防止 ../ 之类
        if "/" in rel or "\\" in rel or ".." in rel:
            return False
        f = WEB_DIR / rel
        if not f.is_file() or f.resolve().parent != WEB_DIR.resolve():
            return False
        ctype, _ = mimetypes.guess_type(str(f))
        if not ctype:
            ctype = "application/octet-stream"
        if f.suffix in (".html", ".css", ".js", ".svg"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype)
        return True

    # -- dispatch

    def _dispatch(self, method: str):
        p, _, query = self.path.partition("?")
        if not p.startswith("/"):
            self.send_json(400, {"error": "无效的请求路径。"})
            return

        if method == "GET" and not p.startswith("/api/"):
            if self.server.remote:
                self.send_json(404, {"error": "远程服务只提供桌面 API。"})
                return
            if self.server.app.web_enabled and self._serve_static(p):
                return
            if not self.server.app.web_enabled and p == "/":
                html = ("<!doctype html><meta charset='utf-8'><title>DSP 蓝图库</title>"
                        "<body style='background:#070c16;color:#e6eefb;font-family:Microsoft YaHei;padding:48px'>"
                        "<h1>DSP 蓝图库 · 桌面版</h1>"
                        "<p>这个地址现在只是本地服务接口。界面在桌面程序里。</p>"
                        "<p>开桌面程序：在项目目录运行 <code>python -m dspm.cli desktop</code>，"
                        "或者双击 <code>启动蓝图管理平台.bat</code>。</p>"
                        "<p style='color:#8194b3'>旧的网页版已经退役，要调试可加 --web-ui。</p></body>")
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                return
            self._send(404, "找不到这个页面".encode("utf-8"), "text/plain; charset=utf-8")
            return

        try:
            self._check_api_request(p)
            try:
                args = urllib.parse.parse_qs(query, max_num_fields=128)
            except ValueError as exc:
                raise ApiError(400, "查询参数过多。") from exc
            body = self._read_body() if method in ("POST", "DELETE") else {}
            # 在收到完整内容后重新读取当前会话，避免上传期间已退出或已被撤权。
            token = self._session_key()
            user = self.server.app.store.get_user_by_session(token) if token else None
            req = {"token": token, "user": user, "args": args, "body": body, "headers": self.headers}
            if self.server.remote:
                if not user and p not in ("/api/me", "/api/levels", "/api/login",
                                          "/api/register", "/api/logout"):
                    raise ApiError(401, "请先登录远程服务器。")
                if p.startswith("/api/admin/"):
                    _require_admin(req)
            for m, rx, fn in ROUTES:
                if m != method:
                    continue
                mt = rx.fullmatch(p)
                if not mt:
                    continue
                identifier = mt.groupdict().get("id")
                if identifier is not None and (len(identifier) > 19 or not 0 < int(identifier) < 2**63):
                    raise ApiError(400, "编号超出范围。")
                result = fn(self.server.app, req, **mt.groupdict())
                if req.get("_raw_file") is not None:
                    data, name = req["_raw_file"]
                    quoted = urllib.parse.quote(name)
                    headers = [("Content-Disposition",
                                f"attachment; filename=\"blueprint.txt\"; filename*=UTF-8''{quoted}")]
                    ctype = ("text/plain; charset=utf-8" if name.lower().endswith(".txt")
                             else "application/octet-stream")
                    self._send(200, data, ctype, headers)
                    return
                extra = []
                if self.server.remote:
                    if p == "/api/me":
                        result.update(remote=True, needs_setup=False,
                                      allow_registration=self.server.app.allow_registration)
                elif p in ("/api/login", "/api/register", "/api/setup") and result.get("token"):
                    extra.append(("Set-Cookie",
                                  f"sid={result.pop('token')}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"))
                elif p == "/api/logout":
                    extra.append(("Set-Cookie", "sid=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"))
                self.send_json(200, result, extra)
                return
            raise ApiError(404, "没有这个接口。")
        except ApiError as exc:
            self.send_json(exc.status, {"error": exc.message, **exc.extra})
        except StoreError as exc:
            self.send_json(400, {"error": str(exc)})
        except Exception:  # noqa: BLE001
            self.server.app.log_error(f"{method} {self._log_path()}")
            try:
                self.send_json(500, {"error": "服务器内部出错了，日志里记了。"})
            except Exception:
                pass

    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self):  # noqa: N802
        self._dispatch("DELETE")

    def do_PUT(self):  # noqa: N802
        self._dispatch("PUT")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, app: App, *, desktop_token: str = ""):
        self.app = app
        self.remote = getattr(app, "remote", False)
        if self.remote and (addr[0] != "127.0.0.1" or desktop_token):
            raise ValueError("远程服务只允许在 127.0.0.1 上由 HTTPS 网关转发。")
        self.desktop_token = desktop_token
        super().__init__(addr, Handler)
        self.loopback = ipaddress.ip_address(self.server_address[0]).is_loopback
        if not self.loopback:
            # 不只限制 /local。订阅、后台任务也会写本机游戏目录。
            app.local_enabled = False
            app.auto_sync = False

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(60)
        return conn, address


def create_server(data_dir, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                  local_enabled: bool = True, auto_sync: bool = True,
                  sync_interval: float = 20.0, web_enabled: bool = False, desktop_token: str = "",
                  remote: bool = False, allow_registration: bool = False) -> Server:
    if allow_registration and not remote:
        raise ValueError("--allow-registration 仅用于 --remote。")
    if remote:
        if host not in ("127.0.0.1", "localhost") or desktop_token or web_enabled:
            raise ValueError("远程服务只允许回环监听，不能同时开启本机桌面或网页模式。")
        host = "127.0.0.1"
    app = App(data_dir, local_enabled=local_enabled, auto_sync=auto_sync,
              sync_interval=sync_interval, web_enabled=web_enabled, remote=remote,
              allow_registration=allow_registration)
    if remote and not any(_is_admin(user) for user in app.store.list_users()):
        raise ValueError("远程服务需要已有管理员，请先在服务器运行 init-admin。")
    return Server((host, port), app, desktop_token=desktop_token)


def serve(data_dir, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
          local_enabled: bool = True, auto_sync: bool = True,
          sync_interval: float = 20.0, open_browser: bool = False,
          web_enabled: bool = False, remote: bool = False, allow_registration: bool = False):
    if remote and open_browser:
        raise ValueError("远程模式不支持 --open。")
    srv = create_server(data_dir, host=host, port=port, local_enabled=local_enabled,
                        auto_sync=auto_sync, sync_interval=sync_interval, web_enabled=web_enabled,
                        remote=remote, allow_registration=allow_registration)
    app = srv.app
    app.start_background_sync()
    url = f"http://{host}:{srv.server_address[1]}/"
    print(f"蓝图管理平台起来了：{url}")
    print(f"数据目录：{app.data_dir}")
    if remote:
        print("远程桌面 API 只监听回环地址。跨机器连接请配置 HTTPS 反向代理。")
        print("开放注册。" if allow_registration else "注册已关闭，由管理员创建账号。")
    elif not srv.loopback:
        print("当前监听非回环地址，已关闭本机操作和自动同步。首次使用请先在本机初始化管理员。")
    print("按 Ctrl+C 停。")
    if open_browser:
        try:
            import webbrowser
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n停了。")
    finally:
        app.stop()
        srv.server_close()
