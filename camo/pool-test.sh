#!/usr/bin/env bash
# CAMO pool end-to-end test on a private regtest chain (no network).
#  1. fresh chain at height 0, so the pool's first job is BLOCK 1 (consensus-fixed allocation coinbase)
#  2. XMRig mines through the pool; checks shares accepted and blocks found
#  3. matures the pool's blocks and waits for the pool's payout round
#  4. checks the miner got paid and the 1% fee reached the (stand-in) fee wallet
# Usage: bash camo/pool-test.sh  [CAMO_BIN=... POOL_BIN=... XMRIG=... FIXED_DIFF=...]
set -uo pipefail
CAMO_BIN=${CAMO_BIN:-/home/user/camo/build/release/bin}
POOL_DIR=${POOL_DIR:-$(cd "$(dirname "$0")/.." && pwd)/build/release}
XMRIG=${XMRIG:-/home/user/xmrig-src/xmrig/build/xmrig}
FIXED_DIFF=${FIXED_DIFF:-2000}   # ~6 s blocks for 2 XMRig threads
T=$(mktemp -d); DP=19950; WP=19951; PP=19952; UI=19953
log(){ echo "[$(date -u +%H:%M:%S)] $*"; }
d(){ curl -s 127.0.0.1:$DP/json_rpc -d "{\"jsonrpc\":\"2.0\",\"id\":0,\"method\":\"$1\",\"params\":${2:-{\}}}"; }
w(){ curl -s --digest -u "$(cat $T/camo-wallet-rpc.$WP.login 2>/dev/null)" 127.0.0.1:$WP/json_rpc -d "{\"jsonrpc\":\"2.0\",\"id\":0,\"method\":\"$1\",\"params\":${2:-{\}}}"; }
j(){ python3 -c "import sys,json;r=json.load(sys.stdin);print($1)"; }
height(){ curl -s 127.0.0.1:$DP/get_info | j "r['height']"; }
cleanup(){ [ -f $T/x.pid ] && kill "$(cat $T/x.pid)" 2>/dev/null; pkill -f "monero-pool --config-file $T/pool.conf"
  w close_wallet >/dev/null 2>&1; [ -f $T/w.pid ] && kill "$(cat $T/w.pid)" 2>/dev/null
  curl -s 127.0.0.1:$DP/stop_daemon >/dev/null 2>&1; }
trap cleanup EXIT
log "workdir $T"

"$CAMO_BIN/camod" --regtest --offline --fixed-difficulty "$FIXED_DIFF" --data-dir $T/node --rpc-bind-port $DP \
  --p2p-bind-port 19954 --zmq-rpc-bind-port 19955 --non-interactive --detach --pidfile $T/d.pid --log-file $T/d.log >/dev/null
# the pool logs in with the file camo-wallet-rpc writes (in the folder it starts from)
(cd $T && exec "$CAMO_BIN/camo-wallet-rpc" --wallet-dir $T --rpc-bind-port $WP --daemon-address 127.0.0.1:$DP \
  --trusted-daemon --non-interactive --log-file $T/w.log >/dev/null 2>&1) & echo $! > $T/w.pid
for i in $(seq 60); do w get_version | grep -q result && d get_info | grep -q result && break; sleep 1; done

mk(){ w create_wallet "{\"filename\":\"$1\",\"password\":\"\",\"language\":\"English\"}" >/dev/null
      w get_address '{"account_index":0}' | j "r['result']['address']"; }
MINER=$(mk miner); w close_wallet >/dev/null
MKT=$(mk marketing); w close_wallet >/dev/null
DUMMY=$(mk dummy); w close_wallet >/dev/null   # receives the maturing blocks, so they don't muddy the balances
POOL=$(mk pool)   # stays open: the pool pays out from it
log "height $(height); pool ${POOL:0:10}… marketing ${MKT:0:10}… miner ${MINER:0:10}…"

