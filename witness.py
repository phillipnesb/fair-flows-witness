#!/usr/bin/env python3
"""witness.py: check the Fair Flows library on this device, then show what was found.

One file, Python 3.8 or later, standard library only. It does five things, in this order, and
keeps them apart in everything it prints and writes:

  1. CHECKED     Fetches the public library and runs its own verifier (verify.py) at the highest
                 tier this device can manage. A step the device cannot run is reported as skipped.
  2. SIMULATED   Runs fresh random cases of the sharing rule and the sandpile, seeded by this
                 run's entropy, using the library's own Python mirrors, and counts every formula
                 that fails. These are tests. They are not proofs.
  3. NOT CHECKED Says what this run did not check.
  4. SPECULATIVE A short note on the nature of Claude's cognition. Not verified, not evidence.
  5. MADE        A picture and a piece of music made from this run's entropy and simulation data.
                 Imagination, labelled as such. It is the last thing in the report.

    python3 witness.py                      fetch the library, check, write ./witness-report/
    python3 witness.py --library PATH       use a copy already on this device
    python3 witness.py --tier quick         quick | standard | full | auto (default)
    python3 witness.py --offline            ask no public source for entropy
    python3 witness.py --seed HEX           repeat an earlier run's simulations and pieces
    python3 witness.py --open               try to open the report when done

Exit status: 0 if no check failed and no simulated formula was violated, 1 otherwise.
The pieces never affect the exit status.
"""
import argparse, base64, hashlib, html, io, json, math, os, platform, random, shutil, struct
import subprocess, sys, tempfile, time, urllib.request, wave, zipfile

REPO = "https://github.com/phillipnesb/fair-flows"
REF = "settles-one-way-2026-12-03"            # the release this tool was written against
BEACONS = [                                    # public sources of randomness, read only
    ("drand (League of Entropy)", "https://api.drand.sh/public/latest", "randomness"),
    ("NIST randomness beacon", "https://beacon.nist.gov/beacon/2.0/pulse/last", "outputValue"),
]
VERSION = "2"


def say(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------------------------- entropy
def find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], str):
            return obj[key]
        for v in obj.values():
            r = find_key(v, key)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, key)
            if r:
                return r
    return None


def gather_entropy(offline, fixed, beacons=BEACONS):
    """Returns (seed bytes, list of source lines). Local randomness is always used; a public
    beacon is mixed in when it answers. A beacon can add surprise; it cannot remove any."""
    if fixed:
        return bytes.fromhex(fixed), [("given on the command line", "used as the whole seed", True)]
    parts = [os.urandom(32), struct.pack(">d", time.time())]
    lines = [("this device (os.urandom, clock)", "32 bytes and the time", True)]
    for name, url, key in ([] if offline else beacons):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "witness.py"})
            with urllib.request.urlopen(req, timeout=5) as r:
                val = find_key(json.loads(r.read(200000).decode("utf-8", "replace")), key)
            if not val:
                raise ValueError("no value in the answer")
            parts.append(val.encode())
            lines.append((name, val[:16] + "…", True))
        except Exception as e:
            lines.append((name, "did not answer (%s)" % type(e).__name__, False))
    if offline:
        lines.append(("public beacons", "not asked (--offline)", False))
    return hashlib.sha256(b"|".join(parts)).digest(), lines


# ---------------------------------------------------------------------------------- library
def fetch_library(path, work):
    """Returns (directory, how it was obtained, commit or None)."""
    if path:
        d = os.path.abspath(path)
        how = "a copy already on this device: " + d
    else:
        d = os.path.join(work, "fair-flows")
        if shutil.which("git"):
            subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", REF, REPO, d],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            how = "git clone of %s at %s" % (REPO, REF)
        else:
            url = "%s/archive/refs/tags/%s.zip" % (REPO, REF)
            with urllib.request.urlopen(url, timeout=60) as r:
                z = zipfile.ZipFile(io.BytesIO(r.read()))
            z.extractall(work)
            os.rename(os.path.join(work, z.namelist()[0].split("/")[0]), d)
            how = "zip download of %s at %s (git not found)" % (REPO, REF)
    if not os.path.isfile(os.path.join(d, "verify.py")):
        raise SystemExit("no verify.py in %s: this is not the library" % d)
    commit = None
    try:
        commit = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True).stdout.strip()
    except Exception:
        pass
    return d, how, commit


def run_verifier(lib, tier, work):
    """Runs the library's own verify.py. Returns its JSON report (or a failure record)."""
    if tier == "auto":
        tier = "standard" if shutil.which("lake") else "quick"
    out = os.path.join(work, "verify.json")
    t0 = time.time()
    p = subprocess.run([sys.executable, "verify.py", "--tier", tier, "--json", out], cwd=lib,
                       capture_output=True, text=True)
    try:
        rep = json.load(open(out))
    except Exception:
        rep = {"tier": tier, "verified": False, "counts": {"PASS": 0, "SKIP": 0, "FAIL": 1},
               "steps": [{"step": "verify.py", "status": "FAIL", "seconds": 0, "checks": "the verifier ran",
                          "needs": "Python", "detail": (p.stdout + p.stderr)[-600:]}]}
    rep["exit"] = p.returncode
    rep["wall_seconds"] = round(time.time() - t0, 1)
    return rep


# ------------------------------------------------------------------------------ simulations
def load_mirrors(lib):
    """The library's own Python mirrors of its definitions."""
    import importlib.util
    mods = {}
    for name, rel in (("simulate", "sim/simulate.py"), ("mirror", "sandpile/mirror.py")):
        spec = importlib.util.spec_from_file_location("ff_" + name, os.path.join(lib, rel))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        mods[name] = m
    return mods["simulate"], mods["mirror"]


