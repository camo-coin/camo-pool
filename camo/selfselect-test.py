#!/usr/bin/env python3
"""Self-select mode on a PRIVATE regtest chain: an honest miner must be accepted, a share must count only once.
  python3 selfselect-test.py <pool port> <camod rpc port> <miner address> <pool address> <webui port>
Prints one line per check. Talks to 127.0.0.1 only."""
import json, socket, sys, time, urllib.request
PP, DP, MINER, POOL, UI = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5])


def rpc(m, p):
    r = urllib.request.Request('http://127.0.0.1:%d/json_rpc' % DP, json.dumps({'jsonrpc': '2.0', 'id': 0, 'method': m, 'params': p}).encode())
    d = json.load(urllib.request.urlopen(r, timeout=60))
    if 'error' in d: raise RuntimeError(d['error'])
    return d['result']


class Miner:
    def __init__(self, diff):
        self.s = socket.create_connection(('127.0.0.1', PP), 10); self.s.settimeout(20); self.buf = b''; self.n = 0
        self.job = self.call('login', {'login': MINER, 'pass': 'x d=%d' % diff, 'agent': 'test', 'mode': 'self-select'})['result']['job']

    def line(self):
        while b'\n' not in self.buf:
            d = self.s.recv(65536)
            if not d: raise EOFError('pool closed the connection')
            self.buf += d
        l, self.buf = self.buf.split(b'\n', 1); return json.loads(l)

    def call(self, m, p):
        self.n += 1; self.s.sendall((json.dumps({'id': self.n, 'jsonrpc': '2.0', 'method': m, 'params': p}) + '\n').encode())
        while True:
            d = self.line()
            if d.get('method') == 'job': self.job = d['params']; continue
            if d.get('id') == self.n: return d

    def getjob(self):
        old = self.job['job_id']; self.n += 1
        self.s.sendall((json.dumps({'id': self.n, 'jsonrpc': '2.0', 'method': 'getjob', 'params': {}}) + '\n').encode())
        while self.job['job_id'] == old:
            d = self.line()
            if d.get('method') == 'job': self.job = d['params']

    def template(self, t, **over):
        p = {'id': 'x', 'job_id': self.job['job_id'], 'blob': t['blocktemplate_blob'], 'difficulty': t['difficulty'], 'height': t['height'],
             'prev_hash': t['prev_hash'], 'seed_hash': t['seed_hash'], 'next_seed_hash': t.get('next_seed_hash') or '0' * 64}
        p.update(over); return self.call('block_template', p)

    def submit(self, share):
        return self.call('submit', {'id': 'x', 'job_id': self.job['job_id'], 'nonce': share[0], 'result': share[1]})


def ok(d): return not d.get('error')
def why(d): return 'accepted' if ok(d) else 'refused: ' + str(d['error'].get('message'))


def template(job): return rpc('get_block_template', {'wallet_address': POOL, 'extra_nonce': job['extra_nonce']})


def work(t, target_diff):
    """A nonce good enough for a share, not for a block (so the chain doesn't move). The hash is computed by camod."""
    blob = bytearray(bytes.fromhex(t['blockhashing_blob']))      # the nonce is at the same place as in the full block
    for n in range(1, 4000):
        blob[39:43] = n.to_bytes(4, 'little')
        h = rpc('calc_pow', {'major_version': blob[0], 'height': t['height'], 'block_blob': bytes(blob).hex(), 'seed_hash': t['seed_hash']})
        h = h if isinstance(h, str) else h.get('result', h)
        d = (2**256 - 1) // max(1, int.from_bytes(bytes.fromhex(h), 'little'))
        if target_diff <= d < t['difficulty']: return n.to_bytes(4, 'little').hex(), h
    raise RuntimeError('no share found')


def hashes(): return json.load(urllib.request.urlopen('http://127.0.0.1:%d/stats' % UI, timeout=10))['round_hashes']


fails = 0
def check(good, text):
    global fails; fails += not good; print(('PASS: ' if good else 'FAIL: ') + text, flush=True)


