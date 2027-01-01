import sys
import time

from twisted.internet import defer, error as twisted_error

import p2pool
from p2pool.dash import data as dash_data
from p2pool.util import deferral, jsonrpc, block_spool

# Global broadcaster instance (initialized by main.py)
_broadcaster = None

def set_broadcaster(broadcaster):
    """Set the global broadcaster instance"""
    global _broadcaster
    print('Helper: Broadcaster instance registered for multi-peer propagation')
    _broadcaster = broadcaster

def get_broadcaster():
    """Get the global broadcaster instance"""
    return _broadcaster

def get_broadcaster_status():
    """Get broadcaster status for web dashboard"""
    if _broadcaster:
        return _broadcaster.get_network_status()
    else:
        return {
            'enabled': False,
            'health': {'healthy': False, 'active_connections': 0},
            'message': 'Multi-peer broadcaster disabled'
        }

@deferral.retry('Error while checking dash connection:', 1)
@defer.inlineCallbacks
def check(dashd, net):
    if not (yield net.PARENT.RPC_CHECK(dashd)):
        print("    Check failed! Make sure that you're connected to the right dashd with --dashd-rpc-port!", file=sys.stderr)
        raise deferral.RetrySilentlyException()
    net_info = yield dashd.rpc_getnetworkinfo()
    if not net.VERSION_CHECK(net_info['version']):
        print('    dash version too old! Upgrade to v23.0.0 or newer (v24 recommended)!', file=sys.stderr)
        raise deferral.RetrySilentlyException()
    min_peer = getattr(net.PARENT, 'MIN_PEER_PROTOCOL_VERSION', 70221)
    if net_info.get('protocolversion', 0) < min_peer:
        print('    dash protocol version too old: %s < %s!' % (net_info.get('protocolversion'), min_peer), file=sys.stderr)
        raise deferral.RetrySilentlyException()
    warnings = net_info.get('warnings')
    if warnings:
        print('    dashd warning: %s' % (warnings,), file=sys.stderr)

