"""远程个人库的增量传输。只发送选定蓝图，文件合并仅在用户选择的目录顶层进行。"""

import base64
import os
import re
import stat
from pathlib import Path

from .. import paths
from ..bpcheck import MAX_TEXT_BYTES
from ..cloud_format import identify
from ..kinds import KIND_EXT
from ..sync import SYNC_DIR_NAME, safe_file_name
from .api import ApiError
from .cloud_local import check_path, local_entries


_ROOT = "/api/me/cloud"
_LIMIT = 2000


def _account(api, uid):
    if getattr(api, "remote", False) is not True or type(uid) is not int or not 0 < uid < 2**63:
        raise ValueError("请先登录远程蓝图库。")


def _post(api, uid, action, **fields):
    result = api.post(f"{_ROOT}/{action}", {"expected_user_id": uid, **fields})
    if not isinstance(result, dict):
        raise ValueError("云端响应异常。")
    return result


def _valid_key(kind, fp):
    return (isinstance(kind, str) and kind in KIND_EXT and isinstance(fp, str)
            and len(fp) == (64 if kind == "mecha" else 32) and bool(re.fullmatch("[0-9A-F]+", fp)))


def _validate(items):
    if not isinstance(items, (list, tuple)) or len(items) > _LIMIT:
        raise ValueError("备份清单格式错误或超过 2000 项。")
    seen = set()
    for item in items:
        if (not isinstance(item, dict) or type(item.get("id")) is not int
                or not 0 < item["id"] < 2**63 or item["id"] in seen
                or not _valid_key(item.get("kind"), item.get("fingerprint"))
                or type(item.get("reference")) is not bool or not isinstance(item.get("name"), str)
                or not 0 < len(item["name"]) <= 100 or not item["name"].strip()
                or not item["name"].isprintable()):
            raise ValueError("备份清单内容异常，请刷新后重试。")
        seen.add(item["id"])


def entries(api, uid) -> list[dict]:
    _account(api, uid)
    response = api.get(_ROOT)
    if not isinstance(response, dict) or type(response.get("owner_id")) is not int or response["owner_id"] != uid:
        raise ValueError("无法确认清单所属账号，请重新登录。")
    _validate(response.get("items"))
    return response["items"]


def _error(exc):
    if isinstance(exc, ApiError):
        return {401: "登录已失效", 403: "无权操作", 409: "账号或记录已变更，请刷新",
                413: "超过备份容量或条数上限", 400: "服务端拒绝了这项数据，请检查格式和剩余容量"
                }.get(exc.status, "无法确认服务端结果，请刷新后重试")
    if isinstance(exc, OSError):
        return "无法读写普通文件，请检查路径、权限和磁盘空间"
    return "格式、大小或内容校验未通过"


def _failed(report, name, exc):
    report.append(f"失败 · {name} · {_error(exc)}")
    # 账号异常或连接中断时停止后续请求。上次已成功的项目在重试时由服务器去重。
    if isinstance(exc, ApiError) and exc.status in (0, 401, 403, 409):
        report.append("已中断 · 未处理的项目可在确认账号与连接后重试。")
        return True
    return False


def _read(path):
    check_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise OSError("请选择普通文件。")
    if not 0 < info.st_size <= MAX_TEXT_BYTES:
        raise ValueError("文件为空或过大。")
    with path.open("rb") as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise OSError("文件已变化。")
        data = source.read(MAX_TEXT_BYTES + 1)
    after = path.lstat()
    if (not os.path.samestat(info, after) or info.st_size != len(data)
            or info.st_mtime_ns != after.st_mtime_ns):
        raise OSError("读取时文件已变化。")
    return data


def _put(api, uid, name, kind, fp, data):
    if not _valid_key(kind, fp):
        raise ValueError("无效的蓝图指纹。")
    name = safe_file_name("".join(ch if ch.isprintable() else " " for ch in name), 100)[:100]
    body = dict(kind=kind, fingerprint=fp, name=name, reference_only=data is None)
    status = _post(api, uid, "put", **body).get("status")
    if status == "need_data" and data is not None:
        encoded = base64.b64encode(data).decode("ascii")
        status = _post(api, uid, "put", **body, data=encoded).get("status")
    if status == "saved":
        return f"完成 · {name}"
    if status == "exists":
        return f"已有 · {name}"
    if status == "unavailable" or (status == "need_data" and data is None):
        return f"跳过 · {name} · 暂无可用的云端引用，未上传原件"
    raise ValueError("未确认备份状态。")