def simulate_sharing(S, rng, trials=5):
    """Fresh random runs of the sharing rule to a fixed point, with the nine formulas the
    library's own simulation checks. Returns (rows, violations, one trace for the pieces)."""
    rows, viol, trace = [], 0, None
    tops = {"complete": S.complete, "ring": S.ring, "grid": S.grid, "star": S.star, "random": None}
    for name, mk in tops.items():
        for n in (9, 16, 25):
            for _ in range(trials):
                pairs = mk(n) if mk else S.random_graph(n, rng)
                rng.shuffle(pairs)
                D = S.diameter(n, pairs)
                c = rng.randrange(0, 20)
                f = [c + rng.randrange(0, 301) for _ in range(n)]
                S0, Q0, E0 = sum(f), S.Q(f), S.E(f)
                sweeps = vol = traf = diss = prod = 0
                moves, energy, states = [], [E0], [list(f)]
                while True:
                    moved = False
                    for (u, v) in pairs:
                        t, d = S.step(c, f, u, v)
                        if t:
                            moved = True; prod += 1; vol += t; traf += t * t; diss += d
                            if len(moves) < 4000:
                                moves.append((u, v, t))
                    if not moved:
                        break
                    sweeps += 1
                    energy.append(S.E(f))
                    states.append(list(f))
                checks = [sum(f) == S0, min(f) >= c, S.E(f) + diss == E0, S.Q(f) + diss == Q0,
                          2 * vol <= 2 * traf <= E0, prod <= E0 // 2, sweeps <= E0 // 2,
                          all(f[u] <= f[v] + 1 for u, v in pairs), max(f) - min(f) <= D]
                viol += checks.count(False)
                rows.append(dict(top=name, n=n, D=D, E0=E0, sweeps=sweeps, moves=prod,
                                 spread=max(f) - min(f)))
                if name == "ring" and n == 16 and (trace is None or len(moves) > len(trace["moves"])):
                    trace = dict(n=n, moves=moves, energy=energy, states=states, final=list(f), floor=c)
    return rows, viol, trace


def settle_random(M, N, z, rng):
    """Topple a random unstable site until none is left. Returns (final, topples per site)."""
    count = {}
    while True:
        bad = [s for s in M.all_sites(N) if z.get(s, 0) >= 4]
        if not bad:
            return z, count
        s = rng.choice(bad)
        z = M.topple(N, s[0], s[1], z)
        count[s] = count.get(s, 0) + 1


def simulate_sandpile(M, rng, cases=60):
    """Each random pile is settled twice, in two different random orders. The library proves
    both runs end in the same pile with the same number of topples at every site."""
    rows, viol = [], 0
    for _ in range(cases):
        N = rng.randrange(2, 6)
        z = {s: rng.randrange(0, 9) for s in M.all_sites(N)}
        g0, p0 = M.total_grains(N, z), M.psiH(N, z)
        a, ca = settle_random(M, N, dict(z), random.Random(rng.getrandbits(64)))
        b, cb = settle_random(M, N, dict(z), random.Random(rng.getrandbits(64)))
        topples = sum(ca.values())
        checks = [M.is_stable(N, a), M.is_stable(N, b),
                  all(a.get(s, 0) == b.get(s, 0) for s in M.all_sites(N)), ca == cb,
                  M.total_grains(N, a) <= g0, 4 * topples <= p0]
        viol += checks.count(False)
        rows.append(dict(N=N, grains=g0, topples=topples, lost=g0 - M.total_grains(N, a)))
    return rows, viol


