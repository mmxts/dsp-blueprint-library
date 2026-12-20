"""桌面程序用的 API 客户端（连的是同进程里起的本地 HTTP 服务）。"""

from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0, data: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.data = data or {}


class ApiClient:
    def __init__(self, base_url: str, cookie_path: str | None = None):
        self.base = base_url.rstrip("/")
        self.cookie_path = cookie_path
        self.jar = http.cookiejar.LWPCookieJar(cookie_path) if cookie_path else http.cookiejar.CookieJar()
        if cookie_path:
            try:
                self.jar.load(ignore_discard=True, ignore_expires=True)
            except Exception:
                pass
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def save_cookies(self) -> None:
        if self.cookie_path:
            try:
                self.jar.save(ignore_discard=True, ignore_expires=True)
            except Exception:
                pass

    def forget_saved_cookies(self) -> None:
        """这次登录不记住：删掉磁盘上的 cookie（当前会话内存里的还在）。"""
        if self.cookie_path:
            try:
                Path(self.cookie_path).unlink(missing_ok=True)
            except OSError:
                pass

    def request(self, method: str, path: str, body=None, *, timeout: float = 120.0):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as r:
                raw = r.read()
                ctype = r.headers.get("content-type", "")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                j = json.loads(raw.decode("utf-8"))
            except Exception:
                j = {"error": raw.decode("utf-8", "replace")[:500]}
            raise ApiError(j.get("error") or f"出错了（{e.code}）", e.code, j) from None
        except urllib.error.URLError as e:
            raise ApiError(f"连不上本地服务：{e.reason}") from None
        if "application/json" in ctype:
            return json.loads(raw.decode("utf-8")) if raw else None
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
            with self.opener.open(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                j = json.loads(e.read().decode("utf-8"))
                raise ApiError(j.get("error") or str(e), e.code, j) from None
            except ApiError:
                raise
            except Exception:
                raise ApiError(f"下载失败（{e.code}）", e.code) from None
        except urllib.error.URLError as e:
            raise ApiError(f"连不上本地服务：{e.reason}") from None

    # ----- 几个常用的小封装（其余直接 request） -----

    def me(self) -> dict:
        return self.get("/api/me")

    def login(self, username: str, password: str) -> dict:
        r = self.post("/api/login", {"username": username, "password": password})
        self.save_cookies()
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
            self.post("/api/logout", {})
        except ApiError:
            pass
        self.save_cookies()

    def blueprint(self, bp_id: int) -> dict:
        return self.get(f"/api/blueprints/{bp_id}")["blueprint"]

    def list_blueprints(self, **params) -> dict:
        clean = {k: v for k, v in params.items() if v not in ("", None)}
        qs = urllib.parse.urlencode(clean)
        return self.get("/api/blueprints" + ("?" + qs if qs else ""))