def backup(api, uid, files=(), local=None, library=False) -> list[str]:
    _account(api, uid)
    report = []
    if library:
        try:
            count = _post(api, uid, "library").get("count")
            if type(count) is not int or count < 0:
                raise ValueError("收录数量异常。")
            report.append(f"完成 · 云端投稿与订阅 · 处理 {count} 项")
        except (ApiError, OSError, ValueError) as exc:
            if _failed(report, "云端投稿与订阅", exc):
                return report

    if local is not None:
        try:
            for name, kind, fp, data in local_entries(*local):
                try:
                    if data is not None and identify(data) != (kind, fp):
                        raise ValueError("本机原件不匹配。")
                    report.append(_put(api, uid, name, kind, fp, data))
                except (ApiError, OSError, ValueError) as exc:
                    if _failed(report, name, exc):
                        return report
        except (OSError, ValueError):
            report.append("失败 · 本机库读取中断，请检查本机账号、库目录、原件和 2000 项上限。")

    for file in files:
        path = Path(file)
        try:
            if path.suffix.lower() not in KIND_EXT.values():
                raise ValueError("请选择蓝图文件。")
            data = _read(path)
            kind, fp = identify(data)
            if path.suffix.lower() != KIND_EXT[kind]:
                raise ValueError("扩展名不匹配。")
            # 通过文件选择器选中的同步副本也只能保存引用，不能当作本人投稿上传。
            synced = (SYNC_DIR_NAME in path.parts[:-1] or path.stem.startswith("[订阅]")
                      or path.stem.upper().endswith(f"[{fp[:8]}]"))
            report.append(_put(api, uid, path.stem, kind, fp, None if synced else data))
        except (ApiError, OSError, ValueError) as exc:
            if _failed(report, path.name, exc):
                return report
    return report or ["跳过 · 没有可备份的项目"]


def _existing(path):
    try:
        kind, fp = identify(_read(path))
        if path.suffix.lower() == KIND_EXT[kind]:
            return kind, fp
    except (OSError, ValueError):
        pass  # 不接管无法读取、损坏或链接到其他位置的文件。
    return None


def _download(api, uid, item):
    result = _post(api, uid, "restore", id=item["id"])
    status = result.get("status")
    if status in ("unavailable", "denied", "payment"):
        return {"unavailable": "云端原件不可用", "denied": "当前账号无权恢复",
                "payment": "需要先购买，未扣积分"}[status]
    encoded = result.get("data")
    if (status != "ok" or not isinstance(encoded, str)
            or not 0 < len(encoded) <= 4 * ((MAX_TEXT_BYTES + 2) // 3)):
        raise ValueError("恢复数据异常。")
    data = base64.b64decode(encoded, validate=True)
    if identify(data) != (item["kind"], item["fingerprint"]):
        raise ValueError("恢复数据不匹配。")
    return data


def _publish(directory, original, names, item, data):
    # 云端标题仅作为文件名候选。绝不使用远程路径或远程指定的扩展名。
    stem = safe_file_name(item["name"], 100).encode("utf-8")[:225].decode("utf-8", "ignore").rstrip(" .")
    if stem.partition(".")[0].rstrip().upper() in {"COM0", "LPT0"}:
        stem = "_" + stem
    ext = KIND_EXT[item["kind"]]
    for index in range(1, 10002):
        name = (stem if index == 1 else f"{stem} ({index})") + ext
        if name.casefold() in names:
            continue
        check_path(directory)
        if not os.path.samestat(directory.stat(), original):
            raise OSError("目标目录已改变。")
        target = directory / name
        try:
            paths.replace_file(target, data, overwrite=False)
        except FileExistsError:
            if _existing(target) == (item["kind"], item["fingerprint"]):
                return target, False
            continue
        names.add(name.casefold())
        return target, True
    raise OSError("目录中的重名文件过多。")


def restore(api, uid, items, directory: Path) -> list[str]:
    _account(api, uid)
    _validate(items)
    report = []
    directory = Path(directory)
    try:
        check_path(directory)
        original = directory.stat()
        names, existing = set(), {}
        for path in directory.iterdir():
            names.add(path.name.casefold())
            if path.suffix.lower() in KIND_EXT.values() and (key := _existing(path)):
                existing[key] = path
    except OSError:
        return ["失败 · 请选择可访问的普通目录，不能使用链接或目录联接。"]

    for item in items:
        name = item["name"]
        key = item["kind"], item["fingerprint"]
        try:
            previous = existing.get(key)
            # 引用必须重新订阅并核验授权，即使文件已经存在。
            if not item["reference"] and previous and _existing(previous) == key:
                report.append(f"已有 · {previous.name}")
                continue
            data = _download(api, uid, item)
            if isinstance(data, str):
                report.append(f"跳过 · {name} · {data}")
                continue
            if previous and _existing(previous) == key:
                report.append(f"已有 · {previous.name} · 已核对订阅")
                continue
            target, created = _publish(directory, original, names, item, data)
            existing[key] = target
            report.append(("完成 · " if created else "已有 · ") + target.name)
        except (ApiError, OSError, ValueError) as exc:
            if _failed(report, name, exc):
                break
    return report


def delete(api, uid, items) -> list[str]:
    _account(api, uid)
    _validate(items)
    report = []
    for item in items:
        try:
            if _post(api, uid, "delete", id=item["id"]).get("deleted") is not True:
                raise ValueError("未确认删除。")
            report.append(f"完成 · 已删除云端备份 · {item['name']}")
        except (ApiError, OSError, ValueError) as exc:
            if _failed(report, item["name"], exc):
                break
    return report
