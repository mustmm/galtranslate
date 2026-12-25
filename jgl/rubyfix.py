"""rubymarshal Writer 的对象引用表修正版。

问题：rubymarshal（1.2.x）的 Writer 只对 list/dict/RubyObject/UserDef/UsrMarshal/RubyString
登记对象引用表，但 Reader 还会把 STRING（Python str/bytes）、FLOAT、CLASS、MODULE、BIGNUM、
REGEXP 等记进 objects 表。于是只要数据里出现过字符串等对象，Writer 写出的 `@`（TYPE_LINK）
索引就会与 Reader 的表错位，导致往返后对象被错误地指向别的对象（实测 XP 地图数据 4 个文件
深度比较不一致）。这个 SafeWriter 让 Writer 的登记规则与 Reader 完全一致，往返后的数据
与原始语义等价（字节可能不同，因为字符串/整数的去重方式不同）。
"""
from __future__ import annotations

import math
import re as _re

from rubymarshal.classes import Module, RubyObject, RubyString, UserDef, UsrMarshal
from rubymarshal.constants import (
    TYPE_ARRAY, TYPE_BIGNUM, TYPE_CLASS, TYPE_FIXNUM, TYPE_FLOAT, TYPE_HASH, TYPE_IVAR,
    TYPE_LINK, TYPE_MODULE, TYPE_OBJECT, TYPE_REGEXP, TYPE_STRING, TYPE_SYMBOL,
    TYPE_SYMLINK, TYPE_USERDEF, TYPE_USRMARSHAL,
)
from rubymarshal.writer import Writer
from rubymarshal.utils import write_ubyte

_re_class = _re.compile("").__class__
_simple_float_re = _re.compile(r"^\d+\.\d*0+$")


class SafeWriter(Writer):
    # ---- 不登记对象的底层写入 ----

    def _emit_string_raw(self, b: bytes):
        self.fd.write(TYPE_STRING)
        self.write_long(len(b))
        self.fd.write(b)

    # ---- 与 Reader 对象表一致的写入方法 ----

    def write_string(self, obj):
        if self.must_write(obj):
            b = obj.encode("utf-8")
            self.fd.write(TYPE_IVAR)
            self._emit_string_raw(b)
            self.write_long(1)
            self.write(Symbol("E"))
            self.write(True)

    def write_bytes(self, obj):
        if self.must_write(obj):
            self._emit_string_raw(obj)

    def write_ruby_string(self, obj):
        if self.must_write(obj):
            encoding = "utf-8"
            attributes = dict(obj.attributes)
            if "E" in attributes and not attributes["E"]:
                encoding = "latin-1"
            elif "encoding" in attributes:
                encoding = attributes["encoding"].decode()
            else:
                attributes["E"] = True
            encoded = obj.encode(encoding)
            self.fd.write(TYPE_IVAR)
            self._emit_string_raw(encoded)
            self.write_attributes(attributes)

    def write_float(self, obj):
        if self.must_write(obj):
            s = "%.20g" % obj
            if _simple_float_re.match(s):
                while s.endswith("0"):
                    s = s[:-1]
            b = s.encode("utf-8")
            self.fd.write(TYPE_FLOAT)
            self.write_long(len(b))
            self.fd.write(b)

    def write_int(self, obj):
        if obj.bit_length() <= 40:
            self.fd.write(TYPE_FIXNUM)
            self.write_long(obj)
            return
        if self.must_write(obj):
            self.fd.write(TYPE_BIGNUM)
            is_neg = obj < 0
            self.fd.write(b"-" if is_neg else b"+")
            v = abs(obj)
            size = int(math.ceil(v.bit_length() / 16.0))
            self.write_long(size)
            for _ in range(size):
                self.write_short(v % 65536)
                v //= 65536

    def write_class(self, obj):
        if self.must_write(obj):
            self.fd.write(TYPE_CLASS)
            b = obj.ruby_class_name.encode()
            self.write_long(len(b))
            self.fd.write(b)

    def write_module(self, obj):
        if self.must_write(obj):
            self.fd.write(TYPE_MODULE)
            b = obj.ruby_class_name.encode()
            self.write_long(len(b))
            self.fd.write(b)

    def write_regexp(self, obj):
        if self.must_write(obj):
            flags = 0
            if obj.flags & _re.IGNORECASE:
                flags += 1
            if obj.flags & _re.MULTILINE:
                flags += 4
            self.fd.write(TYPE_IVAR)
            self.fd.write(TYPE_REGEXP)
            pattern = obj.pattern.encode("utf-8")
            self.write_long(len(pattern))
            self.fd.write(pattern)
            write_ubyte(self.fd, flags)
            self.write_long(1)
            self.write(Symbol("E"))
            self.write(False)


def writes(obj) -> bytes:
    from rubymarshal.writer import writes as _writes
    return _writes(obj, cls=SafeWriter)
