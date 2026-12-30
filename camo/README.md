# CAMO pool: operator notes

CAMO has **no official pool**. This code is for community pool operators: you run the pool, you choose the
fee, and the fee goes to your own wallet. The CAMO project does not run, endorse or vouch for any pool.

This repo is [jtgrassie/monero-pool](https://github.com/jtgrassie/monero-pool) (BSD-3, latest upstream commit
`db16e73`, all commits by its author) adapted for CAMO. Upstream is the git remote `upstream`; review any
upstream change before merging it.

## CAMO changes
- **Block 1 is never paid out.** CAMO's block 1 coinbase is fixed by consensus to the disclosed allocation
  (founder / marketing / burn) and pays the miner nothing, but `camod` reports its full 640,000 CAMO as the
  block "reward". Unpatched, the pool would credit that to whoever mined block 1 and try to pay it from later
  blocks. `payout_block()` skips height 1 (`CAMO_ALLOCATION_HEIGHT`).
- **The pool logs in to the wallet** (`wallet-rpc-login-file`), so `camo-wallet-rpc` no longer runs without a password.
- **A failed payout no longer costs miners their balance.** Upstream set the balances to zero and stored a payment even
  when the wallet answered with an error such as "not enough money", and paid again when the answer came too late.
  Now balances change only after the wallet confirmed the payout, and payouts stop when the outcome is unknown.
- **Self-select mode checks the miner's template** (reserved bytes of the job, height, previous block). Before, one share could be
  submitted again under every new job and was paid each time. The mode is now off by default (`disable-self-select = 1`):
  very few miners need it. Test: `bash camo/selfselect-test.sh`.
  It also waits for the pool wallet's view key, which must fit `pool-wallet`. `LATE_WALLET=1` tests a pool that starts first.
  A template with another type of output is refused; it ended the pool program before.
- **Nothing works before a login.** A share sent without one crashed the pool. One login per connection.
- **Only addresses the wallet can pay may log in**, and a payout leaves out any other that is already in the database (see
  "Not paid" in the log). Before, one crafted address made the wallet refuse everybody's payment.
- Known limit of linked pools (`upstream-host`): after an interruption, shares or blocks stored in the same second as the last one
  sent, or for an older height, are not sent again. One pool without an upstream is not affected.
- `ONLY=fuzz bash camo/selfselect-test.sh` sends tens of thousands of broken messages to a private pool, which must survive.
- `BLOCK_TIME` 60 s (network hashrate stat only).
- Web page title/header "CAMO Mining Pool"; `pool.conf` defaults to CAMO ports and `block-notified = 1`.
- Addresses are parsed with CAMO's own prefixes when built against the CAMO tree.

## Build (Linux)
Build CAMO first (`~/camo/build/release`), then:
```bash
sudo apt install liblmdb-dev libevent-dev libjson-c-dev uuid-dev xxd
MONERO_ROOT=$HOME/camo MONERO_BUILD_ROOT=$HOME/camo/build/release make release
```
The binary and a copy of `pool.conf` land in `build/release/`.

## Run
1. `camod` (synced), started with block notification so the pool hears about new blocks at once:
   `camod --block-notify '/usr/bin/pkill -USR1 monero-pool'`
2. `camo-wallet-rpc` with the **pool wallet** open on `wallet-rpc-port` (19744 in the sample config), bound to
   127.0.0.1 only. The pool pays miners from this wallet. Read "Protect the pool wallet" below first.
