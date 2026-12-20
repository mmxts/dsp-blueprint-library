"""蓝图校验用的 MD5F 变体。

游戏把标准 MD5 的初始向量和若干轮常量改掉了，标准哈希算出来的值对不上。
算法常量参考 dspbptk（GPL-3），这里用纯 Python 重写，便于本地校验。
"""

from __future__ import annotations

import enum


class Variant(enum.IntEnum):
    ORIGINAL = 0
    MD5F = 1


def _f(x: int, y: int, z: int) -> int:
    return (x & y) | (~x & z)


def _g(x: int, y: int, z: int) -> int:
    return (x & z) | (y & ~z)


def _h(x: int, y: int, z: int) -> int:
    return x ^ y ^ z


def _i(x: int, y: int, z: int) -> int:
    return y ^ (x | ~z)


def _rol(x: int, s: int) -> int:
    x &= 0xFFFFFFFF
    return ((x << s) | (x >> (32 - s))) & 0xFFFFFFFF


# (a, b, c, d, k, s, i, T, op)
_ROUND_OPS = [
    (0, 1, 2, 3, 0, 7, 1, 0xD76AA478, _f),
    (3, 0, 1, 2, 1, 12, 2, 0xE8C7B756, _f),
    (2, 3, 0, 1, 2, 17, 3, 0x242070DB, _f),
    (1, 2, 3, 0, 3, 22, 4, 0xC1BDCEEE, _f),
    (0, 1, 2, 3, 4, 7, 5, 0xF57C0FAF, _f),
    (3, 0, 1, 2, 5, 12, 6, 0x4787C62A, _f),
    (2, 3, 0, 1, 6, 17, 7, 0xA8304613, _f),
    (1, 2, 3, 0, 7, 22, 8, 0xFD469501, _f),
    (0, 1, 2, 3, 8, 7, 9, 0x698098D8, _f),
    (3, 0, 1, 2, 9, 12, 10, 0x8B44F7AF, _f),
    (2, 3, 0, 1, 10, 17, 11, 0xFFFF5BB1, _f),
    (1, 2, 3, 0, 11, 22, 12, 0x895CD7BE, _f),
    (0, 1, 2, 3, 12, 7, 13, 0x6B901122, _f),
    (3, 0, 1, 2, 13, 12, 14, 0xFD987193, _f),
    (2, 3, 0, 1, 14, 17, 15, 0xA679438E, _f),
    (1, 2, 3, 0, 15, 22, 16, 0x49B40821, _f),
    (0, 1, 2, 3, 1, 5, 17, 0xF61E2562, _g),
    (3, 0, 1, 2, 6, 9, 18, 0xC040B340, _g),
    (2, 3, 0, 1, 11, 14, 19, 0x265E5A51, _g),
    (1, 2, 3, 0, 0, 20, 20, 0xE9B6C7AA, _g),
    (0, 1, 2, 3, 5, 5, 21, 0xD62F105D, _g),
    (3, 0, 1, 2, 10, 9, 22, 0x02441453, _g),
    (2, 3, 0, 1, 15, 14, 23, 0xD8A1E681, _g),
    (1, 2, 3, 0, 4, 20, 24, 0xE7D3FBC8, _g),
    (0, 1, 2, 3, 9, 5, 25, 0x21E1CDE6, _g),
    (3, 0, 1, 2, 14, 9, 26, 0xC33707D6, _g),
    (2, 3, 0, 1, 3, 14, 27, 0xF4D50D87, _g),
    (1, 2, 3, 0, 8, 20, 28, 0x455A14ED, _g),
    (0, 1, 2, 3, 13, 5, 29, 0xA9E3E905, _g),
    (3, 0, 1, 2, 2, 9, 30, 0xFCEFA3F8, _g),
    (2, 3, 0, 1, 7, 14, 31, 0x676F02D9, _g),
    (1, 2, 3, 0, 12, 20, 32, 0x8D2A4C8A, _g),
    (0, 1, 2, 3, 5, 4, 33, 0xFFFA3942, _h),
    (3, 0, 1, 2, 8, 11, 34, 0x8771F681, _h),
    (2, 3, 0, 1, 11, 16, 35, 0x6D9D6122, _h),
    (1, 2, 3, 0, 14, 23, 36, 0xFDE5380C, _h),
    (0, 1, 2, 3, 1, 4, 37, 0xA4BEEA44, _h),
    (3, 0, 1, 2, 4, 11, 38, 0x4BDECFA9, _h),
    (2, 3, 0, 1, 7, 16, 39, 0xF6BB4B60, _h),
    (1, 2, 3, 0, 10, 23, 40, 0xBEBFBC70, _h),
    (0, 1, 2, 3, 13, 4, 41, 0x289B7EC6, _h),
    (3, 0, 1, 2, 0, 11, 42, 0xEAA127FA, _h),
    (2, 3, 0, 1, 3, 16, 43, 0xD4EF3085, _h),
    (1, 2, 3, 0, 6, 23, 44, 0x04881D05, _h),
    (0, 1, 2, 3, 9, 4, 45, 0xD9D4D039, _h),
    (3, 0, 1, 2, 12, 11, 46, 0xE6DB99E5, _h),
    (2, 3, 0, 1, 15, 16, 47, 0x1FA27CF8, _h),
    (1, 2, 3, 0, 2, 23, 48, 0xC4AC5665, _h),
    (0, 1, 2, 3, 0, 6, 49, 0xF4292244, _i),
    (3, 0, 1, 2, 7, 10, 50, 0x432AFF97, _i),
    (2, 3, 0, 1, 14, 15, 51, 0xAB9423A7, _i),
    (1, 2, 3, 0, 5, 21, 52, 0xFC93A039, _i),
    (0, 1, 2, 3, 12, 6, 53, 0x655B59C3, _i),
    (3, 0, 1, 2, 3, 10, 54, 0x8F0CCC92, _i),
    (2, 3, 0, 1, 10, 15, 55, 0xFFEFF47D, _i),
    (1, 2, 3, 0, 1, 21, 56, 0x85845DD1, _i),
    (0, 1, 2, 3, 8, 6, 57, 0x6FA87E4F, _i),
    (3, 0, 1, 2, 15, 10, 58, 0xFE2CE6E0, _i),
    (2, 3, 0, 1, 6, 15, 59, 0xA3014314, _i),
    (1, 2, 3, 0, 13, 21, 60, 0x4E0811A1, _i),
    (0, 1, 2, 3, 4, 6, 61, 0xF7537E82, _i),
    (3, 0, 1, 2, 11, 10, 62, 0xBD3AF235, _i),
    (2, 3, 0, 1, 2, 15, 63, 0x2AD7D2BB, _i),
    (1, 2, 3, 0, 9, 21, 64, 0xEB86D391, _i),
]