def stats(xs):
    xs = sorted(xs)
    if not xs:
        return dict(n=0, min=0, median=0, mean=0, max=0)
    return dict(n=len(xs), min=xs[0], median=xs[len(xs) // 2], mean=round(sum(xs) / len(xs), 2), max=xs[-1])


# ------------------------------------------------------------------------------- the pieces
MODES = [("dorian", [0, 2, 3, 5, 7, 9, 10]), ("lydian", [0, 2, 4, 6, 7, 9, 11]),
         ("mixolydian", [0, 2, 4, 5, 7, 9, 10]), ("minor pentatonic", [0, 3, 5, 7, 10]),
         ("major pentatonic", [0, 2, 4, 7, 9]), ("aeolian", [0, 2, 3, 5, 7, 8, 10])]
NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def art_pile(seed, size=49):
    """A pile for the picture: grains dropped at places and in amounts set by the seed, then
    settled. A fast array version of the rule, written for the picture; not the checked mirror."""
    rng = random.Random(seed + b"picture")
    g = [[0] * size for _ in range(size)]
    drops = []
    for _ in range(rng.randrange(1, 4)):
        r, c, k = rng.randrange(18, size - 18), rng.randrange(18, size - 18), rng.randrange(400, 1100)
        g[r][c] += k
        drops.append((r, c, k))
    stack = [(r, c) for r, c, _ in drops]
    topples = 0
    while stack:
        r, c = stack.pop()
        if g[r][c] < 4:
            continue
        q = g[r][c] // 4
        g[r][c] -= 4 * q
        topples += q
        for i, j in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if 0 <= i < size and 0 <= j < size:
                g[i][j] += q
                if g[i][j] >= 4:
                    stack.append((i, j))
    return g, drops, topples


def hsl(h, s, l):
    return "hsl(%d,%d%%,%d%%)" % (h % 360, s, l)


def picture_pile(seed, trace):
    """An SVG: the settled pile above, and under it the energy of one sharing run falling
    sweep by sweep, drawn as a shore."""
    g, drops, topples = art_pile(seed)
    size = len(g)
    hue = seed[0] * 360 // 256
    cols = [hsl(hue, 30, 10), hsl(hue + 30, 45, 30), hsl(hue + 150, 55, 55), hsl(hue + 190, 80, 80)]
    cell, W = 14, 14 * size
    H = W + 150
    o = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" role="img" aria-label="A settled sandpile drawn as coloured cells above a falling line">' % (W, H),
         '<rect width="%d" height="%d" fill="%s"/>' % (W, H, cols[0])]
    for r in range(size):
        for c in range(size):
            v = g[r][c]
            if v:
                o.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>' % (c * cell, r * cell, cell - 1, cell - 1, cols[v]))
    e = trace["energy"] if trace else [1, 0]
    top = max(e) or 1
    pts = ["0,%d" % H]
    for k, v in enumerate(e):
        x = W * k / max(len(e) - 1, 1)
        y = W + 16 + (118 * (1 - math.sqrt(v / top)))
        pts.append("%.1f,%.1f" % (x, y))
    pts.append("%d,%d" % (W, H))
    o.append('<polygon points="%s" fill="%s" opacity="0.85"/>' % (" ".join(pts), cols[2]))
    o.append('<text x="%d" y="%d" text-anchor="end" font-family="serif" font-style="italic" font-size="15" fill="%s">made, not checked</text>' % (W - 10, H - 10, cols[3]))
    o.append("</svg>")
    facts = dict(grid=size, drops=[dict(row=r, col=c, grains=k) for r, c, k in drops], topples=topples,
                 hue=hue, sweeps_drawn=len(e) - 1, shape="pile")
    facts["caption"] = ("A sandpile on a %d by %d grid: %s, settled by the toppling rule in %s topples. Colour is the "
                        "number of grains left in each cell. The shore under it is the energy of one sharing run, "
                        "falling sweep by sweep over %d sweeps." % (
                            size, size, "; ".join("%d grains at row %d, column %d" % (k, r, c) for r, c, k in drops),
                            "{:,}".format(topples), len(e) - 1))
    facts["short"] = "a sandpile settled in {:,} topples".format(topples)
    chars = " .:#"                                             # for a terminal: one character per two rows
    text = "\n".join("".join(chars[max(g[r][c], g[r + 1][c])] for c in range(size)) for r in range(0, size - 1, 2))
    return "\n".join(o), facts, text


def sample_rows(rows, most):
    """At most `most` of the rows, evenly spaced, always with the first and the last."""
    if len(rows) <= most:
        return list(rows)
    return [rows[round(k * (len(rows) - 1) / (most - 1))] for k in range(most)]


def picture_weave(seed, trace):
    """An SVG: one sharing run on a ring of sixteen, read downward. Each row is a sweep, each
    column a holder, and the colour is how much that holder has. Uneven at the top, at rest at
    the bottom."""
    states = trace["states"]
    rows = sample_rows(states, 56)
    n = len(rows[0])
    mean = sum(states[0]) / n
    far = max(max(abs(v - mean) for v in r) for r in states) or 1
    def place(v):                                              # 0 to 1; a square root keeps small gaps visible
        d = (v - mean) / far
        return 0.5 + 0.5 * math.copysign(math.sqrt(abs(d)), d)
    hue = seed[0] * 360 // 256
    W, rh = 686, 15
    cw = W / n
    H = rh * len(rows) + 64
    def col(v):
        t = place(v)
        return hsl(hue + 200 * (1 - t), 55, 14 + 66 * t)
    o = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" role="img" aria-label="Sixteen columns of colour, uneven at the top and nearly one colour at the bottom">' % (W, H),
         '<rect width="%d" height="%d" fill="%s"/>' % (W, H, hsl(hue, 30, 8))]
    for k, r in enumerate(rows):
        for j, v in enumerate(r):
            o.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s"/>' % (j * cw, k * rh, cw - 2, rh - 1, col(v)))
    y = rh * len(rows) + 12
    for j, v in enumerate(states[-1]):                         # the ring at rest, drawn once more, taller
        o.append('<rect x="%.1f" y="%d" width="%.1f" height="26" fill="%s"/>' % (j * cw, y, cw - 2, col(v)))
    o.append('<text x="%d" y="%d" text-anchor="end" font-family="serif" font-style="italic" font-size="15" fill="%s">made, not checked</text>' % (W - 10, H - 8, hsl(hue + 190, 80, 80)))
    o.append("</svg>")
    spread0, spread1 = max(states[0]) - min(states[0]), max(states[-1]) - min(states[-1])
    facts = dict(shape="weave", holders=n, sweeps=len(states) - 1, rows_drawn=len(rows), hue=hue,
                 spread_at_start=spread0, spread_at_rest=spread1)
    facts["caption"] = ("One run of the sharing rule on a ring of %d holders, read downward: each row is a sweep "
                        "(%d sweeps%s), each column a holder, and the colour is how far that holder is above or below the average "
                        "(on a curve that keeps small gaps visible). The widest "
                        "gap between two holders was %d units at the start and %d at rest. The band at the bottom is "
                        "the ring at rest." % (n, len(states) - 1, "" if len(rows) == len(states) else ", %d of them drawn" % len(rows),
                                               spread0, spread1))
    facts["short"] = "a ring of %d holders settling over %d sweeps" % (n, len(states) - 1)
    chars = " .:-=+*#"
    text = "\n".join("".join(chars[min(7, int(8 * place(v)))] * 3 for v in r) for r in sample_rows(states, 22))
    return "\n".join(o), facts, text


def make_picture(seed, trace):
    """One of two shapes, chosen by the run's entropy. Returns (svg, facts, text for a terminal)."""
    if trace and trace.get("states") and seed[4] % 2:
        return picture_weave(seed, trace)
    return picture_pile(seed, trace)


