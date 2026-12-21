"""Kenney 免费包里没有的课堂常用物件，用代码搭。

照 img2threejs（Apache-2.0，https://github.com/img2threejs/img2threejs）的做法：先让 wan2.7-image 画一张同一风格的参考图
（低多边形、纯色块，和 Kenney 的模型放在一起不突兀），再按“部件清单 → 粗形 → 结构 → 形体 → 颜色”一遍遍搭，
每遍在浏览器里截图和参考图对着改。没有用它那套逐步登记的工具（为精细游戏模型准备的，这些小道具用不上）。
参考图不进仓库；搭出来的和 Kenney 的一样存成 third_party/models/<名>.json（model_lib.pack），词卡里一样能转着看。

重建：python3 scripts/model_shapes.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import model_lib as ML

KIT = "代码搭（照 img2threejs 的做法）"


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rot(p, rx=0.0, ry=0.0, rz=0.0):
    x, y, z = p
    y, z = y * math.cos(rx) - z * math.sin(rx), y * math.sin(rx) + z * math.cos(rx)
    x, z = x * math.cos(ry) + z * math.sin(ry), -x * math.sin(ry) + z * math.cos(ry)
    x, y = x * math.cos(rz) - y * math.sin(rz), x * math.sin(rz) + y * math.cos(rz)
    return x, y, z


class Shape:
    """一个物件：一块块部件（每块自己的顶点和颜色），最后交给 model_lib.pack 归一化。"""

    def __init__(self):
        self.parts = []

    def tris(self, triangles, color, at=(0, 0, 0), rot=(0, 0, 0)):
        """triangles：[(p1, p2, p3)]；每个三角形自己的顶点（低多边形一面一色）。"""
        pts, index = [], []
        for tri in triangles:
            for p in tri:
                x, y, z = _rot(p, *rot)
                index.append(len(pts))
                pts.append((x + at[0], y + at[1], z + at[2]))
        rgb = [_rgb(color) if isinstance(color, str) else color] * len(pts)
        self.parts.append((pts, rgb, index))

    def box(self, size, color, at=(0, 0, 0), rot=(0, 0, 0)):
        w, h, d = (s / 2 for s in size)
        v = [(-w, -h, -d), (w, -h, -d), (w, h, -d), (-w, h, -d), (-w, -h, d), (w, -h, d), (w, h, d), (-w, h, d)]
        faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (3, 7, 6, 2), (0, 4, 7, 3), (1, 2, 6, 5)]
        self.tris([t for a, b, c, d in faces for t in ((v[a], v[b], v[c]), (v[a], v[c], v[d]))], color, at, rot)

    def cylinder(self, r_top, r_bottom, height, color, at=(0, 0, 0), rot=(0, 0, 0), segments=12, caps=True):
        """竖着（沿 y）的柱子/圆台/圆锥，中心在 at。"""
        h = height / 2
        ring = lambda r, y: [(r * math.cos(2 * math.pi * i / segments), y, r * math.sin(2 * math.pi * i / segments)) for i in range(segments)]
        top, bottom = ring(r_top, h), ring(r_bottom, -h)
        out = []
        for i in range(segments):
            j = (i + 1) % segments
            out += [(bottom[i], top[i], top[j]), (bottom[i], top[j], bottom[j])]
            if caps:
                out += [((0, h, 0), top[j], top[i]), ((0, -h, 0), bottom[i], bottom[j])]
        self.tris(out, color, at, rot)

    def sphere(self, r, color_of, at=(0, 0, 0), rot=(0, 0, 0), w=14, h=9):
        """低多边形球，color_of(纬度, 经度) 给每一面的颜色（地球仪的海和陆地）。"""
        def p(i, j):
            th, ph = math.pi * i / h, 2 * math.pi * j / w
            return (r * math.sin(th) * math.cos(ph), r * math.cos(th), r * math.sin(th) * math.sin(ph))
        for i in range(h):
            for j in range(w):
                quad = [p(i, j), p(i + 1, j), p(i + 1, j + 1), p(i, j + 1)]
                color = color_of(math.pi * (i + 0.5) / h, 2 * math.pi * (j + 0.5) / w)
                self.tris([(quad[0], quad[1], quad[2]), (quad[0], quad[2], quad[3])], color, at, rot)

    def arc(self, radius, start, end, thick, color, at=(0, 0, 0), rot=(0, 0, 0), steps=10):
        """一段弯条（xy 平面里的圆弧，用小方块接起来）：伞柄的钩、书包提手、地球仪的支架。"""
        for k in range(steps):
            a0 = start + (end - start) * k / steps
            a1 = start + (end - start) * (k + 1) / steps
            mid = (a0 + a1) / 2
            length = 2 * radius * math.sin(abs(a1 - a0) / 2) * 1.08
            c = _rot((radius * math.cos(mid), radius * math.sin(mid), 0), *rot)
            self.box((length, thick, thick), color, (c[0] + at[0], c[1] + at[1], c[2] + at[2]),
                     (rot[0], rot[1], rot[2] + mid + math.pi / 2))


# ── 十样东西：每样按参考图的部件来 ────────────────────────────────────
def blackboard(s: Shape):
    wood, green = "#8a5a32", "#2f5a45"
    s.box((2.0, 1.3, 0.08), wood, (0, 1.1, 0))                       # 木框
    s.box((1.84, 1.14, 0.1), green, (0, 1.1, 0.01))                  # 板面（比框凸一点）
    s.box((1.9, 0.06, 0.2), wood, (0, 0.47, 0.1))                    # 粉笔槽
    s.box((0.3, 0.045, 0.045), "#f4f4f0", (-0.25, 0.52, 0.12))       # 两支粉笔
    s.box((0.22, 0.045, 0.045), "#f4f4f0", (0.05, 0.52, 0.15), (0, 0.3, 0))
    for x in (-0.85, 0.85):                                          # 后面两条支腿
        s.box((0.07, 1.6, 0.07), wood, (x, 0.78, -0.28), (-0.35, 0, 0))


def schoolbag(s: Shape):
    red, dark, strap = "#d4524a", "#b8403a", "#a8362f"
    s.box((0.9, 0.95, 0.42), red, (0, 0.55, 0))                      # 包身
    s.cylinder(0.45, 0.45, 0.42, red, (0, 1.02, 0), (math.pi / 2, 0, 0), segments=16)   # 圆圆的顶
    s.box((0.72, 0.42, 0.16), dark, (0, 0.36, 0.27))                 # 前面的小口袋
    s.box((0.74, 0.12, 0.18), red, (0, 0.6, 0.27))                   # 口袋的盖
    s.arc(0.16, 0, math.pi, 0.05, strap, (0, 1.42, 0))               # 提手
    for x in (-0.25, 0.25):                                          # 背带
        s.box((0.1, 0.9, 0.05), strap, (x, 0.75, -0.26))
        s.box((0.1, 0.12, 0.2), strap, (x, 1.22, -0.18))


def pencil(s: Shape):
    tilt = (0, 0, -0.9)
    s.cylinder(0.12, 0.12, 1.6, "#f2c230", (0, 0, 0), tilt, segments=6)           # 六棱笔杆
    def along(d):   # 沿笔杆方向挪 d
        x, y, _ = _rot((0, d, 0), *tilt)
        return (x, y, 0)
    s.cylinder(0.0, 0.12, 0.34, "#e9c69c", along(0.97), tilt, segments=6)         # 削尖的木头
    s.cylinder(0.0, 0.04, 0.11, "#3a3a3a", along(1.09), tilt, segments=6)         # 铅芯
    s.cylinder(0.125, 0.125, 0.16, "#b9bfc6", along(-0.88), tilt, segments=12)     # 金属箍
    s.cylinder(0.12, 0.12, 0.2, "#f2a0b0", along(-1.06), tilt, segments=12)        # 橡皮头


def ruler(s: Shape):
    s.box((2.4, 0.05, 0.42), "#9fd3e6", (0, 0.025, 0))
    for k in range(25):
        long = k % 5 == 0
        s.box((0.018, 0.012, 0.14 if long else 0.08), "#2c3a44", (-1.1 + k * 0.09, 0.056, -0.21 + (0.07 if long else 0.04)))


def eraser(s: Shape):
    s.box((0.42, 0.34, 0.5), "#f3f3ef", (-0.32, 0.17, 0))
    s.box((0.62, 0.37, 0.53), "#4f87c5", (0.2, 0.185, 0))


def clock(s: Shape):
    face_z = (math.pi / 2, 0, 0)
    s.cylinder(1.0, 1.0, 0.22, "#d8473c", (0, 1.0, 0), face_z, segments=24)       # 红框
    s.cylinder(0.86, 0.86, 0.24, "#fbfbf8", (0, 1.0, 0.0), face_z, segments=24)   # 白表盘（前后各凸一点）
    for k in range(12):                                                           # 十二个刻度
        a = 2 * math.pi * k / 12
        s.box((0.06, 0.18 if k % 3 == 0 else 0.12, 0.03), "#2a2a2a", (0.72 * math.sin(a), 1.0 + 0.72 * math.cos(a), 0.125), (0, 0, -a))
    for k, length, width, z in ((10, 0.42, 0.07, 0.14), (2, 0.62, 0.05, 0.15)):   # 时针指 10、分针指 2（参考图的 10 点 10 分）
        a = 2 * math.pi * k / 12
        s.box((width, length, 0.03), "#2a2a2a", (length / 2 * math.sin(a), 1.0 + length / 2 * math.cos(a), z), (0, 0, -a))
    s.cylinder(0.06, 0.06, 0.06, "#2a2a2a", (0, 1.0, 0.15), face_z)


def globe(s: Shape):
    def land(th, ph):   # 固定的“大陆”花样（不随机，每次一样）
        v = math.sin(3 * ph + 1.3) * math.sin(2 * th) + 0.6 * math.sin(5 * ph - 2 * th + 0.4) + 0.25 * math.cos(7 * th + ph)
        return "#5aa65a" if v > 0.45 else "#3d7cc9"
    s.sphere(0.6, land, (0, 1.05, 0), (0, 0, 0.41), w=16, h=10)
    s.arc(0.7, -1.9, 1.9, 0.045, "#b9bfc6", (0, 1.05, 0), (0, 0, 0.41 + math.pi), steps=16)   # 弯支架
    s.cylinder(0.035, 0.035, 0.32, "#8e949a", (0, 0.3, 0))                                    # 立杆
    s.cylinder(0.32, 0.36, 0.1, "#6d7378", (0, 0.05, 0), segments=16)                         # 底座


def umbrella(s: Shape):
    n, r, top, rim = 8, 1.1, 1.75, 1.25
    tri = []
    for i in range(n):
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        p0 = (r * math.cos(a0), rim, r * math.sin(a0))
        p1 = (r * math.cos(a1), rim, r * math.sin(a1))
        mid = (r * 0.62 * math.cos((a0 + a1) / 2), top - 0.22, r * 0.62 * math.sin((a0 + a1) / 2))   # 伞面中间鼓一点
        s.tris([((0, top, 0), p0, mid), ((0, top, 0), mid, p1), (p0, p1, mid)], "#d9433b" if i % 2 == 0 else "#f6f3ee")
    s.cylinder(0.03, 0.03, 1.6, "#5b4636", (0, 0.95, 0))                              # 杆
    s.cylinder(0.04, 0.0, 0.12, "#5b4636", (0, top + 0.06, 0))                        # 顶尖
    s.arc(0.13, math.pi, 2 * math.pi, 0.06, "#7a4b2a", (0.13, 0.15, 0), steps=8)       # 弯钩手柄


def phone(s: Shape):
    s.box((0.58, 1.12, 0.08), "#1f2326", (0, 0.6, 0))
    s.box((0.5, 0.96, 0.085), "#5ab4f0", (0, 0.61, 0.004))
    s.box((0.12, 0.02, 0.087), "#3a3f44", (0, 1.1, 0.006))


def notebook(s: Shape):
    s.box((1.0, 1.36, 0.06), "#4f9a52", (0, 0.68, -0.09))   # 后封面
    s.box((1.0, 1.36, 0.06), "#4f9a52", (0, 0.68, 0.09))    # 前封面
    s.box((0.06, 1.36, 0.24), "#3f8243", (-0.5, 0.68, 0))    # 书脊
    s.box((0.94, 1.3, 0.13), "#fbfaf4", (0.02, 0.68, 0))     # 纸页


SHAPES = {"blackboard": blackboard, "schoolbag": schoolbag, "pencil": pencil, "ruler": ruler, "eraser": eraser,
          "clock": clock, "globe": globe, "umbrella": umbrella, "phone": phone, "notebook": notebook}


def build_all() -> list[str]:
    made = []
    for name, make in SHAPES.items():
        shape = Shape()
        make(shape)
        (ML.MODELS / f"{name}.json").write_text(json.dumps(ML.pack(name, KIT, shape.parts), separators=(",", ":")), encoding="utf8")
        made.append(name)
    return made


if __name__ == "__main__":
    print("搭好：", " ".join(build_all()))
