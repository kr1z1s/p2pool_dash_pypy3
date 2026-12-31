# p2pool Dash (Python 3 / PyPy 3)

Python 3 / PyPy 3 port of the P2Pool Dash pool engine (frstrtr/p2pool-dash lineage) with Dash Core v24 rules and the c2pool-compatible web dashboard/API.

This repository is the cleaned initial revision of our Dash p2pool code base. Runtime data (`data/`), node wallets, RPC credentials and compiled binaries are not included.

## Network profiles

| Network | `--net` | Share-chain P2P | Stratum / web |
|---|---|---:|---:|
| Dash public v16 share chain (P2Pool-compatible) | `dash` | 8999 | 7903 |
| c2pool Dash v36 public chain | `dash_v36_public` | 8996 | 7913 |
| Isolated Dash v36 chain (`dash-v36`) | `dash_v36` | 8998 | 7903 |

The main production pool uses `--net dash` (v16 public share chain, Dash Core v24). `dash_v36_public` and `dash_v36` are isolated V36 profiles for interoperability testing with c2pool.

## Requirements

- Linux x86_64 with a C compiler for the X11 hash library.
- **Python 3.10+**, with **PyPy 3.10** recommended (tested with PyPy 3.10 and CPython 3.10+).
- A fully synced **Dash Core** daemon (v24.x is supported; testnet/other versions may require adjusting `VERSION_CHECK`), with RPC enabled.
- RPC credentials in `dash.conf` (recommended) or passed on the command line.

### Install the Python dependencies

```bash
sudo apt-get update
sudo apt-get install -y gcc make libc6-dev git libssl-dev pkg-config python3 python3-venv
# Install PyPy 3.10 (or use your distribution's pypy3 if it is Python 3.10+)
pypy3 -m ensurepip
pypy3 -m pip install --upgrade pip
pypy3 -m pip install -r requirements.txt
```

The vendored `SOAPpy`, `wstools` and `nattraverso` directories are used from this source tree.

### Build the X11 hash library

Dash PoW uses the X11 algorithm. `dash_hash.py` loads `p2pool/dash/libdash_x11.so` via `ctypes`. Build the shared library from the bundled C sources:

```bash
cd dash_hash
gcc -shared -fPIC -O2 -I. -Isha3 -o ../p2pool/dash/libdash_x11.so dash.c sha3/*.c
cd ..
```

Verify the build:

```bash
pypy3 - <<'PY'
import dash_hash
print(dash_hash.getPoWHash(bytes(range(80))).hex())
PY
```

The output should be a 64-hex-character X11 hash (the known test vector starts with `412e767a`).

## Dash Core daemon configuration

`~/.dashcore/dash.conf` (or a path passed with `--dashd-config-path`):

```ini
server=1
rpcuser=dashrpc
rpcpassword=change-this-to-a-long-random-password
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
rpcport=9998
port=9999
# Recommended for the RPC load of a busy pool:
rpcworkqueue=64
rpcthreads=16
```

Start `dashd` and wait for full sync:

```bash
dashd -daemon -datadir=/home/pool/.dashcore
dash-cli -datadir=/home/pool/.dashcore getblockchaininfo
```

> Bind RPC to localhost and protect `dash.conf` (`chmod 600`). Do not expose RPC port 9998 publicly.

## Running the pool

```bash
pypy3 run_p2pool.py \
  --net dash \
  -a XyourDashPayoutAddress \
  --fee 1 \
  --give-author 0 \
  --no-bugreport \
  --disable-upnp \
  --disable-share-archive \
  --datadir /var/lib/p2pool-dash \
  --dashd-config-path /home/pool/.dashcore/dash.conf \
  --dashd-address 127.0.0.1 \
  --dashd-rpc-port 9998 \
  --dashd-p2p-port 9999 \
  --p2pool-port 8999 \
  --worker-port 0.0.0.0:7903
```