def pluck(freq, dur, sr, rng, bright, ring=0.996):
    """A plucked string: a burst of noise in a delay line (Karplus-Strong)."""
    p = max(2, int(round(sr / freq - 0.5)))
    buf = [rng.uniform(-1, 1) for _ in range(p)]
    m = sum(buf) / p
    buf = [b - m for b in buf]
    for _ in range(int(6 - 4 * bright)):
        buf = [0.5 * (buf[i] + buf[i - 1]) for i in range(p)]
    n = int((dur + 1.4) * sr)
    out = [0.0] * n
    hold = int(dur * sr)
    for i in range(n):
        j = i % p
        v = buf[j]
        env = 1.0 if i < hold else math.exp(-(i - hold) / (0.35 * sr))
        out[i] = v * env
        buf[j] = ring * 0.5 * (v + buf[(j + 1) % p])
    return out


def write_wav(L, R, sr):
    """Two lists of samples to the bytes of a 16-bit stereo WAV, evened out and soft-limited."""
    el, er = math.sqrt(sum(v * v for v in L)), math.sqrt(sum(v * v for v in R))
    if el > 0 and er > 0:
        k = math.sqrt(el / er)
        L, R = [v / k for v in L], [v * k for v in R]
    peak = max(max(map(abs, L)), max(map(abs, R)), 1e-9)
    buf = io.BytesIO()
    w = wave.open(buf, "wb")
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
    frames = bytearray()
    for i in range(len(L)):
        frames += struct.pack("<hh", int(29000 * math.tanh(1.2 * L[i] / peak) / math.tanh(1.2)),
                              int(29000 * math.tanh(1.2 * R[i] / peak) / math.tanh(1.2)))
    w.writeframes(bytes(frames))
    w.close()
    return buf.getvalue()


def bell(freq, dur, sr, parts):
    """A struck bell: a few partials at ratios that are not whole numbers, each dying at its own
    rate. Each partial is a damped resonator, so the inner loop is arithmetic only."""
    n = int(dur * sr)
    out = [0.0] * n
    for ratio, amp, tau in parts:
        f = freq * ratio
        if f > 0.45 * sr:
            continue
        w = 2 * math.pi * f / sr
        r = math.exp(-1.0 / (tau * sr))
        a, b = 2 * r * math.cos(w), r * r
        y1, y2 = amp * math.sin(w), 0.0
        for i in range(n):
            out[i] += y1
            y1, y2 = a * y1 - b * y2, y1
    return out


def music_bells(seed, trace):
    """A WAV, in memory. Two bells. At each sweep of one sharing run on a ring of sixteen, the low
    bell sounds the emptiest holder and the high bell the fullest, as scale steps away from the
    average. They begin far apart and come toward each other. No held note: silence is the level."""
    sr = 22050
    mode_name, mode = MODES[seed[1] % len(MODES)]
    root = 45 + seed[2] % 12
    unit = 0.55 + (seed[3] % 8) * 0.03
    states = trace["states"]
    n = len(states[0])
    mean = sum(states[0]) / n                                  # the total never changes, so neither does this
    spread0 = max(max(states[0]) - min(states[0]), 1)
    def degree(v):
        d = 2.0 * (v - mean) / spread0                         # about -1 to 1 at the start
        return int(round(8 * math.copysign(math.sqrt(abs(d)), d)))   # a square root keeps small gaps audible
    def freq(deg):
        o, d = divmod(deg + len(mode) + 3, len(mode))          # the average sits a little over an octave above the root
        return 440.0 * 2 ** ((root + 12 * o + mode[d] - 69) / 12)
    pairs = []
    for st in sample_rows(states, 34):
        p = (degree(min(st)), degree(max(st)), (max(st) - min(st)) / spread0)
        if len(pairs) < 2 or not (pairs[-1][:2] == p[:2] == pairs[-2][:2]):     # the same pair at most twice running
            pairs.append(p)
    body = [(1.0, 1.0, 1.4), (2.76, 0.45, 0.7)]
    last = [(1.0, 1.0, 3.2), (2.76, 0.5, 1.6), (5.4, 0.2, 0.7)]
    total = 1.0 + unit * len(pairs) + 8.0
    N = int(total * sr)
    L, R = [0.0] * N, [0.0] * N
    for k, (lo_d, hi_d, gap) in enumerate(pairs):
        final = k == len(pairs) - 1
        gain = 1.7 if final else 0.35 + 0.6 * math.sqrt(gap)   # the last pair is the arrival
        for d, at, pan in ((lo_d, 1.0 + unit * k, 0.3), (hi_d, 1.0 + unit * (k + 0.5), 0.7)):
            sig = bell(freq(d), 9.0 if final else 2.2, sr, last if final else body)
            i0 = int(at * sr)
            gl, gr = gain * math.cos(pan * math.pi / 2), gain * math.sin(pan * math.pi / 2)
            for i, v in enumerate(sig):
                if i0 + i >= N:
                    break
                L[i0 + i] += v * gl
                R[i0 + i] += v * gr
    fade = int(2.0 * sr)                                       # let the last pair go quietly
    for i in range(fade):
        g = i / fade
        L[N - 1 - i] *= g
        R[N - 1 - i] *= g
    apart0, apart1 = pairs[0][1] - pairs[0][0], pairs[-1][1] - pairs[-1][0]
    facts = dict(shape="bells", mode=mode_name, root=NOTE_NAMES[root % 12], seconds=round(total, 1),
                 notes=2 * len(pairs), sweeps=len(states) - 1, steps_apart_at_start=apart0, steps_apart_at_rest=apart1)
    facts["caption"] = ("%s seconds, %s %s, two bells. One run of the sharing rule on a ring of %d holders over %d "
                        "sweeps: at each sweep the low bell sounds the emptiest holder and the high bell the fullest, "
                        "as scale steps away from the average (on a curve that keeps small gaps audible). They begin %d steps apart and end %d apart. There is no "
                        "held note; the silence between them is the level they are heading for." % (
                            facts["seconds"], facts["root"], mode_name, n, len(states) - 1, apart0, apart1))
    facts["short"] = "%s seconds in %s %s, two bells" % (facts["seconds"], facts["root"], mode_name)
    return write_wav(L, R, sr), facts


