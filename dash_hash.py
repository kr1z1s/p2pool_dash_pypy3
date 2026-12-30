"""X11 proof-of-work hash for Dash, backed by the C dash_hash library."""
import ctypes
import os

_libpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'p2pool', 'dash', 'libdash_x11.so')
if not os.path.exists(_libpath):
    _libpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'libdash_x11.so')
_lib = ctypes.CDLL(_libpath)
_lib.dash_hash.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
_lib.dash_hash.restype = None


def getPoWHash(data):
    if isinstance(data, str):
        data = data.encode('latin1')
    if len(data) != 80:
        raise ValueError('dash_hash expects an 80-byte block header, got %d' % len(data))
    out = ctypes.create_string_buffer(32)
    _lib.dash_hash(data, out)
    return out.raw
