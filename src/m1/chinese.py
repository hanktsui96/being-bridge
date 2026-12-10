"""用 macOS Core Foundation 在程序內轉換繁簡字形，不為每次字幕更新啟動程序。"""
import ctypes as c

_cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_ref, _index = c.c_void_p, c.c_long
_UTF8 = 0x08000100


def _function(name, result, *arguments):
    function = getattr(_cf, name)
    function.restype, function.argtypes = result, arguments
    return function


_string = _function("CFStringCreateWithBytes", _ref, _ref, c.c_char_p, _index, c.c_uint32, c.c_bool)
_mutable_copy = _function("CFStringCreateMutableCopy", _ref, _ref, _index, _ref)
_transform = _function("CFStringTransform", c.c_bool, _ref, _ref, _ref, c.c_bool)
_length = _function("CFStringGetLength", _index, _ref)
_release = _function("CFRelease", None, _ref)


class _Range(c.Structure):
    _fields_ = [("start", _index), ("length", _index)]


_bytes = _function("CFStringGetBytes", _index, _ref, _Range, c.c_uint32, c.c_uint8, c.c_bool,
                   c.c_void_p, _index, c.POINTER(_index))


def _convert(text, transform):
    source = text.encode("utf-8")
    original = _string(None, source, len(source), _UTF8, False)
    if not original:
        raise ValueError("無法解讀字幕文字")
    result = _mutable_copy(None, 0, original)
    _release(original)
    if not result:
        raise MemoryError("無法建立字幕字串")
    try:
        if not _transform(result, None, transform, False):
            raise RuntimeError("macOS 繁簡轉換失敗")
        size = _length(result)
        buffer = c.create_string_buffer(size * 4 + 1)
        used = _index()
        if _bytes(result, _Range(0, size), _UTF8, 0, False, buffer, len(buffer), c.byref(used)) != size:
            raise RuntimeError("無法讀回繁簡字幕")
        return buffer.raw[:used.value].decode("utf-8")
    finally:
        _release(result)


# 兩個固定的 ICU 轉換名稱供本程序的所有工作階段唯讀共用。
_to_trad = _string(None, b"Simplified-Traditional", len(b"Simplified-Traditional"), _UTF8, False)
_to_simp = _string(None, b"Traditional-Simplified", len(b"Traditional-Simplified"), _UTF8, False)


def script_variants(text):
    traditional = _convert(text, _to_trad)
    return traditional, _convert(traditional, _to_simp)