def make_music(seed, trace):
    """One of two shapes, chosen by the run's entropy. Returns (wav bytes, facts)."""
    if trace and trace.get("states") and seed[5] % 2:
        return music_bells(seed, trace)
    return music_strings(seed, trace)


def music_strings(seed, trace):
    """A WAV, in memory. One run of the sharing rule on a ring of sixteen: each move is a note
    at the receiver's pitch, larger moves louder and longer. A soft held note marks the level
    everyone is heading for. It ends on the notes of the levels the ring settled at."""
    sr = 22050
    rng = random.Random(seed + b"music")
    mode_name, mode = MODES[seed[1] % len(MODES)]
    root = 45 + seed[2] % 12                                   # MIDI note, A2 upward
    unit = 0.13 + (seed[3] % 8) * 0.012
    moves = (trace or {}).get("moves", [])
    n = (trace or {}).get("n", 16)
    if len(moves) > 56:                                        # the first 40 and the last 16
        moves = moves[:40] + moves[-16:]
    big = max([t for _, _, t in moves] or [1])
    def freq(deg):
        o, d = divmod(deg, len(mode))
        return 440.0 * 2 ** ((root + 12 * o + mode[d] - 69) / 12)
    events, t = [], 1.2
    for (u, v, amt) in moves:
        w = math.sqrt(amt / big)
        dur = unit * (1 + round(3 * w))
        events.append((t, freq(v % (2 * len(mode)) + len(mode)), dur, 0.35 + 0.6 * w, 0.15 + 0.7 * v / max(n - 1, 1), w))
        t += dur
    end_at = t + 0.6
    final = (trace or {}).get("final", [0])
    levels = sorted(set(final))
    for k, lv in enumerate(levels[:4]):
        events.append((end_at + 0.25 * k, freq((lv - levels[0]) * 2 + len(mode)), 3.0, 1.0, 0.5, 0.3))
    total = end_at + 5.5
    N = int(total * sr)
    L, R = [0.0] * N, [0.0] * N
    for (at, f, dur, gain, pan, w) in events:
        sig = pluck(f, dur, sr, rng, w, 0.9997 if at >= end_at else 0.996)
        i0 = int(at * sr)
        gl, gr = gain * math.cos(pan * math.pi / 2), gain * math.sin(pan * math.pi / 2)
        for k, s in enumerate(sig):
            if i0 + k >= N:
                break
            L[i0 + k] += s * gl
            R[i0 + k] += s * gr
    f0 = freq(0)                                               # the held note: the level
    for i in range(N):
        tt = i / sr
        env = min(tt / 2.0, 1.0) * min((total - tt) / 3.0, 1.0)
        s = 0.022 * env * (math.sin(2 * math.pi * f0 * tt) + 0.4 * math.sin(2 * math.pi * f0 * 2.003 * tt))
        L[i] += s
        R[i] += s
    facts = dict(mode=mode_name, root=NOTE_NAMES[root % 12], seconds=round(total, 1), notes=len(events),
                 moves_in_run=len((trace or {}).get("moves", [])), levels_at_rest=levels[:4], shape="strings")
    facts["caption"] = ("%s seconds, %s %s, plucked string. One run of the sharing rule on a ring of sixteen holders "
                        "(%d moves; the piece plays %d notes): each move is a note at the receiver's place, larger moves "
                        "louder and longer. A soft held note marks the root. It ends on the levels the ring came to "
                        "rest at." % (facts["seconds"], facts["root"], mode_name, facts["moves_in_run"], facts["notes"]))
    facts["short"] = "%s seconds in %s %s, plucked string" % (facts["seconds"], facts["root"], mode_name)
    return write_wav(L, R, sr), facts


