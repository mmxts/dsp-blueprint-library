"""戴森球计划蓝图文件（BLUEPRINT:...）的解析与序列化。

外层格式：
    BLUEPRINT:<字段...>,<长描述>"<base64(gzip(数据体))>"<MD5F 校验>
数据体（version 1）：
    header(29) + areas(14 * n) + 建筑数(4) + buildings(61 * n + 4 * 参数数)

坐标单位是格，允许亚格偏移；yaw 单位是度。
"""

from __future__ import annotations

import base64
import datetime
import gzip
import struct
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from .md5f import md5f

PREFIX = "BLUEPRINT:"
_EPOCH = datetime.datetime(1, 1, 1)

_HDR = struct.Struct("<LLLLLLLB")
_AREA = struct.Struct("<bbHHHHHH")
_BLD = struct.Struct("<LbffffffffHHLLbbbbbbHHH")

NO_LINK = 0xFFFFFFFF


class BlueprintError(ValueError):
    """蓝图内容不合法。"""


@dataclass
class Area:
    index: int = 0
    parent_index: int = -1
    tropic_anchor: int = 0
    area_segments: int = 200
    anchor_x: int = 0
    anchor_y: int = 0
    width: int = 1
    height: int = 1


@dataclass
class Building:
    index: int = 0
    area_index: int = 0
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    x2: float | None = None
    y2: float | None = None
    z2: float | None = None
    yaw: float = 0.0
    yaw2: float = 0.0
    item_id: int = 0
    model_index: int = 0
    output_object_index: int = NO_LINK
    input_object_index: int = NO_LINK
    output_to_slot: int = 0
    input_from_slot: int = 0
    output_from_slot: int = 0
    input_to_slot: int = 0
    output_offset: int = 0
    input_offset: int = 0
    recipe_id: int = 0
    filter_id: int = 0
    parameters: list[int] = field(default_factory=list)

    def _anchor2(self) -> tuple[float, float, float]:
        return (
            self.x if self.x2 is None else self.x2,
            self.y if self.y2 is None else self.y2,
            self.z if self.z2 is None else self.z2,
        )

    def shift(self, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> None:
        self.x += dx
        self.y += dy
        self.z += dz
        self.x2, self.y2, self.z2 = self._anchor2()
        self.x2 += dx
        self.y2 += dy
        self.z2 += dz


@dataclass
class Blueprint:
    layout: int = 22
    icons: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    timestamp: datetime.datetime = field(default_factory=datetime.datetime.now)
    game_version: str = "0.10.28.21014"
    short_desc: str = ""
    long_desc: str = ""
    data_version: int = 1
    cursor_x: int = 0
    cursor_y: int = 0
    cursor_target_area: int = 0
    dragbox_x: int = 1
    dragbox_y: int = 1
    primary_area_index: int = 0
    areas: list[Area] = field(default_factory=list)
    buildings: list[Building] = field(default_factory=list)
    raw_header_version: str = "0"

    # ---------- 解析 ----------

    @classmethod
    def parse(cls, text: str, verify: bool = True) -> "Blueprint":
        text = text.strip()
        if not text.startswith(PREFIX):
            raise BlueprintError("不是蓝图文件（缺少 BLUEPRINT: 前缀）")

        first = text.index('"', len(PREFIX))
        last = len(text) - 33
        if last <= first or text[last] != '"':
            raise BlueprintError("找不到尾部校验段")
        if verify:
            expect = md5f(text[:last].encode("utf-8"))
            if text[last + 1:] != expect:
                raise BlueprintError("校验不匹配，文件被改动过或不是游戏原格式")

        head_text = text[len(PREFIX):first].rstrip(",")
        parts = head_text.split(",")
        if len(parts) < 11:
            raise BlueprintError(f"头部字段不足：{len(parts)}")

        raw_ver = parts[0]
        layout = int(parts[1])
        icons = [int(v) for v in parts[2:7]]
        ts_ticks = int(parts[8])
        game_version = parts[9]
        short_desc = urllib.parse.unquote(parts[10])
        if raw_ver == "0":
            long_desc = urllib.parse.unquote(parts[11]) if len(parts) > 11 else ""
        else:
            # 新头部多了 作者、自定义版本、外部字段、描述
            long_desc = urllib.parse.unquote(parts[14]) if len(parts) > 14 else ""

        compressed = base64.b64decode(text[first + 1:last])
        data = gzip.decompress(compressed)

        pos = 0
        (version, cx, cy, cta, dbx, dby, pa, area_count) = _HDR.unpack_from(data, pos)
        pos += _HDR.size
        if version >= 2:
            raise BlueprintError(
                f"数据体版本 {version} 还不支持（新版有 patch 和地基改造段），"
                "需要先补齐格式实现"
            )

        areas = []
        for _ in range(area_count):
            idx, parent, anchor, segs, ax, ay, w, h = _AREA.unpack_from(data, pos)
            pos += _AREA.size
            areas.append(Area(idx, parent, anchor, segs, ax, ay, w, h))

        (count,) = struct.unpack_from("<L", data, pos)
        pos += 4

        buildings = []
        for _ in range(count):
            (index, area_index, x, y, z, x2, y2, z2, yaw, yaw2,
             item_id, model_index, out_idx, in_idx,
             out_to_slot, in_from_slot, out_from_slot, in_to_slot,
             out_offset, in_offset, recipe_id, filter_id, param_count) = _BLD.unpack_from(data, pos)
            pos += _BLD.size
            params = list(struct.unpack_from(f"<{param_count}L", data, pos)) if param_count else []
            pos += 4 * param_count
            buildings.append(Building(
                index=index, area_index=area_index,
                x=x, y=y, z=z, x2=x2, y2=y2, z2=z2, yaw=yaw, yaw2=yaw2,
                item_id=item_id, model_index=model_index,
                output_object_index=out_idx, input_object_index=in_idx,
                output_to_slot=out_to_slot, input_from_slot=in_from_slot,
                output_from_slot=out_from_slot, input_to_slot=in_to_slot,
                output_offset=out_offset, input_offset=in_offset,
                recipe_id=recipe_id, filter_id=filter_id, parameters=params,
            ))

        return cls(
            layout=layout, icons=icons, timestamp=_EPOCH + datetime.timedelta(
                microseconds=ts_ticks // 10),
            game_version=game_version, short_desc=short_desc, long_desc=long_desc,
            data_version=version, cursor_x=cx, cursor_y=cy, cursor_target_area=cta,
            dragbox_x=dbx, dragbox_y=dby, primary_area_index=pa,
            areas=areas, buildings=buildings, raw_header_version=raw_ver,
        )

    # ---------- 序列化 ----------

    def build_data(self) -> bytes:
        out = bytearray()
        out += _HDR.pack(self.data_version, self.cursor_x, self.cursor_y,
                         self.cursor_target_area, self.dragbox_x, self.dragbox_y,
                         self.primary_area_index, len(self.areas))
        for a in self.areas:
            out += _AREA.pack(a.index, a.parent_index, a.tropic_anchor, a.area_segments,
                              a.anchor_x, a.anchor_y, a.width, a.height)
        out += struct.pack("<L", len(self.buildings))
        for b in self.buildings:
            ax2, ay2, az2 = b._anchor2()
            out += _BLD.pack(
                b.index, b.area_index, b.x, b.y, b.z, ax2, ay2, az2, b.yaw, b.yaw2,
                b.item_id, b.model_index, b.output_object_index, b.input_object_index,
                b.output_to_slot, b.input_from_slot, b.output_from_slot, b.input_to_slot,
                b.output_offset, b.input_offset, b.recipe_id, b.filter_id, len(b.parameters),
            )
            for p in b.parameters:
                out += struct.pack("<L", p & 0xFFFFFFFF)
        return bytes(out)

    def serialize(self) -> str:
        ticks = int((self.timestamp - _EPOCH).total_seconds() * 10_000_000)
        icons = ",".join(str(i) for i in self.icons)
        head = (
            f"{PREFIX}{self.raw_header_version},{self.layout},{icons},0,{ticks},"
            f"{self.game_version},{urllib.parse.quote(self.short_desc)},"
            f"{urllib.parse.quote(self.long_desc)}"
        )
        data = gzip.compress(self.build_data(), mtime=0)
        b64 = base64.b64encode(data).decode("ascii")
        body = head + '"' + b64
        return body + '"' + md5f(body.encode("utf-8"))

    # ---------- 文件 ----------

    @classmethod
    def read_file(cls, path: str, verify: bool = True) -> "Blueprint":
        with open(path, encoding="utf-8") as f:
            return cls.parse(f.read(), verify=verify)

    def write_file(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.serialize())

    # ---------- 辅助 ----------

    def bounds(self) -> tuple[float, float, float, float, float, float]:
        if not self.buildings:
            return (0, 0, 0, 0, 0, 0)
        xs = [b.x for b in self.buildings]
        ys = [b.y for b in self.buildings]
        zs = [b.z for b in self.buildings]
        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    def summary(self) -> dict[str, Any]:
        import collections
        cnt = collections.Counter(b.item_id for b in self.buildings)
        x0, y0, z0, x1, y1, z1 = self.bounds()
        return {
            "名称": self.short_desc,
            "游戏版本": self.game_version,
            "数据版本": self.data_version,
            "生成时间": self.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "区域数": len(self.areas),
            "建筑数": len(self.buildings),
            "包围盒": f"{x1 - x0:.2f} x {y1 - y0:.2f} x {z1 - z0:.2f}",
            "类型分布": dict(cnt.most_common(12)),
        }
