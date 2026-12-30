"""c2pool-compatible Dash v36 share format (isolated v36 networks).

Public Dash p2pool-dash/c2pool remains v16.  This module implements the
c2pool isolated-v36 profile selected by a custom network identity
(--network-id/--prefix or the named dash-v36 network): share type 36,
byte-compatible wire layout, ref stream, X11 header identity, decayed PPLNS
coinbase commitment and no transaction references.
"""
import time
import math

from p2pool.util import pack, math as p2m
from p2pool.dash import data as dash_data
from p2pool import data as p2pool_data

DONATION_SCRIPT = p2pool_data.DONATION_SCRIPT
GENTX_BEFORE_REFHASH = (
    pack.VarStrType().pack(DONATION_SCRIPT)
    + pack.IntType(64).pack(0)
    + pack.VarStrType().pack(b'\x6a\x28' + pack.IntType(256).pack(0) + pack.IntType(64).pack(0))[:3]
)

DECAY_PRECISION = 40
DECAY_SCALE = 1 << DECAY_PRECISION
LN2_MICRO = 693147

stale_info_map = dict((k, {0: None, 253: 'orphan', 254: 'doa'}.get(k, 'unk%i' % (k,))) for k in range(256))
stale_info_rev = {v: k for k, v in stale_info_map.items()}

_merkle_link_small = pack.ComposedType([
    ('branch', pack.ListType(pack.IntType(256))),
    ('index', pack.IntType(0)),
])

merged_address_type = pack.ComposedType([
    ('chain_id', pack.IntType(32)),
    ('script', pack.VarStrType()),
])

merged_coinbase_type = pack.ComposedType([
    ('chain_id', pack.IntType(32)),
    ('coinbase_value', pack.VarIntType()),
    ('block_height', pack.VarIntType()),
    ('block_header', pack.FixedStrType(80)),
    ('coinbase_merkle_link', _merkle_link_small),
    ('coinbase_script', pack.VarStrType()),
])

packed_payments_type = pack.ListType(pack.ComposedType([
    ('payee', pack.PossiblyNoneType('', pack.VarStrType())),
    ('amount', pack.PossiblyNoneType(0, pack.IntType(64))),
]))