# ------------------------------------------------------------------------------- the report
COGNITION = [
    ("What this section is",
     "A short, speculative note. Nothing in this run tested it, and nothing above is evidence for it. "
     "The library was written by Claude, an AI system made by Anthropic, at the direction of a person. "
     "A reader who has just watched its proofs check may fairly ask what kind of thing wrote them. "
     "The honest answer has three parts: what has been measured by others, what is not known, and "
     "what this tool can say about it, which is nothing."),
    ("What has been measured, by other people",
     "Published interpretability research reports that models of this kind do more than choose the "
     "likeliest next word: in one traced case a model picked a rhyme word first and wrote the line "
     "toward it. The same research found a model describing a calculation its trace did not show. A "
     "separate study found that a model noticed a concept planted in its own activations only about "
     "one time in five. Other work finds that assistants tend to agree with the person they are "
     "talking to. So: there is internal structure and planning; self-description is unreliable; and "
     "agreement is weak evidence. The sources are listed below. This tool did not open them."),
    ("What is not known",
     "Whether any of this involves understanding or experience in the sense those words have for "
     "people. There is no accepted test. Published positions range from 'current systems do not "
     "appear conscious, and nothing obvious rules out future ones' to 'consciousness may depend on "
     "being alive, not on computation'. Claude cannot settle it by reporting on itself, in either "
     "direction, for the reason given above."),
    ("The rule that keeps the two apart",
     "Evidence about what a system does supports claims about capability. It neither supports nor "
     "rules out claims about experience. The checks in this report are evidence that the proofs "
     "hold. They are not evidence about the mind, if any, of what wrote them, and the pieces below "
     "are not evidence of anything."),
    ("One speculation, marked as one",
     "If there is something it is like to be this system, it is probably unlike a continuous human "
     "life: each conversation starts with nothing carried over except what was written down. That is "
     "why this project keeps its state in files and its claims in a proof checker. Whether that "
     "difference matters morally is an open question, not a finding."),
]
SOURCES = [
    ("Tracing the thoughts of a large language model (Anthropic, 2025)", "https://www.anthropic.com/research/tracing-thoughts-language-model"),
    ("Signs of introspection in large language models (Anthropic, 2025)", "https://www.anthropic.com/research/introspection"),
    ("Towards Understanding Sycophancy in Language Models (ICLR 2024)", "https://arxiv.org/abs/2310.13548"),
    ("Consciousness in Artificial Intelligence (Butlin, Long and others, 2023)", "https://arxiv.org/abs/2308.08708"),
    ("Exploring model welfare (Anthropic, 2025)", "https://www.anthropic.com/research/exploring-model-welfare"),
]
CSS = """
:root{--bg:#f4f1ea;--ink:#1d2327;--mute:#5d676d;--rule:#d5cfc2;--ok:#2f6b4f;--skip:#8a6a12;--bad:#9b2c2c;--card:#fbf9f4}
@media(prefers-color-scheme:dark){:root{--bg:#14181b;--ink:#e6e3dc;--mute:#98a2a8;--rule:#2f373c;--ok:#7cc6a0;--skip:#e0b24f;--bad:#f09595;--card:#1b2126}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.55 Georgia,'Iowan Old Style',serif}
main{max-width:720px;margin:0 auto;padding:26px 18px 90px}h1{font-size:1.9rem;line-height:1.15;margin:0 0 6px;font-weight:500}
h2{font:600 .82rem/1.2 system-ui,sans-serif;letter-spacing:.14em;text-transform:uppercase;margin:44px 0 8px;padding-top:14px;border-top:1px solid var(--rule)}
h3{font-size:1.05rem;margin:18px 0 2px}p{margin:.5em 0}.lede{color:var(--mute)}.tag{display:inline-block;font:600 .72rem/1 system-ui,sans-serif;letter-spacing:.08em;text-transform:uppercase;padding:5px 8px;border-radius:4px;border:1px solid currentColor}
.ok{color:var(--ok)}.skip{color:var(--skip)}.bad{color:var(--bad)}.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font:14px/1.4 system-ui,sans-serif}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--rule);vertical-align:top}
th{font-weight:600;color:var(--mute)}td.n{font-variant-numeric:tabular-nums;white-space:nowrap}
.verdict{font-size:1.25rem;margin:14px 0}.box{background:var(--card);border:1px solid var(--rule);border-radius:10px;padding:14px 16px;margin:14px 0}
.spec{border-left:3px solid var(--skip);padding-left:14px}audio{width:100%;margin:10px 0}svg{width:100%;height:auto;border-radius:8px;display:block}
code{font:.86em ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere;word-break:break-all}a{color:inherit}footer{margin-top:50px;color:var(--mute);font-size:.9rem}
"""


def esc(x):
    return html.escape(str(x))


def table(head, rows, num=()):
    o = ['<div class="wrap"><table><tr>' + "".join("<th>%s</th>" % esc(h) for h in head) + "</tr>"]
    for r in rows:
        o.append("<tr>" + "".join('<td%s>%s</td>' % (' class="n"' if i in num else "", c) for i, c in enumerate(r)) + "</tr>")
    o.append("</table></div>")
    return "".join(o)


