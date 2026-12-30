#!/usr/bin/env bash
# Self-select mode on a private chain without a network: honest miners are accepted, one share is paid only once.
# Then stratum-test.py: messages before a login, a second login, addresses the wallet can't pay (ONLY=stratum: just that).
# ONLY=fuzz: fuzz-test.py, 40 seconds of broken messages.
# LATE_WALLET=1: the pool starts before its wallet.
# Usage: bash camo/selfselect-test.sh  [CAMO_BIN=... POOL_BIN_DIR=...]
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
CAMO_BIN=${CAMO_BIN:-$HOME/camo/build/release/bin}
POOL_BIN_DIR=${POOL_BIN_DIR:-$HERE/../build/release}
T=$(mktemp -d); DP=19970; WP=19971
cleanup(){ [ -n "${PPID_:-}" ] && kill "$PPID_" 2>/dev/null; [ -n "${WPID:-}" ] && kill "$WPID" 2>/dev/null; curl -s 127.0.0.1:$DP/stop_daemon >/dev/null; sleep 1; rm -rf "$T"; }
trap cleanup EXIT
node(){ "$CAMO_BIN/camod" --regtest --keep-fakechain --offline --fixed-difficulty "$1" --data-dir "$T/node" --rpc-bind-port $DP --p2p-bind-port 19974 --no-zmq \
  --non-interactive --detach --pidfile "$T/d.pid" --log-file "$T/d.log" >/dev/null
  for _ in $(seq 40); do curl -s 127.0.0.1:$DP/get_info | grep '"height"' >/dev/null && return; sleep .5; done; echo "FAIL: camod did not start"; exit 1; }
new(){ printf '\n' | "$CAMO_BIN/camo-wallet-cli" --offline --generate-new-wallet "$T/$1" --password '' --mnemonic-language English \
  --command address 2>/dev/null | grep -oE '\bC[1-9A-HJ-NP-Za-km-z]{94}\b' | head -1; }
POOL=$(new pool); MINER=$(new miner); [ -n "$POOL" ] && [ -n "$MINER" ] || { echo "FAIL: no test wallets"; exit 1; }
# Block 1 is CAMO's fixed allocation (three outputs), never a normal template: make a few easy blocks first.
node 1
curl -s 127.0.0.1:$DP/json_rpc -d "{\"jsonrpc\":\"2.0\",\"id\":0,\"method\":\"generateblocks\",\"params\":{\"amount_of_blocks\":5,\"wallet_address\":\"$MINER\"}}" | grep '"height"' >/dev/null || { echo "FAIL: no blocks"; exit 1; }
curl -s 127.0.0.1:$DP/stop_daemon >/dev/null; for _ in $(seq 40); do kill -0 "$(cat "$T/d.pid" 2>/dev/null)" 2>/dev/null || break; sleep .5; done; rm -f "$T/d.pid"
node 1000000
wallet(){ (cd "$T" && exec "$CAMO_BIN/camo-wallet-rpc" --wallet-file "$T/pool" --password '' --rpc-bind-port $WP --daemon-address 127.0.0.1:$DP \
  --trusted-daemon --non-interactive --log-file "$T/w.log" >"$T/w.out" 2>&1) & WPID=$!
for _ in $(seq 60); do [ -s "$T/camo-wallet-rpc.$WP.login" ] && curl -s -o /dev/null 127.0.0.1:$WP/json_rpc && break; sleep .5; done; }
[ -n "${LATE_WALLET:-}" ] || wallet
mkdir "$T/data"
sed -e "s/^pool-port = .*/pool-port = 19972/" -e "s/^webui-port = .*/webui-port = 19973/" -e "s/listen = .*/listen = 127.0.0.1/" \
  -e "s/^rpc-port = .*/rpc-port = $DP/" -e "s/^wallet-rpc-port = .*/wallet-rpc-port = $WP/" -e "s/^pool-wallet = .*/pool-wallet = $POOL/" \
  -e "s#^wallet-rpc-login-file.*#wallet-rpc-login-file = $T/camo-wallet-rpc.$WP.login#" -e "s/^pool-fee-wallet =.*//" \
  -e "s/^disable-self-select = .*/disable-self-select = 0/" -e "s/^pool-start-diff = .*/pool-start-diff = 20/" -e "s/^block-notified = .*/block-notified = 0/" -e "s/^template-timeout = .*/template-timeout = 5/" \
  -e "s#^data-dir = .*#data-dir = $T/data#" -e "s#^log-file =.*#log-file = $T/p.log#" "$POOL_BIN_DIR/pool.conf" > "$T/pool.conf"
(cd "$POOL_BIN_DIR" && exec ./monero-pool --config-file "$T/pool.conf" >"$T/p.out" 2>&1) & PPID_=$!
for _ in $(seq 60); do curl -s 127.0.0.1:19973/stats | grep '"network_height":[1-9]' >/dev/null && break; sleep .5; done
RC=0
if [ -n "${LATE_WALLET:-}" ]; then   # the pool started first: no view key yet, so no template can be checked
  login(){ python3 - "$MINER" <<'P'
import json, socket, sys
s = socket.create_connection(('127.0.0.1', 19972), 10); s.settimeout(10)
s.sendall((json.dumps({'id': 1, 'jsonrpc': '2.0', 'method': 'login', 'params': {'login': sys.argv[1], 'pass': 'x d=20', 'agent': 'test', 'mode': 'self-select'}}) + '\n').encode())
d = json.loads(s.makefile().readline()); print(d['error']['message'] if d.get('error') else 'accepted')
P
  }
  A=$(login); wallet; for _ in $(seq 60); do B=$(login); [ "$B" = accepted ] && break; sleep .5; done
  [[ "$A" == *"not ready"* && "$B" == accepted ]] && echo "PASS: without the wallet: $A; once it runs: $B" || { echo "FAIL: without the wallet: $A; once it runs: $B"; RC=1; }
fi
if [ "${ONLY:-}" = fuzz ]; then python3 "$HERE/fuzz-test.py" 19972 $DP "$MINER" "$POOL" 19973 "${SECONDS_:-40}"; exit $?; fi
[ "${ONLY:-}" = stratum ] || python3 "$HERE/selfselect-test.py" 19972 $DP "$MINER" "$POOL" 19973 || RC=1
python3 "$HERE/stratum-test.py" 19972 $DP "$MINER" 19973 $WP "$T/camo-wallet-rpc.$WP.login" || RC=1
[ $RC = 0 ] || { tail -5 "$T/p.log"; tail -3 "$T/p.out"; }
exit $RC