# MD5F 相对标准 MD5 被改掉的轮常量，下标是 op 序号（0 起）
_PATCHES = {
    1: 0xE8D7B756,
    6: 0xA8304623,
    12: 0x6B9F1122,
    15: 0x39B40821,
    19: 0xC9B6C7AA,
    21: 0x02443453,
    24: 0x21F1CDE6,
    27: 0x475A14ED,
}

_INIT = {
    Variant.ORIGINAL: (0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476),
    Variant.MD5F: (0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476),
}
# MD5F 的初始向量同样被改过（b、d 各有一个字节不同）
_INIT[Variant.MD5F] = (0x67452301, 0xEFDCAB89, 0x98BADCFE, 0x10325746)


class Md5f:
    """游戏蓝图校验用的哈希。用法同 hashlib。"""

    def __init__(self, variant: Variant = Variant.MD5F):
        self.variant = variant
        a, b, c, d = _INIT[variant]
        self._state = [a, b, c, d]
        self._buf = bytearray()
        self._len = 0
        self._digest: bytes | None = None

    def update(self, data: bytes) -> "Md5f":
        if self._digest is not None:
            raise ValueError("已结束，不能继续写入")
        self._len += len(data)
        self._buf += data
        while len(self._buf) >= 64:
            self._block(bytes(self._buf[:64]))
            del self._buf[:64]
        return self

    def _block(self, block: bytes) -> None:
        x = [int.from_bytes(block[4 * i:4 * i + 4], "little") for i in range(16)]
        st = list(self._state)
        for (a, b, c, d, k, s, i, t, op) in _ROUND_OPS:
            if self.variant == Variant.MD5F and i - 1 in _PATCHES:
                t = _PATCHES[i - 1]
            va, vb, vc, vd = st[a], st[b], st[c], st[d]
            st[a] = (vb + _rol((va + op(vb, vc, vd) + x[k] + t) & 0xFFFFFFFF, s)) & 0xFFFFFFFF
        self._state = [(self._state[j] + st[j]) & 0xFFFFFFFF for j in range(4)]

    def _finalize(self) -> None:
        if self._digest is not None:
            return
        pad = (64 - (self._len % 64) - 8) % 64
        if pad == 0:
            pad = 64
        tail = b"\x80" + b"\x00" * (pad - 1) + (self._len * 8).to_bytes(8, "little")
        buf = bytes(self._buf) + tail
        for i in range(0, len(buf), 64):
            self._block(buf[i:i + 64])
        self._buf = bytearray()
        self._digest = b"".join(v.to_bytes(4, "little") for v in self._state)

    def digest(self) -> bytes:
        self._finalize()
        return self._digest  # type: ignore[return-value]

    def hexdigest(self) -> str:
        return self.digest().hex()


def md5f(data: bytes) -> str:
    """直接算一段字节的 MD5F 大写十六进制。"""
    return Md5f().update(data).hexdigest().upper()