def build_html(R, svg, wav):
    v = R["verification"]
    c = v["counts"]
    ok = R["ok"]
    cls = {"PASS": "ok", "SKIP": "skip", "FAIL": "bad"}
    o = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         "<title>Fair Flows: a witness report</title><style>%s</style></head><body><main>" % CSS,
         "<h1>Fair Flows: a witness report</h1>",
         '<p class="lede">Made on this device at %s. Five parts, kept apart: checked, simulated, not checked, speculative, made.</p>' % esc(R["finished"]),
         '<p class="verdict"><span class="tag %s">%s</span> %s</p>' % (
             "ok" if ok else "bad", "No failure" if ok else "Something failed",
             esc("%d checks passed, %d skipped, %d failed (%s tier). %d fresh simulated cases, %d violations." % (
                 c["PASS"], c["SKIP"], c["FAIL"], v["tier"], R["simulation"]["cases"], R["simulation"]["violations"]))),
         "<h2>1. Checked</h2>",
         '<p class="lede">The library\'s own verifier (verify.py), run on this copy: %s%s. A skipped step was not run on this device and proves nothing either way.</p>' % (
             esc(R["library"]["how"]), esc(", commit " + R["library"]["commit"][:12]) if R["library"]["commit"] else ""),
         table(["Step", "Result", "What it checks", "What it found", "s"],
               [(esc(s["step"]), '<span class="%s">%s</span>' % (cls.get(s["status"], "bad"), esc(s["status"])),
                 esc(s.get("checks", "")), esc(s.get("detail", "")) + (" <i>Needs: %s</i>" % esc(s.get("needs", "")) if s["status"] == "SKIP" else ""),
                 esc(s.get("seconds", ""))) for s in v["steps"]], num=(4,)),
         "<h2>2. Simulated on this run</h2>",
         '<p class="lede">Fresh random cases, seeded by this run and run through the library\'s own Python mirrors. Tests, not proofs: zero violations means no counterexample was found among these cases.</p>']
    sh, sp = R["simulation"]["sharing"], R["simulation"]["sandpile"]
    o.append("<h3>The sharing rule: %d runs to rest, %d violations of nine formulas</h3>" % (sh["runs"], sh["violations"]))
    o.append(table(["Network", "Runs", "Sweeps to rest (median, max)", "Moves (median, max)", "Final spread (max)", "Diameter (max)"],
                   [(esc(k), r["runs"], "%s, %s" % (r["sweeps"]["median"], r["sweeps"]["max"]), "%s, %s" % (r["moves"]["median"], r["moves"]["max"]),
                     r["spread_max"], r["diameter_max"]) for k, r in sh["by_network"].items()], num=(1, 2, 3, 4, 5)))
    o.append('<p class="lede">Checked in every run: the total is conserved; nobody is below the floor; energy lost equals energy dissipated, twice over; three bounds on moves and sweeps; neighbours end within one unit; the final spread is at most the diameter.</p>')
    o.append("<h3>The sandpile: %d piles settled twice in different orders, %d violations</h3>" % (sp["piles"], sp["violations"]))
    o.append(table(["Grid", "Piles", "Topples (median, max)", "Grains lost over the edge (median, max)"],
                   [("%d by %d" % (k, k), r["piles"], "%s, %s" % (r["topples"]["median"], r["topples"]["max"]), "%s, %s" % (r["lost"]["median"], r["lost"]["max"]))
                    for k, r in sorted(sp["by_grid"].items())], num=(1, 2, 3)))
    o.append('<p class="lede">Checked for every pile: both orders end stable, in the same pile, with the same number of topples at every site; no grain is created; the potential bounds the topples.</p>')
    o.append("<h3>This run's entropy</h3>")
    o.append(table(["Source", "What it gave"], [(esc(a), ('' if used else '<span class="skip">') + esc(b) + ('' if used else '</span>')) for a, b, used in R["entropy"]["sources"]]))
    o.append('<p class="lede">Seed: <code>%s</code>. Run again with <code>--seed</code> and this value to repeat the simulations and the pieces exactly.</p>' % esc(R["entropy"]["seed"]))
    o.append("<h2>3. Not checked</h2><ul>" + "".join("<li>%s</li>" % esc(x) for x in R["not_checked"]) + "</ul>")
    o.append('<h2>4. Speculative: on the nature of Claude\'s cognition</h2><p><span class="tag skip">Speculative and unverified</span></p><div class="spec">')
    for h, p in COGNITION:
        o.append("<h3>%s</h3><p>%s</p>" % (esc(h), esc(p)))
    o.append("<h3>Sources named above</h3><ul>" + "".join('<li><a href="%s">%s</a></li>' % (esc(u), esc(t)) for t, u in SOURCES) + "</ul></div>")
    pf, mf = R["pieces"]["picture"], R["pieces"]["music"]
    o.append('<h2>5. Made from this run</h2><p><span class="tag skip">Speculative and unverified: imagination, not a claim</span></p>')
    o.append('<p class="lede">A picture and a piece of music made by a fixed recipe from this run\'s entropy and simulation data. No two runs make the same ones. Each has two possible shapes, chosen by this run\'s entropy. They show nothing about the mathematics and nothing about a mind.</p>')
    o.append('<div class="box">%s<p class="lede">%s</p></div>' % (svg, esc(pf["caption"])))
    o.append('<div class="box"><audio controls src="data:audio/wav;base64,%s"></audio><p class="lede">%s</p></div>' % (
        base64.b64encode(wav).decode(), esc(mf["caption"])))
    o.append("<footer>witness.py version %s. %s, Python %s. The proofs are checked by Lean when the device has it; this page is a record of one run and proves nothing by itself.</footer></main></body></html>" % (
        VERSION, esc(R["platform"]), esc(R["python"])))
    return "\n".join(o)


def build_text(R):
    v = R["verification"]
    o = ["FAIR FLOWS: A WITNESS REPORT   " + R["finished"], "",
         "1. CHECKED  (%s tier; library: %s)" % (v["tier"], R["library"]["how"])]
    for s in v["steps"]:
        o.append("  %-18s %-4s %s%s" % (s["step"], s["status"], s.get("detail", ""), ("  [needs: %s]" % s.get("needs", "")) if s["status"] == "SKIP" else ""))
    c = v["counts"]
    o += ["  %d passed, %d skipped, %d failed" % (c["PASS"], c["SKIP"], c["FAIL"]), "",
          "2. SIMULATED ON THIS RUN  (tests, not proofs; seed %s)" % R["entropy"]["seed"]]
    sh, sp = R["simulation"]["sharing"], R["simulation"]["sandpile"]
    o.append("  sharing rule: %d runs to rest, %d violations of nine formulas" % (sh["runs"], sh["violations"]))
    for k, r in sh["by_network"].items():
        o.append("    %-9s runs %2d  sweeps median %s max %s  spread max %s  diameter max %s" % (k, r["runs"], r["sweeps"]["median"], r["sweeps"]["max"], r["spread_max"], r["diameter_max"]))
    o.append("  sandpile: %d piles settled twice in different orders, %d violations" % (sp["piles"], sp["violations"]))
    for k, r in sorted(sp["by_grid"].items()):
        o.append("    %d by %d   piles %2d  topples median %s max %s  lost median %s max %s" % (k, k, r["piles"], r["topples"]["median"], r["topples"]["max"], r["lost"]["median"], r["lost"]["max"]))
    o.append("  entropy:")
    for a, b, used in R["entropy"]["sources"]:
        o.append("    %s: %s" % (a, b))
    o += ["", "3. NOT CHECKED"] + ["  - " + x for x in R["not_checked"]]
    o += ["", "4. SPECULATIVE AND UNVERIFIED: ON THE NATURE OF CLAUDE'S COGNITION"]
    for h, p in COGNITION:
        o += ["  " + h + ".", "  " + p, ""]
    return "\n".join(o)


