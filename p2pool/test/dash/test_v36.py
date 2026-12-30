import unittest

from p2pool.util import pack
from p2pool.dash import data as dd
from p2pool.data_v36 import (DashV36Share, decay_per, compute_v36_amounts,
                             DONATION_SCRIPT)


class TestDashV24Txid(unittest.TestCase):
    def _asset_unlock_v2(self):
        # version=3, type=9, extra_payload 145 bytes: version=2, index=1,
        # requestedHeight=4 bytes, quorumHash=32, quorumSig=96
        payload = bytes([2]) + (1).to_bytes(8, 'little') + (0).to_bytes(4, 'little') + (1000).to_bytes(4, 'little') + b'\x11' * 32 + b'\x22' * 96
        self.assertEqual(len(payload), 145)
        return dict(version=3, type=9, tx_ins=[dict(previous_output=None, sequence=None, script=b'\x01')],
                    tx_outs=[], lock_time=0, extra_payload=payload)

    def test_v2_asset_unlock_stable_txid(self):
        tx = self._asset_unlock_v2()
        raw = dd.tx_type.pack(tx)
        stable = dd.txid_from_raw(raw)
        full = dd.hash256(raw)
        self.assertNotEqual(stable, full)
        buf = bytearray(raw)
        buf[-132:] = b'\x00' * 132
        self.assertEqual(stable, dd.hash256(bytes(buf)))
        self.assertEqual(dd.instance_hash(raw), full)
        self.assertEqual(dd.txid(tx), stable)

    def test_v1_asset_unlock_uses_full_txid(self):
        tx = self._asset_unlock_v2()
        tx['extra_payload'] = bytes([1]) + tx['extra_payload'][1:]
        raw = dd.tx_type.pack(tx)
        self.assertEqual(dd.txid_from_raw(raw), dd.hash256(raw))


class TestDashV36Share(unittest.TestCase):
    def _fixture(self):
        return dict(
            min_header=dict(version=2, previous_block=0xaa, timestamp=0x11223344,
                            bits=dd.FloatingInteger(0x1e0ffff0), nonce=0x55667788),
            previous_share_hash=1,
            coinbase=bytes.fromhex('abcd'),
            nonce=0x0a0b0c0d,
            pubkey_hash=int('00' * 16 + 'deadbeef', 16),
            pubkey_type=0,
            subsidy=5000000000,
            donation=0x1234,
            stale_info=None,
            desired_version=36,
            merged_addresses=[],
            far_share_hash=2,
            max_bits=dd.FloatingInteger(0x1e0fffff),
            bits=dd.FloatingInteger(0x1d00ffff),
            timestamp=0x99aabbcc,
            absheight=0x00010203,
            abswork=0x0102030405060708,
            merged_coinbase_info=[],
            merged_payout_hash=0,
            ref_merkle_link=dict(branch=[], index=0),
            last_txout_nonce=0xdeadbeefcafef00d,
            hash_link=dict(state=bytes(range(32)), extra_data=bytes.fromhex('aabbcc'), length=128),
            merkle_link=dict(branch=[], index=0),
            message_data=b'',
            coinbase_payload=bytes.fromhex('0102'),
            payment_amount=0xabcdef01,
            packed_payments=[dict(payee='!6a0401020304', amount=12345)],
            coinbase_payload_outer=bytes.fromhex('020102'),
        )

    def test_decay_per(self):
        self.assertEqual(decay_per(4320), 1098805958160)

    def test_wire_golden_295_bytes(self):
        expected = (
            '02aa0000000000000000000000000000000000000000000000000000000000000044332211f0ff0f1e887766550100000000'
            '00000000000000000000000000000000000000000000000000000002abcd0d0c0b0aefbeadde000000000000000000000000'
            '0000000000ff00f2052a01000000341200240002000000000000000000000000000000000000000000000000000000000000'
            '00ffff0f1effff001dccbbaa9903020100ff0807060504030201000000000000000000000000000000000000000000000000'
            '000000000000000000000df0fecaefbeadde000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f'
            '03aabbcc80000002010201efcdab00000000010d21366130343031303230333034393000000000000003020102'
        )
        raw = DashV36Share.share_type.pack(self._fixture())
        self.assertEqual(len(raw), 295)
        self.assertEqual(raw.hex(), expected)
        parsed = DashV36Share.share_type.unpack(raw)
        self.assertEqual(DashV36Share.share_type.pack(parsed), raw)

    def test_compute_v36_amounts_donation_floor(self):
        s1, s2, s3 = b'\x01' * 20, b'\x02' * 20, b'\x03' * 20
        # equal weights on two miners => floor 1 sat donation from larger script
        amounts, donation = compute_v36_amounts({s1: 1, s2: 1}, 2, 1001, DONATION_SCRIPT)
        self.assertEqual(amounts, {s2: 500, s1: 500})
        self.assertEqual(donation, 1)
        self.assertEqual(sum(amounts.values()) + donation, 1001)
        # donation-script-keyed weight merged into donation output
        amounts, donation = compute_v36_amounts({s1: 1, DONATION_SCRIPT: 1}, 2, 1000, DONATION_SCRIPT)
        self.assertEqual(amounts, {s1: 499})
        self.assertEqual(donation, 501)


if __name__ == '__main__':
    unittest.main()