sed -e "s/^pool-port = .*/pool-port = $PP/" -e "s/^webui-port = .*/webui-port = $UI/" \
    -e "s/^pool-listen = .*/pool-listen = 127.0.0.1/" -e "s/^webui-listen = .*/webui-listen = 127.0.0.1/" \
    -e "s/^rpc-port = .*/rpc-port = $DP/" -e "s/^wallet-rpc-port = .*/wallet-rpc-port = $WP/" \
    -e "s#^wallet-rpc-login-file =.*#wallet-rpc-login-file = $T/camo-wallet-rpc.$WP.login#" \
    -e "s/^pool-wallet = .*/pool-wallet = $POOL/" -e "s/^pool-fee-wallet =.*/pool-fee-wallet = $MKT/" \
    -e "s/^pool-fee = .*/pool-fee = 0.01/" -e "s/^payment-threshold = .*/payment-threshold = 0.1/" \
    -e "s#^data-dir = .*#data-dir = $T/pooldata#" -e "s#^log-file =.*#log-file = $T/pool.log#" \
    -e "s/^log-level = .*/log-level = 4/" -e "s/^pool-start-diff = .*/pool-start-diff = 200/" \
    -e "s#^pid-file =.*#pid-file = $T/p.pid#" -e "s/^block-notified = .*/block-notified = 0/" \
    "$POOL_DIR/pool.conf" > $T/pool.conf
mkdir -p $T/pooldata
(cd "$POOL_DIR" && ./monero-pool --config-file $T/pool.conf >>$T/pool.out 2>&1 &)
for i in $(seq 30); do curl -s 127.0.0.1:$UI/stats | grep -q pool_hashrate && break; sleep 1; done
curl -s 127.0.0.1:$UI/stats >/dev/null || { log "FAIL: pool did not start"; tail -20 $T/pool.out $T/pool.log; exit 1; }
log "pool up (stratum $PP, web $UI)"

"$XMRIG" -a rx/0 -o 127.0.0.1:$PP -u "$MINER" -p camo-test --threads 2 --donate-level 0 --no-color --print-time 30 \
  --log-file $T/xmrig.log >/dev/null 2>&1 & echo $! > $T/x.pid
log "xmrig started (2 threads); waiting for the pool to find block 1"

for i in $(seq 120); do [ "$(height)" -ge 2 ] && break; sleep 5; done
H=$(height); log "chain height $H after pool mining"
if [ "$H" -lt 2 ]; then
  log "FAIL: block 1 was not mined through the pool"
  grep -iE "error|reject|block" $T/pool.log | tail -15; grep -iE "accepted|rejected|error" $T/xmrig.log | tail -5; exit 1
fi
d get_block '{"height":1}' | j "'block 1 coinbase outputs:', [o['amount']/1e12 for o in json.loads(r['result']['json'])['miner_tx']['vout']]"

until [ "$(height)" -ge 6 ]; do sleep 5; done
kill "$(cat $T/x.pid)"; rm -f $T/x.pid
POOL_TOP=$(( $(height) - 1 ))   # last block the pool mined
log "stopped xmrig at height $(height); xmrig: $(grep -c 'accepted' $T/xmrig.log) accepted, $(grep -c 'rejected' $T/xmrig.log) rejected shares"
grep -iE "block .*(found|submitted|accepted)|Block .* at height" $T/pool.log | tail -8
d get_block_headers_range "{\"start_height\":1,\"end_height\":$(( $(height) - 1 ))}" | j "[(h['height'], h['reward']/1e12) for h in r['result']['headers']]"

# Filler blocks come from XMRig solo-mining to a throwaway wallet (the mining guide's option B).
# (camod's generateblocks uses a slow single-thread miner: far too slow at a real difficulty.)
solo_until(){ "$XMRIG" -a rx/0 --daemon -o 127.0.0.1:$DP -u "${2:-$DUMMY}" --threads 2 --donate-level 0 --no-color \
    --log-file $T/xmrig-solo.log >/dev/null 2>&1 & local pid=$!
  until [ "$(height)" -ge "$1" ]; do sleep 3; done; kill $pid; wait $pid 2>/dev/null; }
