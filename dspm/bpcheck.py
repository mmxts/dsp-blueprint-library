"""读一张蓝图文本：验校验、拿元数据。给上传用，不写盘。"""

from __future__ import annotations

import base64
import gzip
import hashlib
import struct
import urllib.parse

from dspbp.codec import Blueprint, BlueprintError
from dspbp.md5f import md5f

PREFIX = "BLUEPRINT:"
DYSON_PREFIX = "DYBP:"
MECHA_MAGIC = b"DSPMechaAppearance"
MAX_TEXT_BYTES = 16 * 1024 * 1024


class BlueprintTextError(ValueError):
    """蓝图文本不合法。消息能直接给用户看。"""


def inspect_blueprint_text(text: str) -> dict:
    """校验一份蓝图文本并抽出能显示的元数据。

    返回：fingerprint(尾部 MD5F) / short_desc / long_desc / declared_author /
    game_version / header_version / data_version / buildings / bounds。
    """
    if not isinstance(text, str):
        raise BlueprintTextError("蓝图得是文本。")
    if len(text.encode("utf-8", errors="ignore")) > MAX_TEXT_BYTES:
        raise BlueprintTextError("蓝图太大了（超过 16MB），不收。")
    text = text.strip().lstrip("\ufeff").strip()
    if not text.startswith(PREFIX):
        raise BlueprintTextError("不是蓝图：开头没有 BLUEPRINT:")

    first = text.find('"', len(PREFIX))
    if first < 0:
        raise BlueprintTextError("蓝图格式不对：找不到数据段的引号。")
    last = len(text) - 33
    if last <= first or text[last] != '"':
        raise BlueprintTextError("蓝图格式不对：结尾没有校验段。")
    checksum = text[last + 1:].strip().upper()
    if len(checksum) != 32:
        raise BlueprintTextError("蓝图格式不对：尾部校验值长度不是 32。")
    expected = md5f(text[:last].encode("utf-8"))
    if checksum != expected.upper():
        raise BlueprintTextError("蓝图校验没过：文件被改过，或者不是游戏原样导出的蓝图。")

    parts = text[len(PREFIX):first].rstrip(",").split(",")
    if len(parts) < 11:
        raise BlueprintTextError("蓝图头部字段不全。")
    try:
        header_version = parts[0]
        game_version = parts[9]
        short_desc = urllib.parse.unquote(parts[10]).strip()
        if header_version == "0":
            long_desc = urllib.parse.unquote(parts[11]) if len(parts) > 11 else ""
            declared_author = ""
        else:
            declared_author = urllib.parse.unquote(parts[11]).strip() if len(parts) > 11 else ""
            long_desc = urllib.parse.unquote(parts[14]) if len(parts) > 14 else ""
    except Exception as exc:
        raise BlueprintTextError(f"蓝图头部读不出来：{exc}") from exc

    data_version = 0
    buildings = 0
    bounds = ""
    # 先按旧格式整份解析，能拿到建筑数和占地
    try:
        bp = Blueprint.parse(text, verify=False)
        data_version = bp.data_version
        buildings = len(bp.buildings)
        x0, y0, z0, x1, y1, z1 = bp.bounds()
        bounds = f"{x1 - x0:.2f} x {y1 - y0:.2f} x {z1 - z0:.2f}"
        if not short_desc:
            short_desc = bp.short_desc
        if not long_desc:
            long_desc = bp.long_desc
    except BlueprintError:
        # 数据体版本不支持（v2）也要能收：只读 gzip 开头的版本号
        try:
            raw = gzip.decompress(base64.b64decode(text[first + 1:last]))
            data_version = struct.unpack_from("<I", raw, 0)[0]
        except Exception as exc:
            raise BlueprintTextError(f"蓝图数据段解不开：{exc}") from exc
        if data_version == 1:
            raise BlueprintTextError("蓝图数据段是 v1，但解析失败（可能是被截断了）。")

    return {
        "fingerprint": checksum,
        "short_desc": short_desc,
        "long_desc": long_desc,
        "declared_author": declared_author,
        "game_version": game_version,
        "header_version": str(header_version),
        "data_version": int(data_version),
        "buildings": int(buildings),
        "bounds": bounds,
        "text": text,
    }


