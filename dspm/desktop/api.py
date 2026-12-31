"""桌面 API 客户端。只有本地模式读取登录文件，远程模式只用内存会话。"""

from __future__ import annotations

import http.client
import http.cookiejar
import ipaddress
import json
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..bpcheck import MAX_TEXT_BYTES
from ..permissions import is_admin
from .edition import admin_enabled, edition


def normalize_server_url(value: str) -> str:
    """限定为单一来源，远程需要 HTTPS，开发和测试允许回环 HTTP。"""
    invalid = "请提供服务器根地址，例如 https://library.example.org，不含账号、路径或参数。"
    if not value or re.search(r"[\x00-\x20\x7f\\?#%]", value):
        raise ValueError(invalid)
    try:
        url = urllib.parse.urlsplit(value)
        host, port = url.hostname, url.port
    except ValueError:
        raise ValueError(invalid) from None
    if (url.scheme not in ("http", "https") or not host or url.username is not None
            or url.path not in ("", "/") or url.netloc.endswith(":") or port == 0):
        raise ValueError(invalid)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ValueError(invalid) from None
        if (len(host) > 253 or "[" in url.netloc
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                       for label in host.split("."))):
            raise ValueError(invalid)
        loopback = host == "localhost"
    else:
        host = f"[{ip}]" if ip.version == 6 else str(ip)
        loopback = ip.is_loopback
        if ip.version == 6 and not re.fullmatch(r"\[[^]]+\](?::\d+)?", url.netloc):
            raise ValueError(invalid)
    if url.scheme == "http" and not loopback:
        raise ValueError("非回环服务器必须使用 HTTPS。")
    default_port = 443 if url.scheme == "https" else 80
    return f"{url.scheme}://{host}" + (f":{port}" if port and port != default_port else "")


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0, data: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.data = data or {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # API 没有重定向，禁止把请求或凭据转交到其他地址。
        return None


class ApiClient:
    def __init__(self, base_url: str, cookie_path: str | None = None, *,
                 desktop_token: str = "", remote: bool = False):
        if not remote and edition() != "standard":
            raise ValueError("Beta 版只能连接远程服务。")
        if remote and (cookie_path is not None or desktop_token):
            raise ValueError("远程模式不能复用本机登录文件或桌面令牌。")
        self.remote = remote
        self.allow_registration = not remote
        self.base = normalize_server_url(base_url) if remote else base_url.rstrip("/")
        self._origin = self.base
        self._remote_token = ""
        self._beta_instance: str | None = None  # None 尚未识别，空串为普通库。
        self._service = "远程服务" if remote else "本地服务"
        self.cookie_path = cookie_path
        self._desktop_token = desktop_token
        self.session_warning = ''
        self.jar = http.cookiejar.LWPCookieJar(cookie_path) if cookie_path else http.cookiejar.CookieJar()
        if cookie_path:
            try:
                self.jar.load(ignore_discard=True)
            except Exception:
                pass
        handlers = [] if remote else [urllib.request.HTTPCookieProcessor(self.jar)]
        if remote or desktop_token:
            handlers.extend([urllib.request.ProxyHandler({}), _NoRedirect()])
        self.opener = urllib.request.build_opener(*handlers)

    def _open(self, request, timeout):
        if self.remote:
            path = urllib.parse.urlsplit(request.full_url).path
            if (not request.full_url.startswith(self._origin + "/api/")
                    or path == "/api/setup" or path.startswith(("/api/local/", "/api/update/"))):
                raise ApiError("远程模式不提供此操作。", 403)
            if not admin_enabled():
                # 当前 API 的可变参数只在查询串或正文中编码，路径本身应无转义或相对段。
                if (not re.fullmatch(r"/api/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", path)
                        or path.split("/")[2].lower() == "admin"):
                    raise ApiError("Beta 用户端不提供此操作。", 403)
            request.add_unredirected_header("X-DSPM-Remote", "1")
            if self._remote_token and path not in ("/api/login", "/api/register"):
                request.add_unredirected_header("Authorization", "Bearer " + self._remote_token)
        if self._desktop_token:
            request.add_unredirected_header("X-DSPM-Desktop", self._desktop_token)
        return self.opener.open(request, timeout=timeout)

    def _read(self, response, limit: int) -> bytes:
        if not self.remote:
            return response.read()
        data = response.read(limit + 1)
        if len(data) > limit or (response.length is not None and response.length > 0):
            raise ApiError("远程服务返回的内容过大或不完整。")
        return data

    def _http_error(self, error: urllib.error.HTTPError, fallback: str) -> ApiError:
        raw = b""
        try:
            with error:
                raw = error.read(128 * 1024)
            result = json.loads(raw.decode("utf-8"))
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            result = {} if self.remote else {"error": raw.decode("utf-8", "replace")[:500]}
        if not isinstance(result, dict):
            result = {}
        message = result.get("error")
        if not isinstance(message, str) or not message:
            message = f"{fallback}（{error.code}）"
        if self.remote:
            # 部分 Qt 静态消息框会自动解析富文本，远程错误只显示文字。
            message = message[:1000].replace("<", "＜").replace(">", "＞")
        return ApiError(message, error.code, result)

    def _reject_session(self, session: str, message: str) -> None:
        # 不把被拒绝的令牌交给同时运行的其他请求，延迟的 me 也只能注销原会话。
        if session:
            if session == self._remote_token:
                self._remote_token = ""
            denied = ApiClient(self.base, remote=True)
            denied._remote_token = session
            denied.close()
            message += denied.session_warning
        raise ApiError(message, 403)

    def _remote_result(self, path: str, result, session: str = "") -> dict:
        if not isinstance(result, dict):
            raise ApiError("远程服务返回的数据格式有误。")
        if path == "/api/me":
            if result.get("remote") is not True:
                raise ApiError("目标服务未开启远程桌面模式。")
            self.allow_registration = result.get("allow_registration") is True
        login = path in ("/api/login", "/api/register")
        if login:
            token = result.pop("token", "")
            if (not isinstance(result.get("user"), dict) or not isinstance(token, str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)):
                raise ApiError("远程登录失败，未收到有效会话。")
            session = token
        if login or path == "/api/me":
            instance = result.get("beta_instance", "")
            if "beta_instance" in result and (
                    not isinstance(instance, str) or not re.fullmatch("[a-f0-9]{32}", instance)):
                self._reject_session(session, "服务器返回的灰测实例编号无效。")
            if self._beta_instance is not None and instance != self._beta_instance:
                self._reject_session(session, "灰测服务器已更换，请关闭并重新打开窗口。")
            self._beta_instance = instance
            user = result.get("user")
            if (not admin_enabled() and isinstance(user, dict)
                    and (is_admin(user) or user.get("role") == "admin")):
                self._reject_session(session, "请使用 Beta 管理员端登录管理员账号。")
        if login:
            self._remote_token = session
        return result

    def save_cookies(self) -> None:
        self.session_warning = ""
        if not self.cookie_path:
            return
        path = Path(self.cookie_path)
        try:
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                saved = Path(tmp) / "cookies"
                self.jar.save(str(saved), ignore_discard=True)
                saved.replace(path)
        except OSError:
            self.forget_saved_cookies()
            if not self.session_warning:
                self.session_warning = "登录状态无法保存，下次启动请重新登录。"

    def forget_saved_cookies(self) -> None:
        """只清除存盘的凭据，本次登录的内存会话仍可使用。"""
        self.session_warning = ""
        if self.cookie_path:
            try:
                Path(self.cookie_path).unlink(missing_ok=True)
            except OSError:
                self.session_warning = "本机登录文件未能清除。请检查数据目录权限后重试。"

    def request(self, method: str, path: str, body=None, *, timeout: float = 120.0):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self._open(req, timeout=timeout) as r:
                raw = self._read(r, 64 * 1024 * 1024)
                ctype = r.headers.get("Content-Type", "").lower()
        except urllib.error.HTTPError as e:
            raise self._http_error(e, "出错了") from None
        except urllib.error.URLError as e:
            raise ApiError(f"连不上{self._service}：{e.reason}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise ApiError(f"{self._service}连接中断：{exc}") from exc
        if "application/json" in ctype:
            try:
                result = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError) as exc:
                raise ApiError(f"{self._service}返回的数据不完整，请刷新后重试。") from exc
            if self.remote:
                session = req.get_header("Authorization", "").removeprefix("Bearer ")
                return self._remote_result(urllib.parse.urlsplit(req.full_url).path, result, session)
            return result
        if self.remote:
            raise ApiError("服务器未返回远程桌面 API 数据，请检查地址和网关设置。")
        return raw.decode("utf-8", "replace")

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body: dict | None = None, **kw):
        return self.request("POST", path, {} if body is None else body, **kw)

    def delete(self, path: str, body: dict | None = None, **kw):
        return self.request("DELETE", path, {} if body is None else body, **kw)

    def get_raw(self, path: str) -> bytes:
        req = urllib.request.Request(self.base + path, method="GET")
        try:
            with self._open(req, timeout=120) as r:
                if self.remote and r.headers.get_content_type() not in ("text/plain", "application/octet-stream"):
                    raise ApiError("远程服务没有返回蓝图文件。")
                return self._read(r, MAX_TEXT_BYTES)
        except urllib.error.HTTPError as e:
            raise self._http_error(e, "下载失败") from None
        except urllib.error.URLError as e:
            raise ApiError(f"连不上{self._service}：{e.reason}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise ApiError(f"{self._service}连接中断：{exc}") from exc

    # ----- 几个常用的小封装（其余直接 request） -----

    def me(self, **kw) -> dict:
        return self.get("/api/me", **kw)

    def login(self, username: str, password: str, *, remember: bool = True) -> dict:
        r = self.post("/api/login", {"username": username, "password": password})
        if remember:
            self.save_cookies()
        else:
            self.forget_saved_cookies()
        return r

    def register(self, username: str, display_name: str, password: str) -> dict:
        r = self.post("/api/register", {
            "username": username, "display_name": display_name, "password": password})
        self.save_cookies()
        return r

    def setup_admin(self, username: str, display_name: str, password: str) -> dict:
        r = self.post("/api/setup", {
            "username": username, "display_name": display_name, "password": password})
        self.save_cookies()
        return r

    def logout(self) -> None:
        try:
            result = self.post("/api/logout", {}, timeout=3) if self.remote else self.post("/api/logout", {})
            offline = not isinstance(result, dict) or result.get("ok") is not True
        except ApiError:
            offline = True
        finally:
            self._remote_token = ""
            self.jar.clear()
            self.forget_saved_cookies()
        if offline:
            self.session_warning = "已退出本次登录，未能确认服务端会话失效。" + self.session_warning

    def close(self) -> None:
        if self._remote_token:
            self.logout()

    def blueprint(self, bp_id: int) -> dict:
        return self.get(f"/api/blueprints/{bp_id}")["blueprint"]

    def list_blueprints(self, **params) -> dict:
        clean = {k: v for k, v in params.items() if v not in ("", None)}
        qs = urllib.parse.urlencode(clean)
        return self.get("/api/blueprints" + ("?" + qs if qs else ""))