@deferral.retry('Error getting work from dashd:', 3)
@defer.inlineCallbacks
def getwork(dashd, net, use_getblocktemplate=True):
    def go():
        if use_getblocktemplate:
            return dashd.rpc_getblocktemplate(dict(mode='template'))
        else:
            return dashd.rpc_getmemorypool()
    try:
        start = time.time()
        work = yield go()
        end = time.time()
    except twisted_error.TimeoutError:
        print('    dashd RPC timeout - dashd may be busy or overloaded, retrying...', file=sys.stderr)
        raise deferral.RetrySilentlyException()
    except twisted_error.ConnectionRefusedError:
        print('    dashd connection refused - is dashd running?', file=sys.stderr)
        raise deferral.RetrySilentlyException()
    except jsonrpc.Error_for_code(-10): # Initial sync
        print('    Dash Core is in initial sync, waiting for blocks...', file=sys.stderr)
        raise deferral.RetrySilentlyException()
    except jsonrpc.Error_for_code(-32601): # Method not found
        use_getblocktemplate = not use_getblocktemplate
        try:
            start = time.time()
            work = yield go()
            end = time.time()
        except jsonrpc.Error_for_code(-32601): # Method not found
            print('Error: dash version too old or getblocktemplate unsupported! Upgrade to Dash Core v23.0.0 or newer (v24 recommended)!', file=sys.stderr)
            raise deferral.RetrySilentlyException()
    except jsonrpc.Error as e:
        # Catch any other JSON-RPC errors and handle them gracefully
        try:
            error_msg = str(e)
        except:
            error_msg = 'JSON-RPC error (code: %s)' % getattr(e, 'code', 'unknown')
        print('    dashd RPC error: %s' % error_msg, file=sys.stderr)
        raise deferral.RetrySilentlyException()

    # Include ALL transactions from getblocktemplate, in template order.
    # Per BIP 22, transactions are already ordered with dependencies before dependents.
    # Dash v24: use the stable txid rule for v2 Asset Unlocks and GBT hash when available.
    packed_transactions = []
    transaction_hashes = []
    transaction_instance_hashes = []
    transaction_raws = []
    transaction_fees = []
    for x in work.get('transactions', []):
        if isinstance(x, dict):
            packed = bytes.fromhex(x['data'])
            fee = x.get('fee', None)
            gbt_hash = x.get('hash', None)
        else:
            packed = bytes.fromhex(x)
            fee = None
            gbt_hash = None
        tx = dash_data.tx_type.unpack(packed)
        computed_hash = dash_data.txid_from_raw(packed)
        instance_hash = dash_data.instance_hash(packed)
        if gbt_hash:
            try:
                tx_hash = int(gbt_hash, 16)
            except Exception:
                tx_hash = computed_hash
            if tx_hash != computed_hash and p2pool.DEBUG:
                print('    WARNING: GBT tx hash differs from stable txid: %s != %064x' % (gbt_hash, computed_hash), file=sys.stderr)
        else:
            tx_hash = computed_hash
        packed_transactions.append(packed)
        transaction_hashes.append(tx_hash)
        transaction_instance_hashes.append(instance_hash)
        transaction_raws.append(packed)
        transaction_fees.append(fee)

    if 'height' not in work:
        work['height'] = (yield dashd.rpc_getblock(work['previousblockhash']))['height'] + 1
    elif p2pool.DEBUG:
        assert work['height'] == (yield dashd.rpc_getblock(work['previousblockhash']))['height'] + 1

    # Dash Payments
    packed_payments = []
    payment_amount = 0

    payment_objects = []
    if 'masternode' in work:
        if isinstance(work['masternode'], list):
            payment_objects += work['masternode']
        else:
            payment_objects += [work['masternode']]
    if 'superblock' in work:
        payment_objects += work['superblock']

    for obj in payment_objects:
        g={}
        if 'amount' in obj and obj['amount'] > 0:
            pm_script = None
            if obj.get('script'):
                # Script hex is authoritative (handles platform 0x6a, v24 multi-output,
                # duplicates and any non-P2PKH/P2SH script without address round-trip).
                g['payee'] = '!' + obj['script']
            elif obj.get('payee'):
                g['payee'] = str(obj['payee'])
            else:
                print('    dashd returned a payment without script or payee: %r' % (obj,), file=sys.stderr)
                raise deferral.RetrySilentlyException()
            g['amount'] = obj['amount']
            payment_amount += obj['amount']
            packed_payments.append(g)

    coinbase_payload = None
    if work.get('coinbase_payload'):
        coinbase_payload = bytes.fromhex(work['coinbase_payload'])
    if getattr(net.PARENT, 'REQUIRE_COINBASE_PAYLOAD', False):
        if not coinbase_payload or len(coinbase_payload) < 38:
            print('    dashd template has no valid CbTx coinbase_payload; refusing invalid DIP4 template', file=sys.stderr)
            raise deferral.RetrySilentlyException()

    # ChainLock stale-tip guard: never mine on a template that conflicts with a
    # known ChainLock or is behind it.
    if getattr(net.PARENT, 'CHAINLOCK_GUARD', False):
        try:
            cl = yield dashd.rpc_getbestchainlock()
            if isinstance(cl, dict) and cl.get('height') is not None:
                if cl['height'] >= work['height']:
                    print('    template height %s is behind ChainLock height %s; refreshing' % (work['height'], cl['height']), file=sys.stderr)
                    raise deferral.RetrySilentlyException()
                if (cl.get('height') == work['height'] - 1 and cl.get('blockhash')
                        and cl['blockhash'] != work['previousblockhash']):
                    print('    template previousblockhash %s conflicts with ChainLock %s; refreshing' % (work['previousblockhash'], cl['blockhash']), file=sys.stderr)
                    raise deferral.RetrySilentlyException()
        except deferral.RetrySilentlyException:
            raise
        except jsonrpc.Error:
            pass
        except Exception as e:
            if p2pool.DEBUG:
                print('    ChainLock guard skipped: %s' % (e,), file=sys.stderr)

    defer.returnValue(dict(
        version=work['version'],
        previous_block=int(work['previousblockhash'], 16),
        transactions=list(map(dash_data.tx_type.unpack, packed_transactions)),
        transaction_hashes=transaction_hashes,
        transaction_instance_hashes=transaction_instance_hashes,
        transaction_raws=transaction_raws,
        transaction_fees=transaction_fees,
        subsidy=work['coinbasevalue'],
        time=work['time'] if 'time' in work else work['curtime'],
        bits=dash_data.FloatingIntegerType().unpack(bytes.fromhex(work['bits'])[::-1]) if isinstance(work['bits'], str) else dash_data.FloatingInteger(work['bits']),
        coinbaseflags=bytes.fromhex(work['coinbaseflags']) if 'coinbaseflags' in work else b''.join(bytes.fromhex(x) for x in work['coinbaseaux'].values()) if 'coinbaseaux' in work else b'',
        height=work['height'],
        last_update=time.time(),
        use_getblocktemplate=use_getblocktemplate,
        latency=end - start,
        payment_amount = payment_amount,
        packed_payments = packed_payments,
        coinbase_payload = coinbase_payload,
    ))

