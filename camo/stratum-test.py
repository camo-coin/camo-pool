#!/usr/bin/env python3
"""What a stranger can send to the stratum port, on a PRIVATE regtest chain (started by selfselect-test.sh):
nothing works before a login, one login per connection, and only addresses the wallet can pay may log in.
  python3 stratum-test.py <pool port> <camod rpc port> <miner address> <webui port> <wallet rpc port> <wallet login file>
Prints one line per check. Talks to 127.0.0.1 only."""
import json, socket, subprocess, sys, time, urllib.request
PP, DP, MINER, UI, WP, LOGIN = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), sys.argv[6]
A = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
SIZES = [0, 2, 3, 5, 6, 7, 9, 10, 11]
M = 2**64 - 1


def keccak(data):
    def rol(x, n): return ((x << n) | (x >> (64 - n))) & M if n else x
    p = bytearray(data) + b'\x01' + b'\0' * (135 - len(data) % 136); p[-1] |= 0x80
    s = [[0] * 5 for _ in range(5)]
    for o in range(0, len(p), 136):
        for i in range(17): s[i % 5][i // 5] ^= int.from_bytes(p[o + 8 * i:o + 8 * i + 8], 'little')
        r = 1
        for _ in range(24):
            c = [s[x][0] ^ s[x][1] ^ s[x][2] ^ s[x][3] ^ s[x][4] for x in range(5)]
            for x in range(5):
                d = c[x - 1] ^ rol(c[(x + 1) % 5], 1)
                for y in range(5): s[x][y] ^= d
            x, y, cur = 1, 0, s[1][0]
            for t in range(24):
                x, y = y, (2 * x + 3 * y) % 5
                cur, s[x][y] = s[x][y], rol(cur, (t + 1) * (t + 2) // 2 % 64)
            for y in range(5):
                row = [s[x][y] for x in range(5)]
                for x in range(5): s[x][y] = row[x] ^ (~row[(x + 1) % 5] & M & row[(x + 2) % 5])
            for j in range(7):
                r = ((r << 1) ^ ((r >> 7) * 0x71)) % 256
                if r & 2: s[0][0] ^= 1 << ((1 << j) - 1)
    return b''.join(s[i][0].to_bytes(8, 'little') for i in range(4))


def decode(a):
    out = b''
    for i in range(0, len(a), 11):
        n = 0
        for c in a[i:i + 11]: n = n * 58 + A.index(c)
        out += n.to_bytes(SIZES.index(len(a[i:i + 11])), 'big')
    return out


def address(body):
    b, out = body + keccak(body)[:4], ''
    for i in range(0, len(b), 8):
        n, t = int.from_bytes(b[i:i + 8], 'big'), ''
        for _ in range(SIZES[len(b[i:i + 8])]): n, d = divmod(n, 58); t = A[d] + t
        out += t
    return out


def post(url, d, *auth):
    o = subprocess.run(['curl', '-s', '-m', '30', *auth, url, '-d', json.dumps(dict(d, jsonrpc='2.0', id=0))], capture_output=True).stdout
    return json.loads(o)


class Conn:
    def __init__(self): self.s = socket.create_connection(('127.0.0.1', PP), 10); self.s.settimeout(10); self.f = self.s.makefile('r'); self.job = None

    def call(self, m, **p):
        """The answer, or None if the pool closed the connection."""
        try:
            self.s.sendall((json.dumps({'id': 7, 'jsonrpc': '2.0', 'method': m, 'params': p}) + '\n').encode())
            while True:
                l = self.f.readline()
                if not l: return None
                d = json.loads(l)
                if d.get('method') == 'job': self.job = d['params']; d = {'result': 'job'} if m == 'getjob' else None
                elif isinstance(d.get('result'), dict) and d['result'].get('job'): self.job = d['result']['job']
                if d: return d
        except OSError: return None

    def login(self, a): return self.call('login', login=a, **{'pass': 'x d=20'}, agent='test')
    def close(self): self.f.close(); self.s.close(); time.sleep(.3)


def share(job, want):
    blob = bytearray(bytes.fromhex(job['blob']))
    for n in range(1, 4000):
        blob[39:43] = n.to_bytes(4, 'little')
        h = post('http://127.0.0.1:%d/json_rpc' % DP, {'method': 'calc_pow', 'params': {
            'major_version': blob[0], 'height': job['height'], 'block_blob': bytes(blob).hex(), 'seed_hash': job['seed_hash']}})['result']
        d = (2**256 - 1) // max(1, int.from_bytes(bytes.fromhex(h), 'little'))
        if want <= d < 1000000: return {'id': 'x', 'job_id': job['job_id'], 'nonce': n.to_bytes(4, 'little').hex(), 'result': h}


def alive():
    time.sleep(.5)
    try: return json.load(urllib.request.urlopen('http://127.0.0.1:%d/stats' % UI, timeout=5))
    except OSError: return None


def good(d): return bool(d) and not d.get('error')
def why(d): return 'the connection died' if d is None else 'accepted' if good(d) else 'refused: ' + str(d['error'].get('message'))


fails = 0
def check(ok, text):
    global fails; fails += not ok; print(('PASS: ' if ok else 'FAIL: ') + text, flush=True)
    if not alive(): print('FAIL: THE POOL PROGRAM HAS CRASHED'); sys.exit(1)


raw = decode(MINER); assert address(raw[:-4]) == MINER, 'base58/keccak self-check'
longer = address(raw[:-4] + b'\0'); bad_key = address(raw[:-68] + b'\x02' + b'\0' * 31 + raw[-36:-4])
w = post('http://127.0.0.1:%d/json_rpc' % WP, {'method': 'transfer_split', 'params': {'destinations': [
    {'address': MINER, 'amount': 1}, {'address': longer, 'amount': 1}]}}, '--digest', '-u', open(LOGIN).read().strip())
check(w.get('error', {}).get('code') == -2, 'the wallet refuses a whole payment for one bad address (%s)' % w.get('error', {}).get('message'))

for name, a in (('too long', longer), ('with an impossible key', bad_key)):
    c = Conn(); r = c.login(a); check(r is not None and not good(r), 'login with an address %s: %s' % (name, why(r))); c.close()

c = Conn(); r = c.login(MINER); check(good(r), 'an honest miner logs in (%s)' % why(r))
r = c.call('submit', **share(c.job, 20)); check(good(r), 'and its share counts (%s)' % why(r))
r = c.call('getjob'); check(good(r), 'and it gets another job (%s)' % why(r))
r = c.login(MINER); check(r is not None and not good(r), 'a second login on the same connection: %s' % why(r))
r = c.call('getjob'); check(good(r), 'which does not disturb the first (%s)' % why(r)); c.close()
n = alive()['connected_miners']; check(n == 0, 'after it leaves, connected miners: %s' % n)

c = Conn(); r = c.call('submit', id='x', job_id='0' * 32, nonce='00000000', result='0' * 64)
check(r is not None and not good(r), 'a submit before login: %s' % why(r))
r = c.call('getjob'); got = c.job is not None; s = share(c.job, 1) if got else None
if s: r = c.call('submit', **s)
check(not got, 'a job before login: %s' % why(r)); c.close()
c = Conn(); r = c.login(MINER); check(good(r), 'the pool still takes miners (%s)' % why(r)); c.close()
print('ALL PASS' if not fails else '%d FAILED' % fails); sys.exit(1 if fails else 0)