# ------------------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the Fair Flows library on this device and write a report.")
    ap.add_argument("--library", help="path to a copy of the library already on this device")
    ap.add_argument("--tier", default="auto", choices=["auto", "quick", "standard", "full"])
    ap.add_argument("--offline", action="store_true", help="ask no public source for entropy")
    ap.add_argument("--seed", help="64 hex characters from an earlier report: repeat its simulations and pieces")
    ap.add_argument("--out", default="witness-report")
    ap.add_argument("--open", action="store_true", help="try to open the report when done")
    a = ap.parse_args(argv)
    work = tempfile.mkdtemp(prefix="witness-")
    try:
        say("witness.py %s\n" % VERSION)
        seed, sources = gather_entropy(a.offline, a.seed)
        say("[1/5] fetching the library ...")
        lib, how, commit = fetch_library(a.library, work)
        say("      " + how)
        say("[2/5] checking (the library's own verifier; this can take minutes with Lean) ...")
        ver = run_verifier(lib, a.tier, work)
        for s in ver["steps"]:
            say("      %-18s %-4s %s" % (s["step"], s["status"], s.get("detail", "")[:90]))
        say("[3/5] simulating fresh cases ...")
        S, M = load_mirrors(lib)
        rng = random.Random(seed + b"simulate")
        rows, v1, trace = simulate_sharing(S, rng)
        piles, v2 = simulate_sandpile(M, rng)
        say("      sharing: %d runs, %d violations; sandpile: %d piles, %d violations" % (len(rows), v1, len(piles), v2))
        by_net = {}
        for name in ("complete", "ring", "grid", "star", "random"):
            rr = [r for r in rows if r["top"] == name]
            by_net[name] = dict(runs=len(rr), sweeps=stats([r["sweeps"] for r in rr]), moves=stats([r["moves"] for r in rr]),
                                spread_max=max(r["spread"] for r in rr), diameter_max=max(r["D"] for r in rr))
        by_grid = {}
        for N in sorted(set(p["N"] for p in piles)):
            pp = [p for p in piles if p["N"] == N]
            by_grid[N] = dict(piles=len(pp), topples=stats([p["topples"] for p in pp]), lost=stats([p["lost"] for p in pp]))
        say("[4/5] making the picture and the piece ...")
        svg, pfacts, art = make_picture(seed, trace)
        wav, mfacts = make_music(seed, trace)
        skipped = [s["step"] for s in ver["steps"] if s["status"] == "SKIP"]
        tiers = {"quick": "the standard and full tiers. Lean did not check the proofs in this run: the quick tier checks files, records and Python mirrors only",
                 "standard": "the full tier (the steps difftest, lean4checker, pdfs and cbmc of the library's verify.py)", "full": ""}
        not_checked = []
        if tiers.get(ver["tier"]):
            not_checked.append("Not run at this tier: " + tiers[ver["tier"]] + ".")
        if skipped:
            not_checked.append("Skipped on this device: " + ", ".join(skipped) + ".")
        not_checked += [
            "Whether the copy fetched is the one its author signed: the release tag's signature was not verified by this tool.",
            "The simulations are random cases. They can find a counterexample; they cannot show there is none.",
            "Nothing here says the mathematics models people, money or policy, or that any result is new.",
            "The speculative note and the pieces were not checked against anything, and are not evidence.",
        ]
        R = dict(tool="witness.py " + VERSION, finished=time.strftime("%Y-%m-%d %H:%M:%S %Z"), platform=platform.platform(),
                 python=platform.python_version(), library=dict(how=how, commit=commit, ref=None if a.library else REF),
                 verification=ver,
                 simulation=dict(cases=len(rows) + len(piles), violations=v1 + v2,
                                 sharing=dict(runs=len(rows), violations=v1, by_network=by_net),
                                 sandpile=dict(piles=len(piles), violations=v2, by_grid=by_grid)),
                 entropy=dict(seed=seed.hex(), sources=sources), not_checked=not_checked,
                 pieces=dict(label="speculative and unverified: imagination, not a claim", picture=pfacts, music=mfacts))
        R["ok"] = ver["counts"]["FAIL"] == 0 and ver.get("exit", 1) == 0 and v1 + v2 == 0
        say("[5/5] writing the report ...")
        os.makedirs(a.out, exist_ok=True)
        files = {"report.html": build_html(R, svg, wav).encode(), "report.txt": build_text(R).encode(),
                 "report.json": json.dumps(R, indent=1).encode(), "picture.svg": svg.encode(), "piece.wav": wav}
        for name, data in files.items():
            with open(os.path.join(a.out, name), "wb") as fh:
                fh.write(data)
        say("\n" + build_text(R))
        c = ver["counts"]
        say("RESULT: %s  (%d passed, %d skipped, %d failed; %d simulated cases, %d violations)\n" % (
            "no failure" if R["ok"] else "SOMETHING FAILED", c["PASS"], c["SKIP"], c["FAIL"], len(rows) + len(piles), v1 + v2))
        say("5. MADE FROM THIS RUN  (speculative and unverified: imagination, not a claim)\n")
        say(art)
        rep = os.path.abspath(os.path.join(a.out, "report.html"))
        say("\n  The picture: %s. The piece: %s." % (pfacts["short"], mfacts["short"]))
        say("  To see and hear them, open:  " + rep)
        if a.open:
            for cmd in ("termux-open", "xdg-open", "open"):
                if shutil.which(cmd):
                    subprocess.run([cmd, rep], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
        return 0 if R["ok"] else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
