"""HTTP 服务：静态网页 + JSON API。纯标准库 ThreadingHTTPServer。

页面在 dspm/web/，接口都在 /api/ 下面。本机一体化模式下还有 /api/local/*
（找蓝图目录、同步订阅、迁移目录）。以后把 --local 关掉，就能当纯线上服务。
"""

from __future__ import annotations

import base64
import json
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

from . import __version__, auth, economy, paths, permissions, sync
from .authors import expire_unclaimed_authors
from .bpcheck import (
    BlueprintTextError,
    inspect_blueprint_text,
    inspect_dyson_text,
    inspect_mecha_bytes,
)
from .config import DEFAULT_PORT, load_local_config, save_local_config
from .kinds import KINDS, KIND_EXT, kind_label, upload_path
from .migrate import (
    MigrationError,
    load_undo_record,
    migrate_blueprint_dir,
    save_undo_record,
    undo_last_migration,
)
from .store import Store, StoreError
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
            "can_upload": bool(u.get("can_upload")) or lvl <= 2 or bool(u.get("is_author")),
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


def _clean_inputs(raw) -> list[dict]:
    """工厂蓝图的输入物料：[{product, per_minute}, ...]；空行丢掉，数值必须 > 0。"""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ApiError(400, "输入物料要是一个列表。")
    out: list[dict] = []
    seen: set[str] = set()
    for x in raw[:30]:
        if not isinstance(x, dict):
            continue
        name = str(x.get("product") or "").strip()[:30]
        if not name or name in seen:
            continue
        try:
            pm = float(x.get("per_minute") or 0)
        except (TypeError, ValueError):
            raise ApiError(400, "输入数量要填数字。")
        if pm <= 0 or pm != pm or pm == float("inf"):
            raise ApiError(400, "输入数量要大于 0。")
        seen.add(name)
        out.append({"product": name, "per_minute": pm})
    return out


def _clean_outputs(raw) -> list[dict]:
    """工厂的多产物列表：[{product, per_minute}, ...]；至少要有一个，数值 > 0。"""
    if raw in (None, ""):
        raise ApiError(400, "请至少填一个产出物品。")
    if not isinstance(raw, list):
        raise ApiError(400, "产出物品要是一个列表。")
    out: list[dict] = []
    seen: set[str] = set()
    for x in raw[:30]:
        if not isinstance(x, dict):
            continue
        name = str(x.get("product") or "").strip()[:30]
        if not name or name in seen:
            continue
        try:
            pm = float(x.get("per_minute") or 0)
        except (TypeError, ValueError):
            raise ApiError(400, "产出速度要填数字。")
        if pm <= 0 or pm != pm or pm == float("inf"):
            raise ApiError(400, "产出速度要大于 0。")
        seen.add(name)
        out.append({"product": name, "per_minute": pm})
    if not out:
        raise ApiError(400, "请至少填一个产出物品。")
    return out


def _can_upload(u: dict | None) -> bool:
    return bool(u) and (permissions.is_admin(u) or bool(u.get("can_upload"))
                        or bool(u.get("is_author")))


def _is_admin(u: dict | None) -> bool:
    return permissions.is_admin(u)


def _owns_blueprint(u: dict, bp: dict) -> bool:
    if _is_admin(u):
        return True
    if bp.get("author_id") == u.get("id") or bp.get("uploader_id") == u.get("id"):
        return True
    dn = (u.get("display_name") or "").strip()
    return bool(dn) and dn in (bp.get("author_name") or "")


class App:
    def __init__(self, data_dir: str | Path, *, local_enabled: bool = True, auto_sync: bool = True,
                 sync_interval: float = 20.0, web_enabled: bool = False):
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
        self.local_enabled = bool(local_enabled)
        self.auto_sync = bool(auto_sync)
        self.web_enabled = bool(web_enabled)
        self.sync_interval = sync_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_sync: dict = {}

    # ----- background sync -----

    def start_background_sync(self) -> None:
        if not (self.local_enabled and self.auto_sync) or self._thread:
            return
        self._thread = threading.Thread(target=self._sync_loop, name="dspm-autosync", daemon=True)
        self._thread.start()

    def _sync_loop(self) -> None:
        while not self._stop.wait(self.sync_interval):
            try:
                uid = self.store.get_setting("active_user_id")
                if not uid:
                    continue
                user = self.store.get_user(int(uid))
                if not user:
                    continue
                report = sync.sync_subscriptions(self.store, user["id"], data_dir=self.data_dir)
                self._last_sync = report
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
        return int(raw)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# 账号
