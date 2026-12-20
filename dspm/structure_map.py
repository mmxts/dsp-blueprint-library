"""从蓝图代码里的建筑坐标生成俯视结构图（实验，2026-12-19）。

数据来自 dspbp.Blueprint.parse(text).buildings：x / y 是地面坐标，z 是高度层，
item_id 用 DSQ data.js 的 GAME_ITEM_IDS 映射成中文名。
先做 2D 投影：x 横向、y 纵向；z>0 的建筑用浅色空心圈标出（会有重叠，图底注明）。
"""
from __future__ import annotations

import collections
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .item_ids import ITEM_NAMES

COLORS = ["#e7b36a", "#74d8c7", "#b8a6d9", "#7cd7a6", "#e8968d",
          "#8ab6e8", "#f0d98a", "#9ccecc"]
DEFAULT_COLOR = "#3f5a66"


def _font(size: int, bold: bool = False):
    names = (["msyhbd.ttc", "msyh.ttc"] if bold else ["msyh.ttc", "msyhbd.ttc"])
    for n in names:
        try:
            return ImageFont.truetype(r"C:\Windows\Fonts" + "\\" + n, size)
        except Exception:
            pass
    return ImageFont.load_default()


def render_structure_map(bp, title: str = "", width: int = 1480,
                         height: int = 920) -> Image.Image:
    """画一张 1480×920 的深色俯视结构图；bp 需是 dspbp.Blueprint。"""
    img = Image.new("RGB", (width, height), (6, 17, 24))
    d = ImageDraw.Draw(img)
    f_title = _font(34, True)
    f_sub = _font(17)
    f_small = _font(15)

    d.text((28, 20), title or "蓝图结构图", font=f_title, fill=(232, 242, 238))
    d.text((30, 67), "由蓝图代码自动生成：dspbp.Blueprint.parse → buildings[x, y, z, item_id] · 俯视图（x 横 / y 纵）",
           font=f_sub, fill=(136, 164, 173))

    blds = list(getattr(bp, "buildings", []) or [])
    if not blds:
        d.text((40, 160), "没有建筑可画（这个蓝图可能不是工厂类）。", font=f_sub, fill=(150, 170, 170))
        return img

    xs = [b.x for b in blds]
    ys = [b.y for b in blds]
    zs = [b.z for b in blds]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    spanx = max(1.0, maxx - minx)
    spany = max(1.0, maxy - miny)
    pad = max(0.6, max(spanx, spany) * 0.025)
    minx -= pad; maxx += pad; miny -= pad; maxy += pad

    px0, py0 = 30, 100
    px1, py1 = width - 330, height - 46
    plotw, ploth = px1 - px0, py1 - py0
    scale = min(plotw / (maxx - minx), ploth / (maxy - miny))
    ox = px0 + (plotw - (maxx - minx) * scale) / 2
    oy = py1 - (ploth - (maxy - miny) * scale) / 2

    def to_px(x, y):
        return ox + (x - minx) * scale, oy - (y - miny) * scale

    # 背景网格（每 1 个单位）
    import math
    gx0 = math.floor(minx); gx1 = math.ceil(maxx)
    gy0 = math.floor(miny); gy1 = math.ceil(maxy)
    for gx in range(gx0, gx1 + 1):
        x, _ = to_px(gx, miny)
        d.line([(x, py0), (x, py1)], fill=(15, 34, 43), width=1)
    for gy in range(gy0, gy1 + 1):
        _, y = to_px(minx, gy)
        d.line([(px0, y), (px1, y)], fill=(15, 34, 43), width=1)
    d.rectangle([px0, py0, px1, py1], outline=(35, 71, 82), width=1)

    cnt = collections.Counter(b.item_id for b in blds)
    top_ids = [i for i, _ in cnt.most_common(8)]
    colors = {iid: COLORS[j % len(COLORS)] for j, iid in enumerate(top_ids)}

    belt_ids = {2001, 2002, 2003}
    sorter_ids = {2011, 2012, 2013, 2014}
    import math

    # 先画底层，再画高层；z>0 加一个浅色外圈
    for b in sorted(blds, key=lambda bb: (bb.z, bb.y, bb.x)):
        cx, cy = to_px(b.x, b.y)
        col = colors.get(b.item_id, DEFAULT_COLOR)
        if b.item_id in belt_ids:
            # 传送带：按 yaw 画一小段朝向线，能看出走带方向
            ang = math.radians(b.yaw)
            ax, ay = to_px(b.x - math.cos(ang) * 0.42, b.y - math.sin(ang) * 0.42)
            bx, by = to_px(b.x + math.cos(ang) * 0.42, b.y + math.sin(ang) * 0.42)
            d.line([(ax, ay), (bx, by)], fill=col, width=max(2, int(scale * 0.14)))
        elif b.item_id in sorter_ids and b.x2 is not None and b.y2 is not None:
            # 分拣器：代码里有起点 (x,y) 和终点 (x2,y2)
            ax, ay = to_px(b.x, b.y); bx, by = to_px(b.x2, b.y2)
            d.line([(ax, ay), (bx, by)], fill=col, width=max(1, int(scale * 0.07)))
        else:
            r = max(2.0, min(scale * 0.44, 28.0))
            d.rectangle([cx - r, cy - r, cx + r, cy + r], fill=col)
        if b.z > 0.2:
            r = max(3.0, min(scale * 0.58, 31.0)) if b.z > 0.2 else max(1.15, min(5.5, scale * 0.42))
            rr = r + max(1.0, r * 0.45)
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                      outline=(210, 236, 226), width=1)

    # 右侧图例
    lx = width - 296
    ly = 102
    d.text((lx, ly), "图例 · 建筑类型", font=_font(22, True), fill=(232, 242, 238))
    ly += 38
    for iid, n in cnt.most_common(10):
        name = ITEM_NAMES.get(iid, f"item#{iid}")
        d.rectangle([lx, ly + 3, lx + 15, ly + 18],
                    fill=colors.get(iid, DEFAULT_COLOR))
        d.text((lx + 25, ly - 1), f"{name}  × {n}", font=f_small, fill=(190, 213, 211))
        ly += 27
    other = sum(n for iid, n in cnt.items() if iid not in top_ids)
    if other:
        d.rectangle([lx, ly + 3, lx + 15, ly + 18], fill=DEFAULT_COLOR)
        d.text((lx + 25, ly - 1), f"其他 {other}", font=f_small, fill=(170, 193, 192))
        ly += 30

    ly += 10
    d.text((lx, ly), f"建筑 {len(blds)} 座", font=f_sub, fill=(225, 238, 233)); ly += 28
    d.text((lx, ly), f"占地 {spanx:.1f} × {spany:.1f} 格", font=f_sub,
           fill=(225, 238, 233)); ly += 28
    zcount = sum(1 for z in zs if z > 0.2)
    d.text((lx, ly), f"z>0 的建筑 {zcount} 座", font=f_sub, fill=(225, 238, 233)); ly += 28
    d.text((lx, ly), f"z 层数 {len(set(round(z, 1) for z in zs))}", font=f_sub,
           fill=(225, 238, 233)); ly += 38

    if zcount:
        d.multiline_text((lx, ly), "白色圈 = 高层(z>0)\n俯视投影会重叠，\n分层要到下一步再做。",
                         font=f_small, fill=(148, 180, 178), spacing=5)
        ly += 72
    d.text((lx, ly + 16), "位置来自蓝图代码；未按占地轮廓渲染", font=f_small,
           fill=(104, 137, 145))
    d.text((30, height - 28), "方块=建筑 · 短粗线=传送带方向 · 细线=分拣器起终点；占地轮廓未按真实尺寸，仅作结构预览。",
           font=f_small, fill=(90, 124, 132))
    return img
