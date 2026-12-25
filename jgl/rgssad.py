"""RGSSAD / RGSS2A 归档读写（RPG Maker XP / VX）。

格式参考 https://github.com/luxrck/rgssad 的 open_rgssad / write_entries_rgssad / Coder::copy：
  - 头 8 字节: b"RGSSAD\\x00" + version(1|2)
  - magic = 0xDEADCAFE
  - 每个条目:
      name_len ^ magic; magic = magic*7+3
      每个文件名字节 ^ (magic & 0xFF); magic = magic*7+3   (逐字节)
      size ^ magic; magic = magic*7+3
      数据: 每个 4 字节小端字 ^ magic, 然后 magic = magic*7+3;
            末尾不足 4 字节部分 ^ magic 对应小端字节, 不再推进 magic
"""
from __future__ import annotations

import os
import struct
from typing import Dict, Iterable, List, Tuple

MASK = 0xFFFFFFFF
INIT_MAGIC = 0xDEADCAFE
HEADER_BYTES = 8


class RGSSADError(Exception):
    pass


def _advance(magic: int) -> Tuple[int, int]:
    return magic, (magic * 7 + 3) & MASK


def _xor_data(data: bytes, magic: int) -> Tuple[bytes, int]:
    n = len(data)
    out = bytearray(data)
    i = 0
    full = n - (n % 4)
    for off in range(0, full, 4):
        w = struct.unpack_from("<I", out, off)[0]
        w ^= magic
        struct.pack_into("<I", out, off, w)
        magic = (magic * 7 + 3) & MASK
    if full < n:
        m = magic
        for j in range(n - full):
            out[full + j] ^= (m >> (8 * j)) & 0xFF
    return bytes(out), magic


def read_archive(path: str) -> List[Tuple[str, bytes]]:
    """返回 [(name, data)]，name 用 / 分隔。"""
    with open(path, "rb") as f:
        blob = f.read()
    if len(blob) < HEADER_BYTES or blob[:7] != b"RGSSAD\x00":
        raise RGSSADError("不是 RGSSAD 归档")
    version = blob[7]
    if version not in (1, 2):
        raise RGSSADError(f"不支持的 RGSSAD 版本 {version}（仅支持 1/2，即 XP/VX）")
    magic = INIT_MAGIC
    pos = HEADER_BYTES
    entries: List[Tuple[str, bytes]] = []
    n = len(blob)
    while pos < n:
        if pos + 4 > n:
            raise RGSSADError(f"归档截断：offset={pos}")
        name_len = struct.unpack_from("<I", blob, pos)[0] ^ magic
        pos += 4
        magic = (magic * 7 + 3) & MASK
        if name_len > 4096 or pos + name_len + 4 > n:
            raise RGSSADError(f"条目损坏：offset={pos} name_len={name_len}")
        name_b = bytearray(blob[pos:pos + name_len])
        pos += name_len
        for i in range(name_len):
            name_b[i] ^= magic & 0xFF
            magic = (magic * 7 + 3) & MASK
        name = name_b.decode("utf-8", errors="replace")
        size = struct.unpack_from("<I", blob, pos)[0] ^ magic
        pos += 4
        magic = (magic * 7 + 3) & MASK
        if pos + size > n:
            raise RGSSADError(f"条目 {name} 数据越界：offset={pos} size={size}")
        # 数据区用自己的局部 magic（从当前的 magic 开始推进），不改变头部解析用的 magic
        data, _ = _xor_data(blob[pos:pos + size], magic)
        pos += size
        entries.append((name, data))
    return entries


def build_archive(entries: Iterable[Tuple[str, bytes]], version: int = 1) -> bytes:
    """把 [(name, data)] 重新打包为 RGSSAD 字节串。"""
    if version not in (1, 2):
        raise RGSSADError("仅支持写入版本 1/2")
    out = bytearray(b"RGSSAD\x00" + bytes([version]))
    magic = INIT_MAGIC
    for name, data in entries:
        nb = name.encode("utf-8")
        out += struct.pack("<I", len(nb) ^ magic)
        magic = (magic * 7 + 3) & MASK
        enc = bytearray(nb)
        for i in range(len(enc)):
            enc[i] ^= magic & 0xFF
            magic = (magic * 7 + 3) & MASK
        out += enc
        out += struct.pack("<I", len(data) ^ magic)
        magic = (magic * 7 + 3) & MASK
        enc_data, _ = _xor_data(data, magic)
        out += enc_data
    return bytes(out)


def extract_to(path: str, out_dir: str) -> List[Tuple[str, int]]:
    """解包到 out_dir；返回 [(name, size)]。"""
    entries = read_archive(path)
    for name, data in entries:
        rel = name.replace("\\", "/").replace("/", os.sep)
        dest = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
    return [(name, len(data)) for name, data in entries]