3. Edit `pool.conf`: `pool-wallet` (the pool wallet's address), `pool-fee = 0.01`,
   `pool-fee-wallet` = **your own** address for the pool fee (you set the fee; tell miners what it is), `payment-threshold`, listen addresses.
   The pool logs "Invalid fee wallet; ignoring" and keeps the fee in the pool wallet if the fee address is
   wrong: check the startup log.
4. `./monero-pool --config-file pool.conf`. Stratum on 4242, stats page on 4243 (put HTTPS in front).

### Protect the pool wallet
Never start `camo-wallet-rpc` with `--disable-rpc-login`: every program on the server that can reach its port could then
send the pool's coins. Without that option it makes a new random password at each start and writes it to
`camo-wallet-rpc.19744.login` in the folder it was started from. Point the pool to that file:
```
wallet-rpc-login-file = /home/camopool/camo-wallet-rpc.19744.login
```
The pool reads the file at every login, so a wallet restart needs nothing else. (Your own `--rpc-login` works too: put
`user:password` in a file that only the pool's user can read.) The pool's log says so if the wallet refuses the login or
asks for none. Also:
- Start it with `--rpc-bind-ip 127.0.0.1` and never open port 19744 to the outside.
- Run the pool and `camo-wallet-rpc` as their own user (here `camopool`). Extra protection: let only that user reach the port:
  ```bash
  sudo iptables -A OUTPUT -o lo -p tcp --dport 19744 -m owner ! --uid-owner camopool -j REJECT
  ```
  Save the rule so that it survives a restart (`iptables-persistent` on Debian and Ubuntu). To check it, run
  `curl http://127.0.0.1:19744/json_rpc` as another user: it must be refused. (The `root` user can always get around it.)
- Don't run a website, a bot or anything else you don't fully trust on the same server.
- Keep only what the next payouts need in the pool wallet, and move the rest to a wallet on another computer.

### Keep a float in the pool wallet
With a separate fee wallet the pool pays out **100%** of each unlocked block (99% to miners, 1% to the fee
wallet), so nothing is left for the network fee on payout transactions and `transfer_split` fails with
"not enough money". Deposit a few CAMO into the pool wallet once (each payout costs about 0.001 CAMO) and top it
up when it runs low. Unpaid balances are kept and retried every 10 minutes.

### When payouts stop
Right before it pays, the pool writes `payout-hold` in its `data-dir`, with the addresses and amounts. It removes the
file as soon as it knows the outcome. If the wallet's answer never came (timeout, crash, lost connection, an unclear
error), the file stays, the log says `PAYOUTS STOPPED`, and nobody is paid until you have checked. No balance is lost.
1. Look in the pool wallet (`show_transfers`) for a payout at that time with those amounts.
2. **Not sent:** delete `payout-hold`. The pool pays the balances in its next round.
3. **Sent:** rename it to `payout-sent`. The pool then stores those payments as paid, without sending anything.
4. **Partly sent** (a big payout can be several transactions): delete the lines that were not sent, then rename the file.

**Ran an older version?** If a payout ever failed there, miners may have lost a balance: look for
`Error seen on transfer` in the pool's log. Each of those lines is a payment that was recorded but not made.

### Don't let it fall behind
The pool checks its blocks for payout using a 10-block window 60 blocks back, each time it sees a new height.
If it is down (or blind) for more than ~10 blocks, blocks found just before that are never checked and their
miners are never credited; the coins stay in the pool wallet. Run it under systemd with restart, use
`--block-notify`, and if it ever happens, credit those miners by hand from the pool's share records.

### Miners
XMRig must be told the algorithm: `xmrig -a rx/0 -o <pool>:4242 -u <CAMO address> -p <rig name>`.
Without `-a rx/0` it fails to log in ("unknown algorithm ... login error code: 6").

## Test
`camo/login-test.sh` (about a minute): the wallet login, right and wrong, with a real `camo-wallet-rpc`.
`camo/payout-test.py` (half a minute): payouts that fail, come late or are cut off. See the top of each file.

`camo/pool-test.sh` runs the whole thing on a private regtest chain: XMRig mines block 1 through the pool
(must carry the allocation), more blocks are mined and matured with XMRig solo mining, the pool's payout round
runs, and it checks block 1 was skipped, the miner was paid, the fee wallet got ~1%, and payouts never exceed
what the pool earned. Paths: `CAMO_BIN`, `XMRIG` (an XMRig built with `--donate-level 0` allowed).

Last run (Nov 3 2026, CAMO 0.18.5.4 build, XMRig 6.26.0, 2 threads): block 1 mined through the pool with the
allocation (489,600 / 54,400 / 96,000); blocks 2-5 mined through the pool (64 shares accepted, 0 rejected);
pool skipped block 1 at payout; miner received 67.2479 CAMO and the fee wallet 0.6793 CAMO
(1.00%), together exactly what blocks 2-5 earned. PASS.
