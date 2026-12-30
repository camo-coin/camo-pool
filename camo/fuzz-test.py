#!/usr/bin/env python3
"""Broken and hostile messages for the stratum port on a PRIVATE regtest chain: the pool program must survive them all.
Started by selfselect-test.sh with ONLY=fuzz.   python3 fuzz-test.py <pool port> <camod rpc port> <miner> <pool address> <webui port> [seconds]"""
import copy, json, random, socket, sys, time, urllib.request
PP, DP, MINER, POOL, UI = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5])
END = time.time() + float(sys.argv[6] if len(sys.argv) > 6 else 40)
seed = random.randrange(10**9); R = random.Random(seed); print('seed', seed)


def rpc(m, p):
    r = urllib.request.Request('http://127.0.0.1:%d/json_rpc' % DP, json.dumps({'jsonrpc': '2.0', 'id': 0, 'method': m, 'params': p}).encode())
    return json.load(urllib.request.urlopen(r, timeout=30))['result']


def odd():
    return R.choice([None, True, 0, -1, 2**31, 2**63, 2**70, 1.5, '', 'x', '0' * 31, '0' * 32, '0' * 64, 'zz' * 32, 'A' * 5000, '%s%n', '\u0000', [], {}, [[]], {'a': 1}, MINER, 'ff' * 700, '-1', '00' * 40])


def bend(o):
    """One random change somewhere in the message."""
    o = copy.deepcopy(o); at = o
    while True:
        k = R.choice(list(at))
        if isinstance(at[k], dict) and at[k] and R.random() < .8: at = at[k]; continue
        v, how = at[k], R.random()
        if how < .2: del at[k]
        elif how < .6 or not isinstance(v, str) or len(v) < 4: at[k] = odd()
        else:
            i = R.randrange(len(v)); at[k] = R.choice([v[:i], v + v[:i], v[:i] + R.choice('0123456789abcdefgz') + v[i + 1:], v[:i] + v[i + 2:], v[:i] + R.choice(['00', 'ff', '80', '01']) + v[i + 2:]])
        return o


def up():
    try: urllib.request.urlopen('http://127.0.0.1:%d/stats' % UI, timeout=5).read(); return True
    except OSError: return False


def web():
    """Broken requests for the web page, with cookies of every length."""
    s = socket.create_connection(('127.0.0.1', UI), 5); s.settimeout(.3)
    ck = R.choice(['wa=' + MINER[:R.randrange(0, 96)], 'wa=' + MINER, 'wa=' + 'C' * R.randrange(0, 400), 'wa=' + MINER + ';x=1', 'x=wa=;wa', 'wa=%s%n', ';', 'wa=;'])
    q = '%s %s HTTP/1.1\r\nHost: x\r\nCookie: %s\r\nConnection: close\r\n\r\n' % (R.choice(['GET', 'GET', 'POST', 'HEAD', 'X']), R.choice(['/', '/stats', '/workers', '/x?' + 'a' * 900, '%00']), ck)
    s.sendall(q.encode() if R.random() < .9 else bytes(R.randrange(256) for _ in range(200))); s.recv(99999); s.close()


sent, last = 0, []
while time.time() < END:
    try:
        s = socket.create_connection(('127.0.0.1', PP), 5); s.settimeout(1); f = s.makefile('r')
        login = {'id': 1, 'method': 'login', 'params': {'login': MINER, 'pass': 'x d=20', 'agent': R.choice(['t', 'NiceHash', 'xmr-node-proxy']), 'rigid': 'r', 'mode': R.choice(['self-select', 'normal'])}}
        if R.random() < .5: login = bend(login)
        job = {}
        msgs = [login]
        s.sendall((json.dumps(login) + '\n').encode()); last = [login]
        try: job = (json.loads(f.readline() or '{}').get('result') or {}).get('job') or {}
        except (OSError, ValueError, AttributeError): pass
        t = rpc('get_block_template', {'wallet_address': POOL, 'extra_nonce': (job.get('extra_nonce') or '00' * 8)})
        jid = job.get('job_id') or '0' * 32
        for _ in range(R.randrange(1, 25)):
            m = R.choice([{'id': 2, 'method': 'submit', 'params': {'id': 'x', 'job_id': jid, 'nonce': '01000000', 'result': 'ab' * 32, 'poolNonce': 1, 'workerNonce': 2}},
                          {'id': 2, 'method': 'block_template', 'params': {'id': 'x', 'job_id': jid, 'blob': t['blocktemplate_blob'], 'difficulty': t['difficulty'], 'height': t['height'],
                                                                             'prev_hash': t['prev_hash'], 'seed_hash': t['seed_hash'], 'next_seed_hash': '0' * 64}},
                          {'id': 2, 'method': 'getjob', 'params': {}}, {'id': 2, 'method': 'keepalived', 'params': {}}, login])
            for _ in range(R.randrange(0, 3)): m = bend(m)
            line = json.dumps(m).encode()
            if R.random() < .05: line = bytes(R.randrange(1, 256) for _ in range(R.randrange(1, 300)))
            if R.random() < .03: line = b'[]' if R.random() < .5 else b'5'
            last.append(line[:300]); s.sendall(line + b'\n'); sent += 1
        s.shutdown(socket.SHUT_WR); f.read(); s.close()
    except (OSError, ValueError): pass
    try:
        for _ in range(2): sent += 1; web()
    except OSError: pass
    if not up():
        print('FAIL: THE POOL PROGRAM HAS CRASHED after %d messages; the last ones:' % sent); print('\n'.join(map(str, last))); sys.exit(1)
print('PASS: the pool survived %d broken messages' % sent)