def inspect_dyson_text(text: str) -> dict:
    """戴森球（戴森壳 / 戴森云）蓝图，前缀 DYBP:。

    外层跟工厂蓝图一样：``DYBP:<头>,...\"<base64(gzip)>\"<32位 MD5F>``。
    头部第 2 段是游戏版本，第 4 段是戴森蓝图类型（3 = 太阳帆轨道）。
    """
    if not isinstance(text, str):
        raise BlueprintTextError("戴森球蓝图得是文本。")
    if len(text.encode("utf-8", errors="ignore")) > MAX_TEXT_BYTES:
        raise BlueprintTextError("蓝图太大了（超过 16MB），不收。")
    text = text.strip().lstrip("\ufeff").strip()
    if not text.startswith(DYSON_PREFIX):
        raise BlueprintTextError("不是戴森球蓝图：开头没有 DYBP:")
    first = text.find('"', len(DYSON_PREFIX))
    if first < 0:
        raise BlueprintTextError("戴森球蓝图格式不对：找不到数据段的引号。")
    last = len(text) - 33
    if last <= first or text[last] != '"':
        raise BlueprintTextError("戴森球蓝图格式不对：结尾没有校验段。")
    checksum = text[last + 1:].strip().upper()
    if len(checksum) != 32:
        raise BlueprintTextError("戴森球蓝图格式不对：尾部校验值长度不是 32。")
    expected = md5f(text[:last].encode("utf-8")).upper()
    if checksum != expected:
        raise BlueprintTextError("戴森球蓝图校验没过：文件被改过，或者不是游戏原样导出的。")
    parts = text[len(DYSON_PREFIX):first].rstrip(",").split(",")
    if len(parts) < 4:
        raise BlueprintTextError("戴森球蓝图头部字段不全。")
    try:
        header_version = parts[0]
        game_version = parts[2]
        dyson_type = int(parts[3])
        layer_count = int(parts[4]) if len(parts) > 4 and parts[4] != "" else 0
    except (ValueError, IndexError) as exc:
        raise BlueprintTextError("戴森球蓝图头部读不出来。") from exc
    # 数据段至少得能解压
    try:
        gzip.decompress(base64.b64decode(text[first + 1:last]))
    except Exception as exc:
        raise BlueprintTextError(f"戴森球蓝图数据段解不开：{exc}") from exc

    return {
        "fingerprint": checksum,
        "short_desc": "",
        "long_desc": "",
        "declared_author": "",
        "game_version": game_version,
        "header_version": str(header_version),
        "data_version": int(header_version) if str(header_version).isdigit() else 0,
        "buildings": 0,
        "bounds": "",
        "text": text,
        "dyson_type": dyson_type,
        "dyson_layers": layer_count,
    }


def inspect_mecha_bytes(data: bytes, file_name: str = "") -> dict:
    """机甲外观蓝图：游戏里是 ``Customize\\Mecha\\*.mecha`` 二进制文件。

    没有游戏自带的 MD5F 尾巴，指纹用整份文件的 SHA-256。
    """
    if not isinstance(data, (bytes, bytearray)):
        raise BlueprintTextError("机甲蓝图得是文件内容。")
    data = bytes(data)
    if len(data) > MAX_TEXT_BYTES:
        raise BlueprintTextError("机甲蓝图太大了（超过 16MB），不收。")
    # 文件最前面是 0x12（18，后面名字的长度），然后是 DSPMechaAppearance
    if not (data.startswith(b"\x12" + MECHA_MAGIC) or data.startswith(MECHA_MAGIC)):
        raise BlueprintTextError("不是机甲蓝图：.mecha 文件头不对（应该以 DSPMechaAppearance 开头）。")
    return {
        "fingerprint": hashlib.sha256(data).hexdigest().upper(),
        "short_desc": "",
        "long_desc": "",
        "declared_author": "",
        "game_version": "",
        "header_version": "",
        "data_version": 0,
        "buildings": 0,
        "bounds": "",
        "text": "",
    }
