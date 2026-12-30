#!/usr/bin/env bash
# The pool's login at camo-wallet-rpc, on a private chain without a network (about a minute).
# Usage: bash camo/login-test.sh  [CAMO_BIN=... POOL_BIN_DIR=...]
set -uo pipefail
CAMO_BIN=${CAMO_BIN:-$HOME/camo/build/release/bin}
POOL_BIN_DIR=${POOL_BIN_DIR:-$(cd "$(dirname "$0")/.." && pwd)/build/release}
T=$(mktemp -d); DP=19960; WP=19961; RC=0
cleanup(){ curl -s 127.0.0.1:$DP/stop_daemon >/dev/null; stop_wallet; rm -rf "$T"; }
stop_wallet(){ [ -n "${WPID:-}" ] && kill "$WPID" 2>/dev/null && wait "$WPID" 2>/dev/null; WPID=; }
trap cleanup EXIT
"$CAMO_BIN/camod" --regtest --offline --data-dir "$T/node" --rpc-bind-port $DP --p2p-bind-port 19964 --no-zmq \
  --non-interactive --detach --pidfile "$T/d.pid" --log-file "$T/d.log" >/dev/null
ADDR=$(printf '\n' | "$CAMO_BIN/camo-wallet-cli" --offline --generate-new-wallet "$T/w" --password '' --mnemonic-language English \
  --command address 2>/dev/null | grep -oE '\bC[1-9A-HJ-NP-Za-km-z]{94}\b' | head -1)
wallet(){ stop_wallet; (cd "$T" && exec "$CAMO_BIN/camo-wallet-rpc" --wallet-file "$T/w" --password '' --rpc-bind-port $WP \
    --daemon-address 127.0.0.1:$DP --trusted-daemon --non-interactive --log-file "$T/w.log" "$@" >"$T/w.out" 2>&1) & WPID=$!
  for _ in $(seq 40); do curl -s -o /dev/null 127.0.0.1:$WP/json_rpc && return; sleep .5; done; echo "wallet did not start"; tail -5 "$T/w.out"; }
# pool <login file or ""> <text the log must have> <text it must not have> <what this shows>
pool(){ rm -rf "$T/data" "$T/p.log"; mkdir "$T/data"
  sed -e "s/^pool-port = .*/pool-port = 19962/" -e "s/^webui-port = .*/webui-port = 19963/" -e "s/listen = .*/listen = 127.0.0.1/" \
    -e "s/^rpc-port = .*/rpc-port = $DP/" -e "s/^wallet-rpc-port = .*/wallet-rpc-port = $WP/" -e "s/^wallet-rpc-login-file.*//" \
    -e "s/^pool-wallet = .*/pool-wallet = $ADDR/" -e "s/^pool-fee-wallet =.*//" -e "s/^log-level = .*/log-level = 5/" \
    -e "s#^data-dir = .*#data-dir = $T/data#" -e "s#^log-file =.*#log-file = $T/p.log#" "$POOL_BIN_DIR/pool.conf" > "$T/pool.conf"
  echo "wallet-rpc-login-file = $1" >> "$T/pool.conf"
  (cd "$POOL_BIN_DIR" && exec ./monero-pool --config-file "$T/pool.conf" >"$T/p.out" 2>&1) & local pid=$!
  for _ in $(seq 20); do grep -qE "$2" "$T/p.log" 2>/dev/null && break; sleep .5; done; sleep .5
  local up=no; kill -0 $pid 2>/dev/null && up=yes; kill $pid 2>/dev/null; wait $pid 2>/dev/null
  if [ $up = yes ] && grep -qE "$2" "$T/p.log" && ! { [ -n "$3" ] && grep -qE "$3" "$T/p.log"; }; then echo "PASS: $4"
  else echo "FAIL: $4 (running: $up)"; grep -iE "wallet|view|HTTP|error" "$T/p.log" | tail -6; tail -3 "$T/p.out"; RC=1; fi; }
KEY="Read the pool view-key from the wallet"
wallet                                            # normal start: camo-wallet-rpc makes its own login file
L=$(ls "$T"/*.login 2>/dev/null | head -1); [ -n "$L" ] || { echo "FAIL: no login file from camo-wallet-rpc"; exit 1; }
pool "$L" "$KEY" "refused|WITHOUT" "logs in with the file camo-wallet-rpc wrote"
grep -qF "$(cut -d: -f2 "$L")" "$T/p.log" "$T/p.out" && { echo "FAIL: the password is in the pool's log"; RC=1; } || echo "PASS: the password is not in the pool's log"
pool "" "wants a login" "$KEY" "without a login file it is refused, with a clear message"
echo "monero:wrong" > "$T/bad"; pool "$T/bad" "refused the login" "$KEY" "a wrong password is refused, tried once"
# two questions at the start (view key, payout), each asked once
N=$(grep -c "refused the login" "$T/p.log"); [ "$N" -le 2 ] || { echo "FAIL: tried more often than once per question ($N)"; RC=1; }
echo "nonsense" > "$T/bad"; pool "$T/bad" "no usable user:password" "$KEY" "a broken login file"
pool "$T/missing" "Can't open wallet-rpc-login-file" "$KEY" "a missing login file"
wallet; pool "$L" "$KEY" "refused" "a new password after a wallet restart"
wallet --rpc-login 'pool:p4ss: with, odd=chars'; echo 'pool:p4ss: with, odd=chars' > "$T/own"
pool "$T/own" "$KEY" "refused" "an own user and password with odd characters"
wallet --disable-rpc-login; pool "$T/own" "WITHOUT a login" "refused" "warns when the wallet asks for no login"
pool "" "$KEY" "WITHOUT|refused" "works as before without a login"
stop_wallet; pool "$T/own" "Request failure|HTTP status code 0" "$KEY" "the wallet is down: an error, and the pool keeps running"
[ $RC = 0 ] && echo "ALL PASS"; exit $RC