# --------------------------------------------------------------------------- #

@route("POST", r"/api/register")
def api_register(app: App, req: dict):
    b = req["body"]
    username = str(b.get("username", "")).strip()
    display = str(b.get("display_name", "")).strip() or username
    password = str(b.get("password", ""))
    if not USERNAME_RE.match(username):
        raise ApiError(400, "用户名要 2~24 个字，只能用中文、字母、数字、_ 和 -。")
    if len(password) < 6:
        raise ApiError(400, "密码至少 6 位。")
    if len(display) > 24:
        raise ApiError(400, "显示名太长了（最多 24 个字）。")
    # 注册不需要邀请码；上传资格要另外填管理员发的上传邀请码。
    uid = app.store.create_user(username, auth.hash_password(password), display,
                                initial_password=password)
    token = auth.new_session_token()
    app.store.create_session(uid, token)
    app.store.set_setting("active_user_id", str(uid))
    app.store.audit(uid, "register", "open registration")
    return {"user": public_user(app.store.get_user(uid)), "token": token}


@route("POST", r"/api/login")
def api_login(app: App, req: dict):
    b = req["body"]
    username = str(b.get("username", "")).strip()
    password = str(b.get("password", ""))
    u = app.store.get_user_by_username(username)
    if not u or not auth.verify_password(password, u["password_hash"]):
        raise ApiError(401, "用户名或密码不对。")
    token = auth.new_session_token()
    app.store.create_session(u["id"], token)
    app.store.touch_login(u["id"])
    app.store.set_setting("active_user_id", str(u["id"]))
    return {"user": public_user(u), "token": token}


@route("POST", r"/api/setup")
def api_setup(app: App, req: dict):
    """第一次用：库里一个用户都没有时，在网页上建第一个管理员。"""
    if app.store.count_users() > 0:
        raise ApiError(400, "已经初始化过了，直接登录。")
    b = req["body"]
    username = str(b.get("username", "")).strip()
    display = str(b.get("display_name", "")).strip() or username
    password = str(b.get("password", ""))
    if not USERNAME_RE.match(username):
        raise ApiError(400, "用户名要 2~24 个字，只能用中文、字母、数字、_ 和 -。")
    if len(password) < 6:
        raise ApiError(400, "密码至少 6 位。")
    uid = app.store.create_user(username, auth.hash_password(password), display[:24],
                                role="admin", level=1, initial_password=password)
    token = auth.new_session_token()
    app.store.create_session(uid, token)
    app.store.set_setting("active_user_id", str(uid))
    app.store.audit(uid, "setup", "first admin")
    return {"user": public_user(app.store.get_user(uid)), "token": token}


@route("POST", r"/api/logout")
def api_logout(app: App, req: dict):
    if req["token"]:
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
        display = str(b.get("display_name", "")).strip()
        if not display or len(display) > 24:
            raise ApiError(400, "用户名要 1~24 个字。")
        fields["display_name"] = display
    if "bio" in b:
        fields["bio"] = str(b.get("bio") or "").strip()[:300]
    if "bilibili_uid" in b:
        buid = str(b.get("bilibili_uid") or "").strip()
        if buid and not re.fullmatch(r"\d{1,15}", buid):
            raise ApiError(400, "B 站 UID 只能填纯数字（只要 UID，别的地址不让写）。")
        fields["bilibili_uid"] = buid
    if fields:
        app.store.update_user(u["id"], **fields)
    app.store.audit(u["id"], "profile", json.dumps(fields, ensure_ascii=False)[:300])
    return {"user": public_user(app.store.get_user(u["id"]))}


