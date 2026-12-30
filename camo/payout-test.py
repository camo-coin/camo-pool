#!/usr/bin/env python3
"""What the pool does when a payout fails: miners keep their balance, and nobody is paid twice (about 30 seconds).
A small stand-in wallet answers the pool; the balances are written straight into the pool's database.
Usage: python3 camo/payout-test.py <CAMO address>      needs: pip install lmdb, and the pool built with a short timeout:
  make release CFLAGS=-DPAYOUT_TIMEOUT=3   (never use that build for real)      POOL_BIN_DIR=... for another folder"""
import http.server, json, lmdb, os, re, shutil, struct, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
B = os.environ.get('POOL_BIN_DIR', os.path.join(HERE, '..', 'build', 'release'))
ADDR = sys.argv[1]
KEY = ADDR.encode().ljust(128, b'\0')
BAD = ADDR[:-1] + ('2' if ADDR[-1] == '1' else '1')       # the wallet refuses this one, and the whole payment with it


class Case:
    def __init__(self, port, bad=False):
        self.port, self.dir, self.answer, self.seen, self.ready = port, tempfile.mkdtemp(prefix='payout-'), 'ok', 0, True
        os.mkdir(self.dir + '/data')
        case = self

        class Wallet(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length'])); method = json.loads(raw)['method']
                out = {'result': {'key': '00' * 32, 'version': 1}}
                if method == 'get_version' and not case.ready:
                    return self.connection_close()
                if method == 'transfer_split':
                    case.seen += 1
                    a = case.answer
                    if a == 'late': time.sleep(5)
                    if a == 'cut': return self.connection_close()
                    if a == 'crash': case.proc.kill()
                    out = {'result': {'tx_hash_list': ['ab' * 32]}}
                    if isinstance(a, int): out = {'error': {'code': a, 'message': 'error %d' % a}}
                    if a == 'odd': out = {'result': {}}
                    if BAD.encode() in raw: out = {'error': {'code': -2, 'message': 'wrong address'}}
                elif method not in ('get_version', 'query_key'):
                    out = {'error': {'code': -9, 'message': 'busy'}}
                body = json.dumps(dict(out, id='0', jsonrpc='2.0')).encode()
                try:
                    self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers()
                    self.wfile.write(body)
                except OSError: pass

            def connection_close(self): self.close_connection = True; self.connection.shutdown(2)

        srv = http.server.ThreadingHTTPServer(('127.0.0.1', port), Wallet)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        conf = open(B + '/pool.conf').read()
        for k, val in {'pool-port': port + 1, 'webui-port': port + 2, 'pool-listen': '127.0.0.1', 'webui-listen': '127.0.0.1',
                       'rpc-port': port, 'wallet-rpc-port': port, 'pool-wallet': ADDR, 'pool-fee-wallet': '', 'rpc-timeout': 3,
                       'data-dir': self.dir + '/data', 'log-file': self.dir + '/p.log'}.items():
            conf = re.sub(r'(?m)^%s =.*' % k, '%s = %s' % (k, val), conf)
        open(self.dir + '/pool.conf', 'w').write(conf)
        self.run(1.5)                                     # creates the database
        with self.db() as env, env.begin(write=True) as t:
            for k in [KEY] + [BAD.encode().ljust(128, b'\0')] * bad:
                t.put(k, struct.pack('<Q', 5 * 10**12), db=env.open_db(b'balance', t, create=False))

    def db(self): return lmdb.open(self.dir + '/data', max_dbs=10)

    def run(self, seconds):                               # a pool makes its payout round right after its start
        self.proc = subprocess.Popen(['./monero-pool', '--config-file', self.dir + '/pool.conf'], cwd=B,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(seconds); self.proc.terminate(); self.proc.wait()

    def state(self):                                      # (balance, payments stored, payouts asked, on hold)
        with self.db() as env, env.begin() as t:
            bal = struct.unpack('<Q', t.get(KEY, db=env.open_db(b'balance', t, create=False)))[0]
            n = t.stat(env.open_db(b'payments', t, create=False))['entries']
        return bal / 1e12, n, self.seen, os.path.exists(self.dir + '/data/payout-hold')


def case(port, name, answer, first, then, ready=True, second=None, between=None, bad_address=False):
    c, bad = Case(port, bad_address), []
    c.answer, c.ready = answer, ready
    c.run(5); s = c.state()
    if s != first: bad.append('first round %s, expected %s' % (s, first))
    if between: os.rename(c.dir + '/data/payout-hold', c.dir + '/data/payout-sent') if between == 'sent' \
        else os.unlink(c.dir + '/data/payout-hold')
    c.answer, c.ready = second or answer, True
    c.run(5); s = c.state()
    if s != then: bad.append('next round %s, expected %s' % (s, then))
    if not bad: shutil.rmtree(c.dir)
    return ('FAIL: ' if bad else 'PASS: ') + name + (' (%s; %s)' % ('; '.join(bad), c.dir) if bad else ''), bool(bad)


HOLD = (5.0, 0, 1, True)
cases = [
    ('paid: balance 0, one payment, not paid again', 'ok', (0.0, 1, 1, False), (0.0, 1, 1, False)),
    ('"not enough money": balance kept, paid next time', -17, (5.0, 0, 1, False), (0.0, 1, 2, False), True, 'ok'),
    ('locked money: balance kept, paid next time', -37, (5.0, 0, 1, False), (0.0, 1, 2, False), True, 'ok'),
    ('unclear error: payouts stop, balance kept', -4, HOLD, HOLD, True, 'ok'),
    ('daemon busy (maybe half sent): payouts stop', -3, HOLD, HOLD, True, 'ok'),
    ('answer too late: payouts stop, not paid twice', 'late', HOLD, HOLD, True, 'ok'),
    ('connection cut: payouts stop, not paid twice', 'cut', HOLD, HOLD, True, 'ok'),
    ('unreadable answer: payouts stop', 'odd', HOLD, HOLD, True, 'ok'),
    ('pool killed while paying: payouts stop, not paid twice', 'crash', HOLD, HOLD, True, 'ok'),
    ('operator: it was sent, stored as paid', 'late', HOLD, (0.0, 1, 1, False), True, 'ok', 'sent'),
    ('operator: it was not sent, paid again', 'cut', HOLD, (0.0, 1, 2, False), True, 'ok', 'unsent'),
    ('wallet not running yet: no hold, paid next time', 'ok', (5.0, 0, 0, False), (0.0, 1, 1, False), False),
    ('an address the wallet refuses is left out, the others are paid', 'ok', (0.0, 1, 1, False), (0.0, 1, 1, False), True, None, None, True),
]
with ThreadPoolExecutor(7) as pool:
    results = list(pool.map(lambda x: case(20100 + 10 * x[0], *x[1]), enumerate(cases)))
print('\n'.join(r[0] for r in results))
print('ALL PASS' if not any(r[1] for r in results) else '%d FAILED' % sum(r[1] for r in results))
sys.exit(any(r[1] for r in results))