@deferral.retry('Error submitting primary block: (will retry)', 10, 10)
def submit_block_p2p(block, factory, net):
    """Submit found block via Dash P2P network for fast propagation."""
    block_hash = net.PARENT.BLOCKHASH_FUNC(dash_data.block_header_type.pack(block['header']))
    
    if factory.conn.value is None:
        print('No dashd P2P connection when block submittal attempted! %s%064x' % (net.PARENT.BLOCK_EXPLORER_URL_PREFIX, block_hash), file=sys.stderr)
        raise deferral.RetrySilentlyException()
    
    # Serialize and send block
    try:
        print('P2P: Sending block %064x to dashd via P2P protocol...' % block_hash)
        print('P2P: Block header version: %d, prev: %064x' % (block['header']['version'], block['header']['previous_block']))
        print('P2P: Block has %d transactions' % len(block.get('txs', [])))
        factory.conn.value.send_block(block=block)
        print('P2P: Block sent successfully to dashd for network propagation')
    except Exception as e:
        print('P2P: ERROR sending block: %s' % e, file=sys.stderr)
        raise

@deferral.retry('Error submitting block: (will retry)', 10)
@defer.inlineCallbacks
def submit_block_rpc(block, ignore_failure, dashd, dashd_work, net):
    block_hash = net.PARENT.BLOCKHASH_FUNC(dash_data.block_header_type.pack(block['header']))
    pow_hash = net.PARENT.POW_FUNC(dash_data.block_header_type.pack(block['header']))
    block_height = block['header'].get('height', 'unknown')
    block_data = dash_data.block_type.pack(block).hex()
    spool_path = block_spool.save_pending(
        'primary', 'dash-%064x' % block_hash,
        {'hex': block_data, 'hash': '%064x' % block_hash})
    
    print('')
    print('=' * 70)
    print('BLOCK SUBMISSION STARTED at %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    print('  Block hash:   %064x' % block_hash)
    print('  POW hash:     %064x' % pow_hash)
    print('  Target:       %064x' % block['header']['bits'].target)
    print('  Prev block:   %064x' % block['header']['previous_block'])
    print('  Transactions: %d' % len(block.get('txs', [])))
    print('=' * 70)
    
    result = None
    success = False
    p2p_won_race = False
    
    if dashd_work.value['use_getblocktemplate']:
        try:
            block_data = dash_data.block_type.pack(block).hex()
            print('RPC: Calling submitblock with %d bytes of data...' % len(block_data))
            result = yield dashd.rpc_submitblock(block_data)
            print('RPC: submitblock returned: %r' % result)
        except jsonrpc.Error_for_code(-32601): # Method not found, for older litecoin versions
            result = yield dashd.rpc_getblocktemplate(dict(mode='submit', data=dash_data.block_type.pack(block).hex()))
        except Exception as e:
            print('RPC: submitblock ERROR: %s' % e, file=sys.stderr)
            raise
        # submitblock returns None on success, "duplicate" if block already known (P2P won the race!)
        # Other return values indicate errors: "inconclusive", "rejected", etc.
        success = result is None or result == 'duplicate'
        p2p_won_race = result == 'duplicate'
        
        # Check for specific error conditions
        if result is not None and result != 'duplicate':
            print('*** WARNING: submitblock returned error: %r ***' % result, file=sys.stderr)
            if 'inconclusive' in str(result).lower():
                print('    Block submission was inconclusive - may or may not be accepted', file=sys.stderr)
            elif 'rejected' in str(result).lower():
                print('    Block was REJECTED by the network!', file=sys.stderr)
            elif 'bad-prevblk' in str(result).lower():
                print('    Block has invalid previous block - chain may have moved!', file=sys.stderr)
            elif 'stale' in str(result).lower():
                print('    Block is STALE - another block was found first!', file=sys.stderr)
    else:
        result = yield dashd.rpc_getmemorypool(dash_data.block_type.pack(block).hex())
        success = result
        p2p_won_race = False
    success_expected = pow_hash <= block['header']['bits'].target
    
    print('BLOCK SUBMISSION RESULT (RPC):')
    if p2p_won_race:
        print('  *** P2P WON THE RACE! Block already propagated via P2P network ***')
        print('  RPC result: %s (this is expected when P2P submits first)' % str(result))
        print('  SUCCESS: Block was accepted!')
    else:
        print('  RPC accepted: %s (result: %s)' % (success, str(result)))
    print('  Expected success: %s' % success_expected)
    
    if (not success and success_expected and not ignore_failure) or (success and not success_expected):
        print('Block submittal result: %s (%r) Expected: %s' % (success, result, success_expected), file=sys.stderr)
    
    # Check chainlock status after submission (but skip if P2P already submitted it)
    if success and not p2p_won_race:
        yield check_block_chainlock(dashd, block_hash, net)
    block_spool.clear_pending(spool_path)

@defer.inlineCallbacks
def submit_block(block, ignore_failure, factory, dashd, dashd_work, net):
    """Submit block via multiple propagation channels for maximum reliability.
    
    Strategy:
    1. Multi-peer broadcast (if enabled) - parallel to many peers including local dashd
    2. Local dashd P2P - ALWAYS USED as critical fallback (synchronous)
    3. RPC submitblock - verification and final fallback
    
    NOTE: Local dashd P2P ALWAYS runs to ensure we never lose the block even if
    all remote peers fail or broadcaster has issues!
    """
    print('')
    print('=' * 80)
    print('BLOCK SUBMISSION PIPELINE STARTED')
    print('=' * 80)
    
    # Try multi-peer broadcast first if enabled
    broadcaster = get_broadcaster()
    broadcast_success = False
    broadcaster_peer_count = 0
    
    if broadcaster:
        print('PHASE 1: Multi-Peer Broadcast (PARALLEL to all peers)')
        try:
            success_count = yield broadcaster.broadcast_block(block)
            broadcaster_peer_count = success_count
            if success_count > 0:
                broadcast_success = True
                print('Multi-peer broadcast: SUCCESS (%d peers reached)' % success_count)
            else:
                print('Multi-peer broadcast: WARNING - 0 peers reached!', file=sys.stderr)
        except Exception as e:
            print('Multi-peer broadcast: ERROR - %s' % e, file=sys.stderr)
    else:
        print('PHASE 1: Multi-Peer Broadcast - DISABLED (not configured)')
    
    # ALWAYS submit to local dashd P2P as critical fallback!
    # This ensures the block reaches the network even if:
    # - Broadcaster fails completely
    # - All remote peers are unavailable
    # - Local dashd was not in broadcaster's peer list
    print('')
    print('PHASE 2: Local dashd P2P (CRITICAL FALLBACK - ALWAYS RUNS)')
    if broadcast_success:
        print('  Note: Multi-peer broadcast succeeded (%d peers)' % broadcaster_peer_count)
        print('  BUT we still send to local dashd P2P for guaranteed delivery!')
    else:
        print('  CRITICAL: Multi-peer broadcast failed - local dashd is our lifeline!')
    
    submit_block_p2p(block, factory, net)
    print('  Local dashd P2P: Block sent (synchronous)')
    
    # Always submit via RPC for verification
    print('')
    print('PHASE 3: RPC Verification (submitblock)')
    yield submit_block_rpc(block, ignore_failure, dashd, dashd_work, net)
    
    print('=' * 80)
    print('BLOCK SUBMISSION PIPELINE COMPLETE')
    print('  Multi-peer: %d peers' % broadcaster_peer_count)
    print('  Local dashd P2P: [OK] (always sent)')
    print('  RPC verification: [OK] (completed)')
    print('=' * 80)
    print('')

@defer.inlineCallbacks
def check_block_header(bitcoind, block_hash):
    try:
        yield bitcoind.rpc_getblockheader(block_hash)
    except jsonrpc.Error_for_code(-5):
        defer.returnValue(False)
    else:
        defer.returnValue(True)

@defer.inlineCallbacks
def check_block_chainlock(dashd, block_hash, net):
    """Check and log the chainlock status of a submitted block."""
    from twisted.internet import reactor
    
    # Skip chainlock check for regtest - no masternodes/chainlocks
    parent_name = getattr(net.PARENT, 'NAME', '') if hasattr(net, 'PARENT') else ''
    if 'regtest' in parent_name.lower():
        print('CHAINLOCK CHECK: Skipped (regtest mode has no chainlocks)')
        defer.returnValue(None)
    
    # Also skip if network doesn't have chainlocks explicitly disabled
    if hasattr(net, 'CHAINLOCK_ENABLED') and not net.CHAINLOCK_ENABLED:
        print('CHAINLOCK CHECK: Skipped (chainlocks disabled for this network)')
        defer.returnValue(None)
    
    # Wait a few seconds for block to propagate
    for delay in [2, 5, 10, 30, 60]:
        yield deferral.sleep(delay)
        try:
            block_info = yield dashd.rpc_getblock('%064x' % block_hash)
            chainlock = block_info.get('chainlock', False)
            confirmations = block_info.get('confirmations', 0)
            height = block_info.get('height', 'unknown')
            
            print('')
            print('CHAINLOCK STATUS CHECK (%ds after submission):' % delay)
            print('  Block hash:    %064x' % block_hash)
            print('  Height:        %s' % height)
            print('  Confirmations: %s' % confirmations)
            print('  ChainLock:     %s' % ('YES - LOCKED!' if chainlock else 'NO - not yet locked'))
            
            if chainlock:
                print('')
                print('*** BLOCK CHAINLOCKED SUCCESSFULLY! ***')
                print('  Explorer: %s%064x' % (net.PARENT.BLOCK_EXPLORER_URL_PREFIX, block_hash))
                print('')
                defer.returnValue(True)
            
            if confirmations < 0:
                print('')
                print('*** WARNING: BLOCK MAY BE ORPHANED (confirmations=%d) ***' % confirmations)
                print('  Another block may have been chainlocked at this height.')
                print('')
                # Check what block is at this height now
                try:
                    current_hash = yield dashd.rpc_getblockhash(height)
                    if current_hash != '%064x' % block_hash:
                        print('  Current block at height %s: %s' % (height, current_hash))
                        current_block = yield dashd.rpc_getblock(current_hash)
                        print('  Current block chainlock: %s' % current_block.get('chainlock', False))
                except Exception as e:
                    print('  Error checking current block: %s' % e)
                defer.returnValue(False)
                
        except jsonrpc.Error_for_code(-5):
            # Block not found in local node - possibly orphaned
            if delay == 2:  # Only log once on first check
                print('CHAINLOCK CHECK: Block %064x not found in local node' % block_hash)
            defer.returnValue(False)
        except Exception as e:
            # Suppress SSL import errors (expected when OpenSSL not installed)
            if 'OpenSSL' in str(e) or 'SSL' in str(type(e).__name__):
                pass  # Silently skip SSL errors
            else:
                print('CHAINLOCK CHECK: Error checking block: %s' % e)
    
    print('')
    print('*** WARNING: Block not chainlocked after 60 seconds ***')
    print('  Block may be at risk of being orphaned if another chainlock wins.')
    print('')
    defer.returnValue(False)
