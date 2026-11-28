"""Anvil region files (r.<rx>.<rz>.mca): 32x32 chunks, each stored compressed in 4 KiB sectors.
Header: 1024 location entries (3-byte sector offset + 1-byte sector count), then 1024
timestamps. Chunk payload: 4-byte length, 1-byte compression type, data.
Compression: 1 gzip, 2 zlib, 3 none, 4 LZ4 (needs the lz4 package), 127 custom (unsupported);
+128 means the chunk is stored in an external c.<x>.<z>.mcc file next to the region."""
import gzip
import pathlib
import re
import struct
import zlib

from . import nbt

NAME = re.compile(r"r\.(-?\d+)\.(-?\d+)\.mca$")


def region_coords(path) -> tuple[int, int]:
    m = NAME.search(str(path))
    if not m:
        raise ValueError(f"not a region file name: {path}")
    return int(m.group(1)), int(m.group(2))


def _decompress(kind: int, data: bytes) -> bytes:
    if kind == 2:
        return zlib.decompress(data)
    if kind == 1:
        return gzip.decompress(data)
    if kind == 3:
        return data
    if kind == 4:
        import lz4.block   # optional; servers set region-file-compression=lz4 rarely
        return lz4.block.decompress(data, uncompressed_size=-1)
    raise ValueError(f"unsupported chunk compression {kind}")


def chunks(path):
    """Yield (local_x, local_z, timestamp, chunk_nbt) for every chunk stored in the region."""
    path = pathlib.Path(path)
    data = path.read_bytes()
    if len(data) < 8192:
        return
    for idx in range(1024):
        off = int.from_bytes(data[idx * 4:idx * 4 + 3], "big")
        count = data[idx * 4 + 3]
        if off == 0 or count == 0:
            continue
        ts = struct.unpack_from(">I", data, 4096 + idx * 4)[0]
        start = off * 4096
        length = struct.unpack_from(">I", data, start)[0]
        kind = data[start + 4]
        if kind & 128:
            ext = path.with_name(f"c.{(region_coords(path)[0] << 5) + (idx & 31)}.{(region_coords(path)[1] << 5) + (idx >> 5)}.mcc")
            raw = ext.read_bytes() if ext.exists() else None
            if raw is None:
                continue
            kind &= 127
        else:
            raw = data[start + 5:start + 4 + length]
        try:
            yield idx & 31, idx >> 5, ts, nbt.load(_decompress(kind, raw))
        except Exception:      # a damaged chunk should not stop the map
            continue