- Stratum endpoint: `stratum+tcp://YOUR_HOST:7903`
- Web dashboard/API: `http://YOUR_HOST:7903/static/dashboard.html` (or `/static/`, which redirects to `dashboard.html`).
- The `web-static` directory in this repository contains the c2pool dashboard; it is served by default at `/static/`. The Dash pool engine implements the JSON API expected by that dashboard, including `/api/pools`, `/api/dash/*`, `/api/node_topology`, `/sharechain/{window,tip,delta}`, `/merged_stats`, `/current_merged_payouts`, `/web/currency_info`, `/recent_blocks`, `/payout_addrs`, `/peer_list` and the standard p2pool endpoints (`/local_stats`, `/global_stats`, `/stratum_stats`, etc.).
- To run the dashboard on another local port with a reverse proxy/tunnel, forward `127.0.0.1:7903` (for example `socat` or nginx). Do not confuse a separate forwarder process with the pool process.

### Mining

Point a Dash (X11) ASIC/miner at `stratum+tcp://YOUR_HOST:7903` with username `XyourDashPayoutAddress.worker` and any password. Payout addresses must be valid Dash addresses; worker suffix is optional.

The stratum server supports:
- `mining.subscribe`, `mining.authorize`, `mining.notify`, `mining.set_difficulty`, `mining.submit`, `mining.suggest_difficulty`;
- Vardiff based only on accepted shares; idle downshift with a floor;
- `clean_jobs` true only when the parent block work (`previous_block`, `bits`, `version`) changes;
- keepalive new-job notifications.

### Minimum example with explicit RPC credentials

```bash
# Dash daemon RPC username and password are the two trailing positional arguments
pypy3 run_p2pool.py --net dash -a XyourDashPayoutAddress \
  --dashd-address 127.0.0.1 --dashd-rpc-port 9998 --dashd-p2p-port 9999 \
  --p2pool-port 8999 --worker-port 0.0.0.0:7903 --datadir /var/lib/p2pool-dash \
  dashrpc 'change-me'
```

## Running as a service

Minimal `systemd` unit:

```ini
[Unit]
Description=P2Pool Dash
After=network-online.target
Wants=network-online.target

[Service]
User=p2pool
Group=p2pool
WorkingDirectory=/opt/p2pool-dash
ExecStart=/usr/local/bin/pypy3 run_p2pool.py --net dash -a XyourDashPayoutAddress --fee 1 --give-author 0 --no-bugreport --disable-upnp --disable-share-archive --datadir /var/lib/p2pool-dash --dashd-config-path /home/pool/.dashcore/dash.conf --dashd-address 127.0.0.1 --dashd-rpc-port 9998 --dashd-p2p-port 9999 --p2pool-port 8999 --worker-port 0.0.0.0:7903
Restart=on-failure
RestartSec=10
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now p2pool-dash
sudo journalctl -u p2pool-dash -f
```

## Command-line options

Run `pypy3 run_p2pool.py --help` for the full list. Common options:

