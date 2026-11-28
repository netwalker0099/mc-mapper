"""Minimal NBT reader (big-endian, Java edition). Returns plain Python values:
compound -> dict, list -> list, byte/short/int/long -> int, float/double -> float,
string -> str, byte array -> bytes, int array -> list[int], long array -> array('q')."""
import array
import struct
import sys

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)


class Reader:
    __slots__ = ("b", "i")

    def __init__(self, data: bytes):
        self.b = data
        self.i = 0

    def take(self, n):
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u(self, fmt, n):
        v = struct.unpack_from(fmt, self.b, self.i)[0]
        self.i += n
        return v

    def string(self):
        n = self.u(">H", 2)
        return self.take(n).decode("utf-8", "replace")

    def payload(self, t):
        if t == COMPOUND:
            out = {}
            while True:
                tt = self.b[self.i]
                self.i += 1
                if tt == END:
                    return out
                name = self.string()
                out[name] = self.payload(tt)
        if t == BYTE:
            return self.u(">b", 1)
        if t == SHORT:
            return self.u(">h", 2)
        if t == INT:
            return self.u(">i", 4)
        if t == LONG:
            return self.u(">q", 8)
        if t == FLOAT:
            return self.u(">f", 4)
        if t == DOUBLE:
            return self.u(">d", 8)
        if t == STRING:
            return self.string()
        if t == LIST:
            et = self.b[self.i]
            self.i += 1
            n = self.u(">i", 4)
            return [self.payload(et) for _ in range(n)] if n > 0 else []
        if t == BYTE_ARRAY:
            return bytes(self.take(self.u(">i", 4)))
        if t == INT_ARRAY:
            n = self.u(">i", 4)
            a = array.array("i", self.take(4 * n))
            if sys.byteorder == "little":
                a.byteswap()
            return list(a)
        if t == LONG_ARRAY:
            n = self.u(">i", 4)
            a = array.array("q", self.take(8 * n))
            if sys.byteorder == "little":
                a.byteswap()
            return a
        raise ValueError(f"unknown NBT tag {t} at {self.i}")


def load(data: bytes) -> dict:
    """Parse a root tag (normally an unnamed compound)."""
    r = Reader(data)
    t = r.b[0]
    r.i = 1
    r.string()                      # root name (usually empty)
    return r.payload(t)