# Float: with pool-fee-wallet set, the pool pays out 100% of each unlocked block (99% miners, 1% fee wallet),
# so the pool wallet needs a little extra CAMO for the network fees on payout transactions. Operators deposit
# a few CAMO once; here the first two filler blocks are mined to the pool wallet instead.
log "float: mining 2 blocks to the pool wallet to cover payout network fees"
solo_until $(( $(height) + 2 )) "$POOL"
# The pool checks its blocks only when the chain is >= 69 high, looking at heights top-69..top-60, on each
# new height it notices. Stop at heights where that window covers the pool's blocks, and give it time to look.
MATURE=$(( POOL_TOP + 65 )); [ $MATURE -lt 70 ] && MATURE=70
log "maturing: solo-mining to height $MATURE with XMRig --daemon"
solo_until $MATURE; sleep 30
for i in $(seq 90); do grep -qE "Payout on block|fixed allocation block" $T/pool.log && break; sleep 2; done
grep -E "Payout on block|fixed allocation block" $T/pool.log | sed 's/^/  pool: /'
# A payout transaction needs 15 decoys (ring 16) among outputs that are already unlocked (60 blocks deep).
# At height ~70 a fresh chain has only ~10 of them ("not enough outputs to use"), so deepen it first.
log "deepening the chain to height 100 so payouts can form rings of 16"
solo_until 100
log "height $(height); waiting up to 12 min for the pool's payout round"
for i in $(seq 72); do grep -qiE "Sending payment|transfer successful|with wallet transfer" $T/pool.log && break; sleep 10; done
sleep 5; grep -iE "allocation block|Payout on block|Sending payment|transfer successful|wallet transfer" $T/pool.log | tail -10
log "confirming the payout transactions (12 more blocks)"
solo_until $(( $(height) + 12 ))

w close_wallet >/dev/null
declare -A BAL
for name in miner marketing; do
  w open_wallet "{\"filename\":\"$name\",\"password\":\"\"}" >/dev/null; w refresh >/dev/null
  BAL[$name]=$(w get_balance '{"account_index":0}' | j "r['result']['balance']")
  log "$name received $(python3 -c "print(${BAL[$name]}/1e12)") CAMO"
  w close_wallet >/dev/null
done

# What the pool actually earned: rewards of the blocks it mined, excluding block 1 (the allocation)
EARNED=$(d get_block_headers_range "{\"start_height\":2,\"end_height\":$POOL_TOP}" | j "sum(h['reward'] for h in r['result']['headers'])")
log "pool-mined blocks 2..$POOL_TOP earned $(python3 -c "print($EARNED/1e12)") CAMO"
RC=0
grep -q "fixed allocation block" $T/pool.log && log "PASS: pool skipped block 1 (allocation) when paying out" \
  || { log "FAIL: pool did not skip block 1 when paying out"; RC=1; }
python3 - "${BAL[miner]}" "${BAL[marketing]}" "$EARNED" <<'EOF' || RC=1
import sys
miner, mkt, earned = map(int, sys.argv[1:])
ok = True
def check(cond, msg):
    global ok
    print(("PASS: " if cond else "FAIL: ") + msg); ok &= cond
check(miner > 0, "miner was paid")
check(mkt > 0, "fee wallet received the pool fee")
check(miner + mkt <= earned, "payouts never exceed what the pool earned (block 1 not credited)")
if miner + mkt:
    print(f"fee share of payouts: {mkt / (miner + mkt) * 100:.2f}% (expect ~1%)")
sys.exit(0 if ok else 1)
EOF
log "done (logs in $T)"; exit $RC