def decay_per(chain_len):
    half_life = max(chain_len // 4, 1)
    return DECAY_SCALE - (DECAY_SCALE * LN2_MICRO) // (1000000 * half_life)


def decode_payee_script(payee, net):
    if payee is None:
        return None
    if isinstance(payee, bytes):
        try:
            payee = payee.decode('ascii')
        except Exception:
            return None
    if not payee:
        return None
    if payee.startswith('!'):
        try:
            return bytes.fromhex(payee[1:])
        except Exception:
            return None
    if payee.startswith('script:'):
        return None
    try:
        return dash_data.address_to_script2(payee, net.PARENT)
    except Exception:
        return None


def compute_v36_amounts(weights, total_weight, worker_payout, donation_script):
    """Exact port of c2pool dash::compute_v36_amounts."""
    amounts = {}
    if total_weight:
        for script, weight in weights.items():
            a = (weight * worker_payout) // total_weight
            if a > 0:
                amounts[script] = a
    ssum = sum(amounts.values())
    remainder = worker_payout - ssum if worker_payout > ssum else 0
    if remainder < 1 and worker_payout > 0:
        largest = None
        for script, amount in amounts.items():
            if script == donation_script:
                continue
            if largest is None or amount > amounts[largest] or (amount == amounts[largest] and script > largest):
                largest = script
        if largest is not None and amounts[largest] >= 1:
            amounts[largest] -= 1
            ssum -= 1
            remainder += 1
    donation_amount = remainder
    if donation_script in amounts:
        donation_amount += amounts.pop(donation_script)
    for script in [s for s, a in amounts.items() if a == 0]:
        del amounts[script]
    return amounts, donation_amount


def compute_v36_weights(tracker, prev_hash, net):
    """Decayed PPLNS walk from prev_hash (depth 0): 40-bit fixed point,
    CHAIN_LENGTH shares, no weight cap.  Returns (weights, total_weight)."""
    if prev_hash is None:
        return {}, 0
    height, last = tracker.get_height_and_last(prev_hash)
    if not (height >= net.CHAIN_LENGTH or last is None):
        raise ValueError('share chain not long enough for PPLNS verification (height=%s need=%s)' % (height, net.CHAIN_LENGTH))
    dp = decay_per(net.CHAIN_LENGTH)
    fp = DECAY_SCALE
    weights = {}
    total = 0
    count = 0
    for share in tracker.get_chain(prev_hash, net.CHAIN_LENGTH):
        if share is None:
            break
        att = dash_data.target_to_average_attempts(share.target)
        don = share.share_data['donation']
        decayed_att = (att * fp) >> DECAY_PRECISION
        addr_w = decayed_att * (65535 - don)
        total += decayed_att * 65535
        script = share.new_script
        weights[script] = weights.get(script, 0) + addr_w
        fp = (fp * dp) >> DECAY_PRECISION
        count += 1
        if count >= net.CHAIN_LENGTH:
            break
    return weights, total


def build_v36_gentx(coinbase_script, coinbase_payload, subsidy, packed_payments,
                    weights, total_weight, ref_hash_bytes, last_txout_nonce, net):
    """Exact port of c2pool build_v36_gentx.

    Returns (gentx_dict, raw_bytes, txid_int, prefix_bytes).
    """
    payments_tx = []
    emitted = 0
    for obj in packed_payments or []:
        amt = obj.get('amount') or 0
        if amt == 0:
            continue
        script = decode_payee_script(obj.get('payee'), net)
        if not script:
            continue
        payments_tx.append((script, amt))
        emitted += amt
    worker_payout = subsidy - emitted if subsidy > emitted else 0
    amounts, donation_amount = compute_v36_amounts(weights, total_weight, worker_payout, DONATION_SCRIPT)
    if sum(amounts.values()) + donation_amount != worker_payout:
        raise ValueError('build_v36_gentx: amounts do not sum to worker_payout')
    payload = coinbase_payload or b''
    outs = []
    for script in sorted(amounts.keys()):
        amt = amounts[script]
        if amt > 0 and script != DONATION_SCRIPT:
            outs.append(dict(value=amt, script=script))
    for script, amt in payments_tx:
        outs.append(dict(value=amt, script=script))
    outs.append(dict(value=donation_amount, script=DONATION_SCRIPT))
    outs.append(dict(value=0, script=b'\x6a\x28' + ref_hash_bytes + pack.IntType(64).pack(last_txout_nonce)))
    gentx = dict(
        version=3 if payload else 1,
        type=5 if payload else 0,
        tx_ins=[dict(previous_output=None, sequence=None, script=coinbase_script)],
        tx_outs=outs,
        lock_time=0,
        extra_payload=payload if payload else None,
    )
    raw = dash_data.tx_type.pack(gentx)
    payload_varstr_size = len(pack.VarStrType().pack(payload)) if payload else 0
    prefix_len = len(raw) - payload_varstr_size - 44
    if prefix_len < 0:
        raise ValueError('bad v36 gentx prefix length')
    prefix = raw[:prefix_len]
    txid = dash_data.hash256(raw)
    return gentx, raw, txid, prefix


class DashV36Share(object):
    VERSION = 36
    VOTING_VERSION = 36
    SUCCESSOR = None

    small_block_header_type = p2pool_data.Share.small_block_header_type

    share_type = pack.ComposedType([
        ('min_header', small_block_header_type),
        ('previous_share_hash', pack.PossiblyNoneType(0, pack.IntType(256))),
        ('coinbase', pack.VarStrType()),
        ('nonce', pack.IntType(32)),
        ('pubkey_hash', pack.IntType(160)),
        ('pubkey_type', pack.IntType(8)),
        ('subsidy', pack.VarIntType()),
        ('donation', pack.IntType(16)),
        ('stale_info', pack.EnumType(pack.IntType(8), stale_info_map)),
        ('desired_version', pack.VarIntType()),
        ('merged_addresses', pack.ListType(merged_address_type)),
        ('far_share_hash', pack.PossiblyNoneType(0, pack.IntType(256))),
        ('max_bits', dash_data.FloatingIntegerType()),
        ('bits', dash_data.FloatingIntegerType()),
        ('timestamp', pack.IntType(32)),
        ('absheight', pack.IntType(32)),
        ('abswork', pack.VarIntType()),
        ('merged_coinbase_info', pack.ListType(merged_coinbase_type)),
        ('merged_payout_hash', pack.IntType(256)),
        ('ref_merkle_link', _merkle_link_small),
        ('last_txout_nonce', pack.IntType(64)),
        ('hash_link', p2pool_data.hash_link_type),
        ('merkle_link', _merkle_link_small),
        ('message_data', pack.VarStrType()),
        ('coinbase_payload', pack.PossiblyNoneType(b'', pack.VarStrType())),
        ('payment_amount', pack.IntType(64)),
        ('packed_payments', packed_payments_type),
        ('coinbase_payload_outer', pack.PossiblyNoneType(b'', pack.VarStrType())),
    ])

    ref_share_info_type = pack.ComposedType([
        ('previous_share_hash', pack.PossiblyNoneType(0, pack.IntType(256))),
        ('coinbase', pack.VarStrType()),
        ('nonce', pack.IntType(32)),
        ('pubkey_hash', pack.IntType(160)),
        ('pubkey_type', pack.IntType(8)),
        ('subsidy', pack.VarIntType()),
        ('donation', pack.IntType(16)),
        ('stale_info', pack.EnumType(pack.IntType(8), stale_info_map)),
        ('desired_version', pack.VarIntType()),
        ('merged_addresses', pack.ListType(merged_address_type)),
        ('far_share_hash', pack.PossiblyNoneType(0, pack.IntType(256))),
        ('max_bits', dash_data.FloatingIntegerType()),
        ('bits', dash_data.FloatingIntegerType()),
        ('timestamp', pack.IntType(32)),
        ('absheight', pack.IntType(32)),
        ('abswork', pack.VarIntType()),
        ('merged_coinbase_info', pack.ListType(merged_coinbase_type)),
        ('merged_payout_hash', pack.IntType(256)),
        ('message_data', pack.VarStrType()),
        ('coinbase_payload', pack.PossiblyNoneType(b'', pack.VarStrType())),
        ('payment_amount', pack.IntType(64)),
        ('packed_payments', packed_payments_type),
    ])

    gentx_before_refhash = GENTX_BEFORE_REFHASH

    @classmethod
    def ref_fields_from_share_info(cls, share_info):
        return dict(
            previous_share_hash=share_info['share_data']['previous_share_hash'],
            coinbase=share_info['share_data']['coinbase'],
            nonce=share_info['share_data']['nonce'],
            pubkey_hash=share_info['share_data']['pubkey_hash'],
            pubkey_type=share_info['share_data'].get('pubkey_type', 0),
            subsidy=share_info['share_data']['subsidy'],
            donation=share_info['share_data']['donation'],
            stale_info=share_info['share_data']['stale_info'],
            desired_version=share_info['share_data']['desired_version'],
            merged_addresses=[],
            far_share_hash=share_info['far_share_hash'],
            max_bits=share_info['max_bits'],
            bits=share_info['bits'],
            timestamp=share_info['timestamp'],
            absheight=share_info['absheight'],
            abswork=share_info['abswork'],
            merged_coinbase_info=[],
            merged_payout_hash=0,
            message_data=share_info.get('message_data', b''),
            coinbase_payload=share_info['share_data'].get('coinbase_payload') or None,
            payment_amount=share_info['share_data'].get('payment_amount', 0),
            packed_payments=share_info['share_data'].get('packed_payments') or [],
        )

    @classmethod
    def get_ref_hash(cls, net, ref_fields, ref_merkle_link):
        ref_stream = net.IDENTIFIER + cls.ref_share_info_type.pack(ref_fields)
        return pack.IntType(256).pack(dash_data.check_merkle_link(dash_data.hash256(ref_stream), ref_merkle_link))

    @classmethod
    def generate_transaction(cls, tracker, share_data, block_target, desired_timestamp,
                             desired_target, ref_merkle_link,
                             desired_other_transaction_hashes_and_fees, net,
                             known_txs=None, last_txout_nonce=0, base_subsidy=None):
        previous_share = tracker.items[share_data['previous_share_hash']] if share_data['previous_share_hash'] is not None else None
        height, last = tracker.get_height_and_last(share_data['previous_share_hash'])
        assert height >= net.REAL_CHAIN_LENGTH or last is None
        if height < net.TARGET_LOOKBEHIND:
            pre_target3 = net.MAX_TARGET
        else:
            attempts_per_second = p2pool_data.get_pool_attempts_per_second(
                tracker, share_data['previous_share_hash'], net.TARGET_LOOKBEHIND, min_work=True, integer=True)
            pre_target = 2**256 // (net.SHARE_PERIOD * attempts_per_second) - 1 if attempts_per_second else 2**256 - 1
            pre_target2 = p2m.clip(pre_target, (previous_share.max_target * 9 // 10, previous_share.max_target * 11 // 10))
            pre_target3 = p2m.clip(pre_target2, (net.MIN_TARGET, net.MAX_TARGET))
        max_bits = dash_data.FloatingInteger.from_target_upper_bound(pre_target3)
        bits = dash_data.FloatingInteger.from_target_upper_bound(p2m.clip(desired_target, (pre_target3 // 30, pre_target3)))

        share_data = dict(share_data)
        share_data.setdefault('pubkey_type', 0)
        share_data.setdefault('coinbase_payload', None)
        # c2pool v36 has no tx refs; template txs are committed by merkle_link.
        other_transaction_hashes = [tx_hash for tx_hash, fee in desired_other_transaction_hashes_and_fees]

        share_info = dict(
            share_data=share_data,
            new_transaction_hashes=[],
            transaction_hash_refs=[],
            far_share_hash=None if last is None and height < 99 else tracker.get_nth_parent_hash(share_data['previous_share_hash'], 99),
            max_bits=max_bits,
            bits=bits,
            timestamp=p2m.clip(desired_timestamp, (
                (previous_share.timestamp + net.SHARE_PERIOD) - (net.SHARE_PERIOD - 1),
                (previous_share.timestamp + net.SHARE_PERIOD) + (net.SHARE_PERIOD - 1),
            )) if previous_share is not None else desired_timestamp,
            absheight=((previous_share.absheight if previous_share is not None else 0) + 1) % 2**32,
            abswork=((previous_share.abswork if previous_share is not None else 0) + dash_data.target_to_average_attempts(bits.target)) % 2**64,
            message_data=b'',
        )
        ref_fields = cls.ref_fields_from_share_info(share_info)
        ref_hash_bytes = cls.get_ref_hash(net, ref_fields, ref_merkle_link)

        if previous_share is not None:
            weights, total_weight = compute_v36_weights(tracker, previous_share.hash, net)
        else:
            weights, total_weight = {}, 0
        payload = share_data.get('coinbase_payload') or b''
        gentx, raw, txid, prefix = build_v36_gentx(
            share_data['coinbase'], payload, share_data['subsidy'],
            share_data.get('packed_payments') or [],
            weights, total_weight, ref_hash_bytes, last_txout_nonce, net)
        outer_value = pack.VarStrType().pack(payload) if payload else None

        def get_share(header, last_txout_nonce=last_txout_nonce):
            min_header = dict(header)
            del min_header['merkle_root']
            contents = dict(
                min_header=min_header,
                previous_share_hash=share_data['previous_share_hash'],
                coinbase=share_data['coinbase'],
                nonce=share_data['nonce'],
                pubkey_hash=share_data['pubkey_hash'],
                pubkey_type=share_data.get('pubkey_type', 0),
                subsidy=share_data['subsidy'],
                donation=share_data['donation'],
                stale_info=share_data['stale_info'],
                desired_version=share_data['desired_version'],
                merged_addresses=[],
                far_share_hash=share_info['far_share_hash'],
                max_bits=share_info['max_bits'],
                bits=share_info['bits'],
                timestamp=share_info['timestamp'],
                absheight=share_info['absheight'],
                abswork=share_info['abswork'],
                merged_coinbase_info=[],
                merged_payout_hash=0,
                ref_merkle_link=dict(branch=[], index=0),
                last_txout_nonce=last_txout_nonce,
                hash_link=p2pool_data.prefix_to_hash_link(prefix, cls.gentx_before_refhash),
                merkle_link=dash_data.calculate_merkle_link([None] + other_transaction_hashes, 0),
                message_data=b'',
                coinbase_payload=(payload if payload else None),
                payment_amount=share_data.get('payment_amount', 0),
                packed_payments=share_data.get('packed_payments') or [],
                coinbase_payload_outer=outer_value,
            )
            share = cls(net, None, contents)
            share._other_tx_hashes = list(other_transaction_hashes)
            assert share.header == header
            return share

        return share_info, gentx, other_transaction_hashes, get_share

    def __init__(self, net, peer_addr, contents):
        self.net = net
        self.peer_addr = peer_addr
        self.contents = contents
        self.min_header = contents['min_header']
        self.hash_link = contents['hash_link']
        self.merkle_link = contents['merkle_link']

        if not (2 <= len(contents['coinbase']) <= 100):
            raise ValueError('bad coinbase size! %i bytes' % (len(contents['coinbase']),))
        if len(self.merkle_link['branch']) > 16 or len(contents['ref_merkle_link']['branch']) > 16:
            raise ValueError('merkle branch too long!')
        if contents.get('pubkey_type', 0) != 0:
            raise ValueError('unsupported v36 pubkey_type: %r' % (contents.get('pubkey_type'),))
        if contents.get('merged_addresses') or contents.get('merged_coinbase_info'):
            raise ValueError('merged mining fields must be empty on DASH v36')
        if contents.get('merged_payout_hash', 0) != 0:
            raise ValueError('merged_payout_hash must be zero on DASH v36')
        if len(contents.get('message_data') or b'') > 561:
            raise ValueError('message_data too long')
        if getattr(net, 'FUTURE_TIMESTAMP_BOUND', False) and contents['timestamp'] > time.time() + 600:
            raise ValueError('share timestamp too far in future')

        self.share_data = dict(
            previous_share_hash=contents['previous_share_hash'],
            coinbase=contents['coinbase'],
            coinbase_payload=contents.get('coinbase_payload') or None,
            nonce=contents['nonce'],
            pubkey_hash=contents['pubkey_hash'],
            pubkey_type=contents.get('pubkey_type', 0),
            subsidy=contents['subsidy'],
            donation=contents['donation'],
            stale_info=contents['stale_info'],
            desired_version=contents['desired_version'],
            payment_amount=contents.get('payment_amount', 0),
            packed_payments=contents.get('packed_payments') or [],
        )
        self.share_info = dict(
            share_data=self.share_data,
            new_transaction_hashes=[],
            transaction_hash_refs=[],
            far_share_hash=contents['far_share_hash'],
            max_bits=contents['max_bits'],
            bits=contents['bits'],
            timestamp=contents['timestamp'],
            absheight=contents['absheight'],
            abswork=contents['abswork'],
            message_data=contents.get('message_data', b''),
        )
        self.ref_fields = self.ref_fields_from_share_info(self.share_info)
        self.ref_hash_bytes = self.get_ref_hash(net, self.ref_fields, contents['ref_merkle_link'])

        self.max_target = contents['max_bits'].target
        self.target = contents['bits'].target
        self.timestamp = contents['timestamp']
        self.previous_hash = contents['previous_share_hash']
        self.new_script = dash_data.pubkey_hash_to_script2(contents['pubkey_hash'])
        self.desired_version = contents['desired_version']
        self.absheight = contents['absheight']
        self.abswork = contents['abswork']
        self.new_transaction_hashes = []

        outer = contents.get('coinbase_payload_outer') or b''
        data = self.ref_hash_bytes + pack.IntType(64).pack(contents['last_txout_nonce']) + pack.IntType(32).pack(0) + outer
        self.gentx_hash = p2pool_data.check_hash_link(self.hash_link, data, self.gentx_before_refhash)
        merkle_root = dash_data.check_merkle_link(self.gentx_hash, self.merkle_link)
        self.header = dict(self.min_header, merkle_root=merkle_root)
        self.pow_hash = net.PARENT.POW_FUNC(dash_data.block_header_type.pack(self.header))
        self.hash = self.header_hash = net.PARENT.BLOCKHASH_FUNC(dash_data.block_header_type.pack(self.header))

        if self.target > net.MAX_TARGET:
            raise ValueError('share target invalid')
        if self.pow_hash > self.target:
            raise ValueError('share PoW invalid')
        self.time_seen = time.time()

    def __repr__(self):
        return 'DashV36Share' + repr((self.net, self.peer_addr, self.contents))

    def as_share(self):
        return dict(type=self.VERSION, contents=self.share_type.pack(self.contents))

    def iter_transaction_hash_refs(self):
        return []

    def get_other_tx_hashes(self, tracker):
        return []

    def get_ref_hash_for(self, net):
        return self.ref_hash_bytes

    def check(self, tracker):
        if self.previous_hash is not None:
            if self.previous_hash not in tracker.items:
                raise ValueError('previous share missing')
            prev = tracker.items[self.previous_hash]
            if not isinstance(prev, DashV36Share):
                raise ValueError("DashV36Share can't follow %s" % (type(prev).__name__,))
            weights, total_weight = compute_v36_weights(tracker, prev.hash, self.net)
        else:
            weights, total_weight = {}, 0
        payload = self.share_data.get('coinbase_payload') or b''
        gentx, raw, txid, prefix = build_v36_gentx(
            self.share_data['coinbase'], payload, self.share_data['subsidy'],
            self.share_data.get('packed_payments') or [],
            weights, total_weight, self.ref_hash_bytes,
            self.contents['last_txout_nonce'], self.net)
        if txid != self.gentx_hash:
            raise ValueError("v36 gentx doesn't match hash_link")
        # hash_link prefix must also be consistent with the rebuilt gentx prefix
        if p2pool_data.prefix_to_hash_link(prefix, self.gentx_before_refhash) != self.hash_link:
            raise ValueError('v36 gentx prefix mismatch')
        return gentx

    def should_punish_reason(self, previous_block, bits, tracker, known_txs):
        if self.pow_hash <= self.header['bits'].target:
            return -1, 'block solution'
        return False, None

    def as_block(self, tracker, known_txs):
        try:
            gentx = self.check(tracker)
        except Exception:
            return None
        hashes = getattr(self, '_other_tx_hashes', None)
        if hashes is None:
            return None
        if not all(h in known_txs for h in hashes):
            return None
        return dict(header=self.header, txs=[gentx] + [known_txs[h] for h in hashes])