D = 20
m = Miner(D); t = template(m.job); start = hashes()
r = m.template(t); check(ok(r), 'an honest self-select template is accepted (%s)' % why(r))
s = work(t, D); r = m.submit(s); check(ok(r), 'its share is accepted (%s)' % why(r)); one = hashes() - start
r = m.submit(s); check(not ok(r), 'the same share again in the same job is refused (%s)' % why(r))
got = 0
for i in range(10):
    m.getjob(); a = m.template(t)
    if ok(a): got += ok(m.submit(s))
check(got == 0, 'the same share in 10 new jobs is never paid again (paid %d more times)' % got)
total = hashes() - start
check(total == one, 'credited work: %d for one real share worth %d' % (total, one))
m.getjob(); t2 = template(m.job); r = m.template(t2, height=t2['height'] + 4)      # within the pool's tolerance of 5, so only the template itself can tell
check(not ok(r), 'a template that claims another height is refused (%s)' % why(r))
m.getjob(); t2 = template(m.job); r = m.template(t2, prev_hash='11' * 32); check(not ok(r), 'a template that claims another previous block is refused (%s)' % why(r))
def tag_at(b):
    i = 0
    def skip():
        nonlocal i
        while b[i] & 128: i += 1
        i += 1
    for _ in range(3): skip()                            # version, vote, time
    i += 36
    for _ in range(2): skip()                            # transaction version, unlock time
    i += 2; skip(); i += 1; skip()                       # one input (its height), one output (its amount)
    assert b[i] == 3; return i + 33
m.getjob(); t2 = template(m.job); b = bytearray.fromhex(t2['blocktemplate_blob']); b[tag_at(b)] ^= 1
r = m.template(dict(t2, blocktemplate_blob=b.hex())); check(not ok(r), "a wrong view tag, which would hide the reward from the pool's wallet, is refused (%s)" % why(r))
slow = time.time(); bad = 0
for i in range(8):
    m.getjob(); t2 = template(m.job); r = m.template(dict(t2, seed_hash='%064x' % (i + 1)))
    if not ok(r): continue
    bad += 1
    try: m.submit(('01000000', 'ab' * 32))
    except EOFError: m = Miner(D)                      # cut off after a few bad shares: just connect again
check(not bad, "a RandomX key of the miner's own is refused (accepted %d of 8, which kept the pool busy for %.1f s)" % (bad, time.time() - slow))
m.getjob(); t2 = template(m.job); b = t2['blocktemplate_blob']; assert b.endswith('00')
r = m.template(dict(t2, blocktemplate_blob=b[:-2] + 'ac02' + 'ab' * 32 * 300)); check(ok(r), 'a template with 300 transactions is accepted (%s)' % why(r))
m.getjob(); t2 = template(m.job)      # an old kind of output: once this ended the pool program (boost::bad_get)
def vint(n): return bytes([n & 127 | 128]) + vint(n >> 7) if n > 127 else bytes([n])
key = bytes.fromhex(t2['blocktemplate_blob'])[:0] or bytes.fromhex('58' + '66' * 31)     # a valid public key
crafted = lambda out: (b'\x10\x10' + vint(1798660000) + bytes.fromhex(t2['prev_hash']) + bytes(4) + b'\x02' + vint(t2['height'] + 60) + b'\x01\xff' + vint(t2['height'])
                       + b'\x01' + vint(10**12) + out + vint(43) + b'\x01' + key + b'\x02\x08' + bytes.fromhex(m.job['extra_nonce'])[:8] + b'\x00' + b'\x00').hex()
for name, out in (('an output without view tag', b'\x02' + key), ('an output with view tag for somebody else', b'\x03' + key + b'\x00')):
    try: r = m.template(dict(t2, blocktemplate_blob=crafted(out))); check(not ok(r), name + ' is refused (%s)' % why(r))
    except EOFError: check(False, name + ': THE POOL PROGRAM HAS CRASHED')
m.getjob(); t2 = template(m.job); r = m.template(t2); s2 = work(t2, D) if ok(r) else None
r = m.submit(s2) if s2 else r; check(ok(r), 'a second honest job still works (%s)' % why(r))
print('ALL PASS' if not fails else '%d FAILED' % fails); sys.exit(1 if fails else 0)