@route("POST", r"/api/account/avatar")
def api_account_avatar(app: App, req: dict):
    u = _require_user(req)
    avatar = str(req["body"].get("avatar") or "").strip()
    if avatar in ("default:1", "default:2", "default:3"):
        pass
    elif avatar.startswith("data:image/") and ";base64," in avatar:
        if len(avatar) > 1024 * 1024:
            raise ApiError(400, "头像太大了（压到 1MB 以内）。")
        try:
            head = base64.b64decode(avatar.split(",", 1)[1][:80])
        except Exception as exc:
            raise ApiError(400, "头像图片读不出来。") from exc
        if not (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff")
                or head.startswith(b"GIF8") or head.startswith(b"RIFF")):
            raise ApiError(400, "头像得是 PNG / JPG / GIF / WebP。")
    else:
        raise ApiError(400, "头像要是默认三选一，或者上传图片。")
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
    except Exception as exc:
        raise ApiError(400, "检查更新失败：" + str(exc)) from exc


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
    rows = [public_user(x) for x in app.store.list_sponsors(q)]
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
    old = str(b.get("old_password", ""))
    new = str(b.get("new_password", ""))
    cur = app.store.get_user(u["id"])
    if not auth.verify_password(old, cur["password_hash"]):
        raise ApiError(400, "原密码不对。")
    if len(new) < 6:
        raise ApiError(400, "新密码至少 6 位。")
    if new == old:
        raise ApiError(400, "新密码不能和原密码一样。")
    app.store.set_password_hash(u["id"], auth.hash_password(new), plain_password=new)
    app.store.delete_other_sessions(u["id"], keep_token=req.get("token") or "")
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
    app.store.audit(u["id"], "claim_upload_invite", code)
    return {"user": public_user(app.store.get_user(u["id"]))}


# --------------------------------------------------------------------------- #
# 蓝图广场 / 详情 / 投稿
# --------------------------------------------------------------------------- #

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
        kind=kind,
        author=(args.get("author") or [""])[0].strip(),
        author_id=_int_arg(args, "author_id", None),
        page=_int_arg(args, "page", 1), page_size=_int_arg(args, "page_size", 24),
        viewer_id=viewer, include_hidden=include_hidden,
    )
    result["stats"] = app.store.stats()
    result["categories"] = app.store.categories()
    pv = app.store.get_previews([x["id"] for x in result["items"]])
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
    if bp["status"] != "published":
        allowed = req["user"] and (_is_admin(req["user"]) or req["user"]["id"] == bp["uploader_id"])
        if not allowed:
            raise ApiError(404, "这张蓝图已经下架了。")
    bp["preview"] = app.store.get_previews([bp["id"]]).get(bp["id"], "")
    bp["latest_version_id"] = app.store.latest_version(bp["id"])
    return {"blueprint": bp}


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
    return {"user": public_user(u), "stats": st,
            "is_following": app.store.is_following(viewer, uid) if viewer and viewer != uid else False,
            "blueprints": r["items"], "blueprint_total": r["total"]}


@route("POST", r"/api/users/(?P<id>\d+)/follow")
def api_user_follow(app: App, req: dict, id: str):
    u = _require_user(req)
    on = req["body"].get("on")
    try:
        now = app.store.follow(u["id"], int(id), on if on is None else bool(on))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "follow", f"{id} {now}")
    fc = app.store.follow_counts(int(id))
    return {"ok": True, "is_following": now, **fc}


@route("GET", r"/api/users/(?P<id>\d+)/following")
def api_user_following(app: App, req: dict, id: str):
    if not app.store.get_user(int(id)):
        raise ApiError(404, "没有这个用户。")
    return {"users": [public_user(u) for u in app.store.list_following(int(id))]}


@route("GET", r"/api/users/(?P<id>\d+)/followers")
def api_user_followers(app: App, req: dict, id: str):
    if not app.store.get_user(int(id)):
        raise ApiError(404, "没有这个用户。")
    return {"users": [public_user(u) for u in app.store.list_followers(int(id))]}


