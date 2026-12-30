"""Public c2pool DASH v36 share network (share type 36, protocol 3601).

Identity is the public c2pool Dash v36 chain (dash.voidbind.com:8996 /
stratum 7913).  This is an isolated-v36 profile: it mints/admits only v36
shares and refuses v16 peers.  The public p2pool-dash v16 network remains
p2pool/networks/dash.py.
"""
from p2pool.dash import networks

PARENT = networks.nets['dash']
SHARE_VERSION = 36
SHARE_PERIOD = 20
CHAIN_LENGTH = 24*60*60//20
REAL_CHAIN_LENGTH = 24*60*60//20
TARGET_LOOKBEHIND = 100
SPREAD = 10
IDENTIFIER = bytes.fromhex('82488c0699193a07')
PREFIX = bytes.fromhex('9ec80c40b2250cb4')
COINBASEEXT = bytes.fromhex('0D2F5032506F6F6C2D444153482F')
P2P_PORT = 8996
MIN_TARGET = 0
MAX_TARGET = 0xFFFF * 2**208
PERSIST = True
WORKER_PORT = 7913
BOOTSTRAP_ADDRS = [
    'dash.voidbind.com',
]
ANNOUNCE_CHANNEL = '#p2pool-dash-v36'
VERSION_CHECK = lambda v: v >= 230000
MINIMUM_PROTOCOL_VERSION = 3601
P2P_PROTOCOL_VERSION = 3601
FUTURE_TIMESTAMP_BOUND = True
MAX_SHARES_PER_MSG = 64
MAX_SHARES_PER_SHAREREPLY = 1001
MAX_SHARE_WIRE_BYTES = 65536
STRATUM_SHARE_RATE = 10
VARDIFF_SHARES_TRIGGER = 8
VARDIFF_TIMEOUT_MULT = 5
VARDIFF_QUICKUP_SHARES = 2
VARDIFF_QUICKUP_DIVISOR = 3
VARDIFF_MIN_ADJUST = 0.5
VARDIFF_MAX_ADJUST = 2.0
CONNECTION_WORKER_ELEVATED = 4.0
CONNECTION_WORKER_WARNING = 6.0