- `--net NET` — `dash` (v16 public), `dash_v36_public`, `dash_v36`, `dash_testnet`.
- `-a, --address ADDRESS` — Dash payout address.
- `--datadir DIR` — share-chain/log directory.
- `--dashd-config-path FILE`, `--dashd-address HOST`, `--dashd-rpc-port PORT`, `--dashd-p2p-port PORT` — Dash daemon connection. RPC username/password can be read from `dash.conf` or supplied as the final two positional arguments (`DASHD_RPCUSERPASS`).
- `--p2pool-port PORT`, `-n/--p2pool-node ADDR[:PORT]` — share-chain P2P listener/peers.
- `--worker-port [ADDR:]PORT` — Stratum/web listener.
- `--web-static DIR` — override the static dashboard directory (defaults to this repository's `web-static`).
- `--fee PERCENT`, `--give-author PERCENT`, `--coinbtext TEXT`.
- `--disable-share-archive`, `--disable-upnp`, `--disable-broadcaster`, `--no-bugreport`, `--debug`, `--logfile FILE`.

## Layout

- `run_p2pool.py` — entry point.
- `dash_hash.py`, `dash_hash/` — ctypes X11 hash wrapper and C sources for `libdash_x11.so`.
- `p2pool/dash/` — Dash-specific protocol, helper, getwork, P2P, script, Stratum and worker interface code.
- `p2pool/data_v36.py` — V36 Dash share implementation.
- `p2pool/networks/` — share-chain profiles (`dash.py`, `dash_v36_public.py`, `dash_v36.py`, `dash_testnet.py`, `dash_regtest.py`).
- `p2pool/web.py` — web API, c2pool compatibility endpoints, block-history storage and recent-block endpoints.
- `web-static/` — c2pool dashboard interface.
- `conf/`, `dev/`, `SOAPpy/`, `wstools/`, `nattraverso/` — upstream P2Pool support files.
- `p2pool/test/` — unit tests.

## Tests

```bash
# build libdash_x11.so first (see above)
pypy3 -m unittest p2pool.test.test_data p2pool.test.dash.test_data p2pool.test.dash.test_script p2pool.test.dash.test_sha256 p2pool.test.dash.test_getwork p2pool.test.dash.test_v36
```

Some legacy upstream tests require historical block data or a live daemon and are not part of the quick test command.

## Credits

Original P2Pool was created by **forrestv**. Significant contributions and maintenance were made by **veqtrus**, **Robert LeBlanc** and **jtoomim**. Thanks to **frstrtr** for the P2Pool work and for **c2pool**; this Dash fork is based on the frstrtr p2pool-dash lineage and uses the c2pool dashboard/API interface. Thanks also to the Dash Core and X11 hash library authors and all upstream contributors.

## What is different from the original P2Pool pools

This is a Python 3 / PyPy 3 Dash port with Dash Core v24 support and c2pool-compatible web/API. Main differences from the original Python 2 P2Pool Dash trees:

- **Fast block-template parsing and low-latency work generation**: modern `getblocktemplate` responses with transaction dictionaries are consumed directly as raw dicts (no Python transaction unpack/re-serialization on the hot path); transaction-id hashes are cached in `txidcache` (rolling 30-minute cache), and parsed template/transaction maps are cached per work template (`_template_cache` in `work.py`) so repeated miner requests and new work do not rebuild the full transaction map each time (with optional native `fastcrypto` merkle acceleration in the Bitcoin-family trees). Together with low-latency stratum socket handling and fresh-work keepalive, this reduces work-generation latency, stale/DOA shares and orphan blocks.
- **Python 3 / PyPy 3**: full engine port (P2P, Stratum, RPC, helper, web, tests) to Python 3.10/PyPy; X11 PoW is loaded through a ctypes shared library built from the bundled C sources.
- **Dash Core v24 rules**: CbTx coinbase-payload handling (version 3/type 5 gentx), GBT payments preserving scripts and order, ChainLock guard, Dash protocol 70242 / peer minimum 70221, X11 block hashing everywhere, and height tracking via the X11 header hash.
- **V16 and V36 profiles**: public v16 P2Pool-compatible share chain (`dash`) plus isolated c2pool V36 public/private profiles (`dash_v36_public`, `dash_v36`) with V36 wire layout, exponential-decay PPLNS and AuxPoW/merged coinbase fields.
- **c2pool-compatible web/API**: c2pool dashboard in `web-static`; compatibility endpoints for the modern dashboard (`/api/pools`, `/api/dash/*`, `/api/node_topology`, `/sharechain/{window,tip,delta,stream}`, `/current_merged_payouts`, `/merged_stats`, `/node_info`, `/payout_addrs`, `/v36_status`, `/version_signaling`, `/stratum_security`, `/ban_stats`, `/web/currency_info`), low-height stats and safe recent-block history decoding.
- **Stratum/ASIC improvements**: `clean_jobs` only on parent work change, fresh-work keepalive with new job id, vardiff adjusted only on accepted shares, idle downshift floor (0.001), lower-only `mining.suggest_difficulty`, and correct Python 3 nonce/time parsing on `mining.submit`.
- **Stability fixes**: pruned-node RPC handling (`-1`/`-5` blocks), RPC work-queue resilience, block-history list/dict normalization with symlink preservation, bytes-safe broadcaster peer DB and sample-file writers, and rate-limit exemptions for localhost.
- **Bootstrap list**: includes our four public nodes (`p2p-spb.xyz`, `ekb.p2p-spb.xyz`, `usa.p2p-spb.xyz`, `rov.p2p-spb.xyz`) and c2pool Dash seeds (`dash.voidbind.com:8999`, `109.123.238.32:8999`).

## License

The original P2Pool code is distributed under the GNU General Public License v3 (see `COPYING`). The Python 3/PyPy port, Dash v24 and V36 support and c2pool-compatible API additions follow the same license.