@route("POST", r"/api/blueprints/(?P<id>\d+)/preview")
def api_blueprint_preview(app: App, req: dict, id: str):
    u = _require_user(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if not _owns_blueprint(u, bp):
        raise ApiError(403, "只有作者或上传者能改这张蓝图的预览图。")
    data = str(req["body"].get("preview") or "").strip()
    if data:
        if not (data.startswith("data:image/") and ";base64," in data) or len(data) > 2_000_000:
            raise ApiError(400, "预览图要是 1MB 以内的图片（PNG/JPG）。")
    app.store.set_preview(int(id), data)
    app.store.audit(u["id"], "preview", str(id))
    return {"ok": True}


@route("POST", r"/api/my/blueprints/(?P<id>\d+)/edit")
def api_my_blueprint_edit(app: App, req: dict, id: str):
    u = _require_user(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if not _owns_blueprint(u, bp):
        raise ApiError(403, "只能改自己的蓝图。")
    b = req["body"]
    fields: dict = {}
    if "title" in b:
        t = str(b.get("title") or "").strip()
        if not t or len(t) > 200:
            raise ApiError(400, "标题要 1~200 个字。")
        fields["title"] = t
    if "description" in b:
        fields["description"] = str(b.get("description") or "")[:8000]
    if "tags" in b:
        fields["tags"] = str(b.get("tags") or "").strip()[:300]
    if "price" in b:
        try:
            price = int(b.get("price"))
        except (TypeError, ValueError):
            raise ApiError(400, "价格要是一个整数积分。")
        author = app.store.get_user(int(bp.get("author_id") or u["id"])) if bp.get("author_id") else u
        cap = economy.max_price_for(int((author or u).get("author_exp") or 0))
        if _is_admin(u):
            cap = max(cap, 100)
        if price < 0 or price > cap:
            raise ApiError(400, f"作者等级当前最多能设 {cap} 积分。")
        fields["price"] = price
    edit_kind = bp.get("kind") or "factory"
    tags_after = fields.get("tags", bp.get("tags") or "")
    edit_nonman = "非制造型蓝图" in {t.strip() for t in tags_after.split(",")}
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
                try:
                    pm = float(b.get("per_minute") or 0)
                except (TypeError, ValueError):
                    raise ApiError(400, "每分钟产量要填数字。")
                if pm <= 0:
                    raise ApiError(400, "请填写每分钟产量（大于 0）。")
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
    if not _owns_blueprint(u, old):
        raise ApiError(403, "只有作者能上传新版本。")
    try:
        new_id = int(req["body"].get("new_blueprint_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "要指定新版本蓝图。")
    new = app.store.get_blueprint(new_id, u["id"])
    if not new or new_id == int(id):
        raise ApiError(400, "新版本蓝图不对。")
    app.store.add_blueprint_version(int(id), new_id, u["id"])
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
    file_name = str(b.get("file_name") or "")[:200]
    if kind == "mecha":
        b64 = b.get("content_base64")
        if not isinstance(b64, str) or not b64.strip():
            raise ApiError(400, "机甲蓝图要传 .mecha 文件（不能贴蓝图码）。")
        try:
            payload = base64.b64decode(b64)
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
                text = base64.b64decode(b["content_base64"]).decode("utf-8-sig")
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
        ex = app.store.get_blueprint(existing["id"], u["id"])
        raise ApiError(409,
                       f"这张蓝图已经在库里了，作者是「{existing['author_name']}」。如果这图是你原创的，找管理员认领。",
                       {"duplicate": True, "blueprint_id": existing["id"],
                        "existing": {"id": existing["id"], "title": existing["title"],
                                     "author_name": existing["author_name"]}})

    title = str(b.get("title") or default_title).strip()[:100] or "未命名蓝图"
    desc = str(b.get("description") or default_desc or "").strip()[:4000]
    category = str(b.get("category") or "未分类").strip()[:20] or "未分类"
    tags = str(b.get("tags") or "").strip()[:200]
    author_name = (u.get("display_name") or u["username"]).strip()[:40] or "佚名"
    try:
        price = int(b.get("price", 1))
    except (TypeError, ValueError):
        raise ApiError(400, "价格要是一个整数积分。")
    max_price = economy.max_price_for(int(u.get("author_exp") or 0))
    if permissions.is_admin(u):
        max_price = max(max_price, 100)
    if price < 0 or price > max_price:
        raise ApiError(400, f"当前作者等级最多能把价格设成 {max_price} 积分。")
    inputs_json = "[]"
    outputs_json = "[]"
    is_nonmanufacturing = "非制造型蓝图" in {t.strip() for t in tags.split(",")}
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
                try:
                    per_minute = float(b.get("per_minute") or 0)
                except (TypeError, ValueError):
                    raise ApiError(400, "每分钟产量要填数字。")
                if per_minute <= 0:
                    raise ApiError(400, "请填写每分钟产量（大于 0）。")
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
    target = upload_path(app.upload_dir, fp, kind)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(target)
    try:
        bid = app.store.insert_blueprint(data)
    except StoreError:
        # 并发撞车：返回已经存在的那张
        ex = app.store.find_by_fingerprint(fp)
        raise ApiError(409, "这张蓝图已经在库里了。",
                       {"duplicate": True, "blueprint_id": ex["id"] if ex else None})
    app.store.audit(u["id"], "upload", f"bp={bid} fp={fp}")
    return {"blueprint": app.store.get_blueprint(bid, u["id"])}


@route("POST", r"/api/blueprints/(?P<id>\d+)/rating")
def api_rate(app: App, req: dict, id: str):
    u = _require_user(req)
    try:
        stars = int(req["body"].get("stars"))
    except (TypeError, ValueError):
        raise ApiError(400, "星星要给 0~5 的整数。")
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


@route("POST", r"/api/blueprints/(?P<id>\d+)/subscribe")
def api_subscribe(app: App, req: dict, id: str):
    u = _require_user(req)
    bid = int(id)
    cur = app.store.is_subscribed(u["id"], bid)
    on = req["body"].get("on")
    if on is None:
        on = not cur
    if bool(on) and not cur:
        try:
            app.store.use_blueprint(u["id"], bid)
        except StoreError as exc:
            raise ApiError(402, str(exc)) from exc
    try:
        app.store.set_subscription(u["id"], bid, bool(on))
    except StoreError as exc:
        raise ApiError(400, str(exc))
    out = {"blueprint": app.store.get_blueprint(bid, u["id"])}
    if app.local_enabled:
        try:
            rep = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
            app._last_sync = rep
            out["sync"] = {k: rep.get(k) for k in
                           ("installed", "unchanged", "total", "errors", "missing_source",
                            "blueprint_dir", "removed")}
            out["blueprint"] = app.store.get_blueprint(bid, u["id"])
        except Exception as exc:
            app.log_error("sync after subscribe failed")
            out["sync_error"] = str(exc)
    return out


@route("POST", r"/api/reports")
def api_report_create(app: App, req: dict):
    u = _require_user(req)
    b = req["body"]
    try:
        bid = int(b.get("blueprint_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "要举报哪张蓝图？")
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
    try:
        new_id = int(req["body"].get("new_blueprint_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "要指定新版本蓝图。")
    try:
        rep = app.store.set_report_new_version(int(id), new_id, u)
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "report_new_version", f"report={id} new={new_id}")
    return {"report": rep, "message": "新版本上传好了，举报者会收到提示。"}


@route("POST", r"/api/reports/(?P<id>\d+)/arbitration")
def api_report_arbitration(app: App, req: dict, id: str):
    u = _require_user(req)
    try:
        case = app.store.create_arbitration(int(id), u,
                                             str(req["body"].get("appeal_text") or ""))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "arbitration_open", f"report={id} case={case.get('id')}")
    return {"case": case}


@route("GET", r"/api/arbitration")
def api_arbitration_list(app: App, req: dict):
    return {"cases": app.store.list_arbitration_cases()}


@route("POST", r"/api/arbitration/(?P<id>\d+)/vote")
def api_arbitration_vote(app: App, req: dict, id: str):
    u = _require_user(req)
    try:
        vote = int(req["body"].get("vote"))
    except (TypeError, ValueError):
        raise ApiError(400, "vote 要是 1 或 -1。")
    try:
        case = app.store.vote_arbitration(int(id), u, vote, str(req["body"].get("comment") or ""))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "arbitration_vote", f"case={id} vote={vote}")
    return {"case": case}


@route("POST", r"/api/admin/arbitration/(?P<id>\d+)/settle")
def api_admin_settle_arbitration(app: App, req: dict, id: str):
    u = _require_admin(req)
    try:
        case = app.store.admin_close_arbitration(int(id))
    except StoreError as exc:
        raise ApiError(400, str(exc)) from exc
    app.store.audit(u["id"], "arbitration_admin_settle", f"case={id}")
    return {"case": case}


@route("GET", r"/api/blueprints/(?P<id>\d+)/download")
def api_download(app: App, req: dict, id: str):
    u = _require_user(req)
    bp = app.store.get_blueprint(int(id), u["id"])
    if not bp:
        raise ApiError(404, "没有这张蓝图。")
    if bp["status"] != "published" and not _is_admin(req["user"]):
        raise ApiError(404, "这张蓝图已经下架了。")
    try:
        app.store.use_blueprint(u["id"], int(id))
    except StoreError as exc:
        raise ApiError(402, str(exc)) from exc
    kind = bp.get("kind") or "factory"
    f = upload_path(app.upload_dir, bp["fingerprint"], kind)
    if not f.is_file():
        raise ApiError(500, "蓝图文件不在服务器上，联系管理员。")
    data = f.read_bytes()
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
        try:
            expires_at = int(time.time()) + int(days) * 86400
        except (TypeError, ValueError):
            raise ApiError(400, "有效期要写天数。")
    code = _new_invite_code(app.store)
    app.store.create_invite(code, u["id"], note, expires_at)
    app.store.audit(u["id"], "invite", code)
    return {"code": code, "note": note, "expires_at": expires_at}


@route("DELETE", r"/api/admin/invites/(?P<code>[A-Za-z0-9\-]+)")
def api_admin_invite_revoke(app: App, req: dict, code: str):
    u = _require_admin(req)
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
    on = bool(req["body"].get("can_upload"))
    app.store.set_upload_permission(int(id), on)
    app.store.audit(u["id"], "set_upload", f"uid={id} on={on}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/users")
def api_admin_user_create(app: App, req: dict):
    u = _require_admin(req)
    b = req["body"]
    username = str(b.get("username", "")).strip()
    display = str(b.get("display_name", "")).strip() or username
    password = str(b.get("password", ""))
    if not USERNAME_RE.match(username):
        raise ApiError(400, "用户名要 2~24 个字，只能用中文、字母、数字、_ 和 -。")
    if len(password) < 6:
        raise ApiError(400, "密码至少 6 位。")
    try:
        uid = app.store.create_user(username, auth.hash_password(password), display[:24],
                                    can_upload=1 if b.get("can_upload") else 0,
                                    initial_password=password, level=5)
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
        display = str(b.get("display_name") or "").strip()
        if not display or len(display) > 24:
            raise ApiError(400, "显示名要 1~24 个字。")
        fields["display_name"] = display
    if "can_upload" in b:
        fields["can_upload"] = 1 if b.get("can_upload") else 0
    if fields:
        app.store.update_user(int(id), **fields)
    if b.get("password"):
        pwd = str(b["password"])
        if len(pwd) < 6:
            raise ApiError(400, "密码至少 6 位。")
        app.store.set_password_hash(int(id), auth.hash_password(pwd), plain_password=pwd)
        app.store.delete_other_sessions(int(id))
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
    try:
        level = int(req["body"].get("level"))
    except (TypeError, ValueError):
        raise ApiError(400, "等级要是 1~6 的整数。")
    if level not in permissions.DEFAULT_LEVEL_NAMES:
        raise ApiError(400, "等级要是 1~6。")
    if int(target["id"]) == int(u["id"]):
        raise ApiError(400, "不能改自己的等级（天尊是最高）。")
    if permissions.level_of(target) == 1:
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
    try:
        delta = int(req["body"].get("delta"))
    except (TypeError, ValueError):
        raise ApiError(400, "delta 要整数。")
    reason = str(req["body"].get("reason") or "管理员调整")[:80]
    app.store.add_points(int(id), delta, reason)
    app.store.audit(u["id"], "admin_points", f"uid={id} delta={delta}")
    return {"user": public_user(app.store.get_user(int(id)))}


@route("POST", r"/api/admin/users/(?P<id>\d+)/sponsor")
def api_admin_user_sponsor(app: App, req: dict, id: str):
    u = _require_admin(req)
    if not app.store.get_user(int(id)):
        raise ApiError(404, "没有这个用户。")
    on = bool(req["body"].get("on", True))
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
    fields: dict = {}
    if "title" in b:
        title = str(b.get("title") or "").strip()
        if not title or len(title) > 200:
            raise ApiError(400, "标题要 1~200 个字。")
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
        fields["kind"] = k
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
        raise ApiError(404, "本机功能没开（启动时加 --local 才有）。")


@route("GET", r"/api/local/status")
def api_local_status(app: App, req: dict):
    _local_guard(app)
    loc = sync.get_locations(app.data_dir)
    st = sync.sync_status(app.data_dir, req["user"]["id"] if req["user"] else None)
    cfg = load_local_config(app.data_dir)
    undo_rec = load_undo_record(app.data_dir)
    return {
        "enabled": True,
        "location": loc,
        "game_running": paths.is_game_running(),
        "last_sync_at": st.get("last_sync_at"),
        "items": st.get("items") or [],
        "auto_sync": app.auto_sync,
        "sync_interval": app.sync_interval,
        "game_dir_setting": cfg.get("game_dir", ""),
        "manual_blueprint_dir": cfg.get("manual_blueprint_dir", ""),
        "last_sync": app._last_sync or None,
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
    cfg = load_local_config(app.data_dir)
    if "game_dir" in b:
        cfg["game_dir"] = str(b.get("game_dir") or "").strip()
    if "manual_blueprint_dir" in b:
        v = str(b.get("manual_blueprint_dir") or "").strip()
        if v and not Path(v).is_dir():
            raise ApiError(400, f"这个目录不存在：{v}")
        cfg["manual_blueprint_dir"] = v
    save_local_config(app.data_dir, cfg)
    app.store.audit(u["id"], "local_settings", json.dumps(cfg, ensure_ascii=False))
    return {"location": sync.get_locations(app.data_dir)}


@route("POST", r"/api/local/sync")
def api_local_sync(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    rep = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
    app._last_sync = rep
    return rep


@route("POST", r"/api/local/migrate")
def api_local_migrate(app: App, req: dict):
    _local_guard(app)
    u = _require_user(req)
    b = req["body"]
    new_root = str(b.get("new_docs_root") or "").strip()
    if not new_root:
        raise ApiError(400, "要给新位置。")
    loc = sync.get_locations(app.data_dir)
    game_dir = b.get("game_dir") or loc.get("game_detected") or ""
    if not game_dir or not Path(game_dir).is_dir():
        raise ApiError(400, "没找到戴森球计划的游戏目录。先在设置里选一下游戏目录。")
    manual = loc.get("manual_blueprint_dir") or None
    cfg_before = load_local_config(app.data_dir)
    old_manual = str(cfg_before.get("manual_blueprint_dir") or "")
    old_path_text = paths.read_path_txt(game_dir)
    try:
        report = migrate_blueprint_dir(
            game_dir, new_root, manual_blueprint_dir=manual,
            ignore_running_game=bool(b.get("ignore_running_game")))
    except MigrationError as exc:
        raise ApiError(400, str(exc))
    save_undo_record(app.data_dir, report, old_path_text=old_path_text,
                     old_manual_blueprint_dir=old_manual)
    # 迁移成功后清掉手动蓝图目录：以后按 path.txt 走
    cfg = load_local_config(app.data_dir)
    if cfg.get("manual_blueprint_dir"):
        cfg["manual_blueprint_dir"] = ""
        save_local_config(app.data_dir, cfg)
    app.store.audit(u["id"], "migrate",
                    f"{report.old_blueprint_dir} -> {report.new_blueprint_dir}")
    out = report.__dict__.copy()
    out["location"] = sync.get_locations(app.data_dir)
    try:
        out["sync"] = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
    except Exception:
        app.log_error("sync after migrate failed")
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
            ignore_running_game=bool(req["body"].get("ignore_running_game")))
    except MigrationError as exc:
        raise ApiError(400, str(exc)) from exc
    rec = res.get("record") or {}
    cfg = load_local_config(app.data_dir)
    cfg["manual_blueprint_dir"] = rec.get("old_manual_blueprint_dir") or ""
    save_local_config(app.data_dir, cfg)
    app.store.audit(u["id"], "undo_migrate",
                    f"{res.get('from_docs_root')} -> {res.get('restored_docs_root')}")
    out = {
        "ok": True,
        "restored_docs_root": res.get("restored_docs_root"),
        "restored_blueprint_dir": res.get("restored_blueprint_dir"),
        "path_backup": res.get("path_backup", ""),
        "location": sync.get_locations(app.data_dir),
    }
    try:
        out["sync"] = sync.sync_subscriptions(app.store, u["id"], data_dir=app.data_dir)
    except Exception:
        app.log_error("sync after migration undo failed")
    return out


# --------------------------------------------------------------------------- #
# 请求处理
# --------------------------------------------------------------------------- #

class Handler(BaseHTTPRequestHandler):
    server_version = "DSPM/" + __version__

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
                if "sid" in c:
                    return c["sid"].value
            except Exception:
                pass
        return ""

    def _read_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > MAX_BODY:
            raise ApiError(413, "上传的东西太大了（上限 24MB）。")
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "请求体不是 JSON。")
        if not isinstance(data, dict):
            raise ApiError(400, "请求体得是 JSON 对象。")
        return data

    def _is_loopback(self) -> bool:
        host = self.client_address[0] if self.client_address else ""
        return host in ("127.0.0.1", "::1", "localhost") or host.startswith("127.")

    # -- static

    def _serve_static(self, path: str) -> bool:
        if path == "/":
            path = "/index.html"
        rel = path.lstrip("/")
        # 只允许 web 根目录里的直接文件，防止 ../ 之类
        if "/" in rel or "\\" in rel or ".." in rel:
            return False
        f = WEB_DIR / rel
        if not f.is_file():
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
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path

        if method == "GET" and not p.startswith("/api/"):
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

        token = self._cookie_token()
        user = self.server.app.store.get_user_by_session(token) if token else None
        args = urllib.parse.parse_qs(parsed.query)
        req = {"token": token, "user": user, "args": args, "body": {}, "headers": self.headers}

        try:
            if method in ("POST", "DELETE"):
                req["body"] = self._read_body()
            for m, rx, fn in ROUTES:
                if m != method:
                    continue
                mt = rx.match(p)
                if not mt:
                    continue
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
                # 登录/注册成功：设置 cookie
                want_cookie = p in ("/api/login", "/api/register", "/api/setup") and result.get("token")
                if want_cookie:
                    extra.append(("Set-Cookie",
                                  f"sid={result.pop('token')}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"))
                if p == "/api/logout":
                    extra.append(("Set-Cookie", "sid=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"))
                self.send_json(200, result, extra)
                return
            raise ApiError(404, "没有这个接口。")
        except ApiError as exc:
            self.send_json(exc.status, {"error": exc.message, **exc.extra})
        except StoreError as exc:
            self.send_json(400, {"error": str(exc)})
        except Exception:  # noqa: BLE001
            self.server.app.log_error(f"{method} {p}")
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

    def __init__(self, addr, app: App):
        self.app = app
        super().__init__(addr, Handler)


def create_server(data_dir, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                  local_enabled: bool = True, auto_sync: bool = True,
                  sync_interval: float = 20.0, web_enabled: bool = False) -> Server:
    app = App(data_dir, local_enabled=local_enabled, auto_sync=auto_sync,
              sync_interval=sync_interval, web_enabled=web_enabled)
    srv = Server((host, port), app)
    return srv


def serve(data_dir, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
          local_enabled: bool = True, auto_sync: bool = True,
          sync_interval: float = 20.0, open_browser: bool = False,
          web_enabled: bool = False):
    srv = create_server(data_dir, host=host, port=port, local_enabled=local_enabled,
                        auto_sync=auto_sync, sync_interval=sync_interval, web_enabled=web_enabled)
    app = srv.app
    app.start_background_sync()
    url = f"http://{host}:{srv.server_address[1]}/"
    print(f"蓝图管理平台起来了：{url}")
    print(f"数据目录：{app.data_dir}")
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
