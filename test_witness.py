#!/usr/bin/env python3
"""Tests for witness.py. Needs a copy of the library:

    python3 tools/witness/test_witness.py /path/to/fair-flows

Each test that says a check "can fail" breaks something on purpose in a temporary copy and
confirms the tool notices. The library itself is never changed.
"""
import ast, hashlib, http.server, importlib.util, json, os, random, shutil, subprocess, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "witness.py")
spec = importlib.util.spec_from_file_location("witness", TOOL)
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)

ok = 0


def check(name, cond, extra=""):
    global ok
    if not cond:
        print("FAIL", name, extra)
        sys.exit(1)
    ok += 1
    print("ok  ", name)


def run(args, cwd):
    return subprocess.run([sys.executable, TOOL] + args, cwd=cwd, capture_output=True, text=True)


def main():
    lib = os.path.abspath(sys.argv[1])
    tmp = tempfile.mkdtemp(prefix="witness-test-")
    try:
        # 1. the file parses as Python 3.8 and imports only the standard library
        src = open(TOOL).read()
        tree = ast.parse(src, feature_version=(3, 8))
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add(n.module.split(".")[0])
        std = set(sys.stdlib_module_names) if hasattr(sys, "stdlib_module_names") else mods
        check("parses as Python 3.8, standard library only", mods <= std, str(mods - std))

        # 2. a clean run: exit 0, five files, the made pieces last in both reports
        seed = "ab" * 32
        r = run(["--library", lib, "--tier", "quick", "--offline", "--seed", seed, "--out", "a"], tmp)
        check("clean run exits 0", r.returncode == 0, r.stdout[-400:] + r.stderr[-400:])
        files = sorted(os.listdir(os.path.join(tmp, "a")))
        check("five files written", files == ["picture.svg", "piece.wav", "report.html", "report.json", "report.txt"], str(files))
        out = r.stdout
        order = [out.index(k) for k in ("1. CHECKED", "2. SIMULATED", "3. NOT CHECKED", "4. SPECULATIVE AND UNVERIFIED", "RESULT:", "5. MADE FROM THIS RUN")]
        check("terminal: sections in order, made pieces last", order == sorted(order))
        page = open(os.path.join(tmp, "a", "report.html")).read()
        order = [page.index(k) for k in ("1. Checked", "2. Simulated", "3. Not checked", "4. Speculative", "5. Made from this run", "<svg", "<audio")]
        check("page: sections in order, picture and audio last", order == sorted(order))
        check("page: nothing but the footer after the audio", page.index("<footer") > page.index("<audio") and page.count("<h2") == 5)
        check("page: both speculative labels present", page.count("Speculative and unverified") == 2)
        check("page: no script, no outside resource loaded", "<script" not in page and "src=\"http" not in page and "@import" not in page)
        R = json.load(open(os.path.join(tmp, "a", "report.json")))
        check("json: verdict, counts and labels", R["ok"] is True and R["simulation"]["violations"] == 0
              and R["simulation"]["cases"] == 135 and "unverified" in R["pieces"]["label"]
              and R["pieces"]["picture"]["shape"] in ("pile", "weave") and R["pieces"]["music"]["shape"] in ("strings", "bells"))

        # 3. the same seed repeats the simulations and the pieces exactly; another seed does not
        r2 = run(["--library", lib, "--tier", "quick", "--offline", "--seed", seed, "--out", "b"], tmp)
        h = lambda d, f: hashlib.sha256(open(os.path.join(tmp, d, f), "rb").read()).hexdigest()
        check("same seed, same picture and piece", h("a", "picture.svg") == h("b", "picture.svg") and h("a", "piece.wav") == h("b", "piece.wav"))
        Rb = json.load(open(os.path.join(tmp, "b", "report.json")))
        check("same seed, same statistics", R["simulation"] == Rb["simulation"])
        svg2, _, _ = W.make_picture(bytes.fromhex("cd" * 32), None)
        check("another seed, another picture", hashlib.sha256(svg2.encode()).hexdigest() != h("a", "picture.svg"))

        # 3b. each piece has two shapes; bytes 4 and 5 of the seed choose; all four are made whole
        S0, _ = W.load_mirrors(lib)
        _, _, trace = W.simulate_sharing(S0, random.Random(7), trials=1)
        check("the trace keeps every sweep, and the total never changes", len(trace["states"]) == len(trace["energy"])
              and len({sum(st) for st in trace["states"]}) == 1)
        got = {}
        for b4 in (0, 1):
            for b5 in (0, 1):
                sd = bytes([9, 9, 9, 9, b4, b5]) + bytes(26)
                svg, pf, text = W.make_picture(sd, trace)
                wav, mf = W.make_music(sd, trace)
                got[(b4, b5)] = (pf["shape"], mf["shape"])
                whole = (svg.startswith("<svg") and svg.rstrip().endswith("</svg>") and "made, not checked" in svg
                         and wav[:4] == b"RIFF" and len(wav) > 200000 and text.strip() and pf["caption"] and mf["caption"])
                check("shapes %s and %s are made whole" % got[(b4, b5)], whole)
        check("the seed chooses among four pairings", got == {(0, 0): ("pile", "strings"), (0, 1): ("pile", "bells"),
                                                             (1, 0): ("weave", "strings"), (1, 1): ("weave", "bells")}, str(got))
        _, pf, _ = W.make_picture(bytes([9, 9, 9, 9, 1, 1]) + bytes(26), None)
        check("with no run to draw from, the picture falls back to the pile", pf["shape"] == "pile")

        # 4. the library was not changed by any of this
        st = subprocess.run(["git", "-C", lib, "status", "--porcelain"], capture_output=True, text=True)
        check("the library is unchanged after the runs", st.returncode != 0 or st.stdout.strip() == "", st.stdout)

        # 5. the verifier's failure reaches the verdict: change one tracked file in a copy
        bad = os.path.join(tmp, "bad1")
        shutil.copytree(lib, bad, ignore=shutil.ignore_patterns(".git", ".lake"))
        with open(os.path.join(bad, "README.md"), "a") as fh:
            fh.write("\nchanged on purpose\n")
        r = run(["--library", bad, "--tier", "quick", "--offline", "--out", "c"], tmp)
        check("can fail: a changed file gives exit 1 and SOMETHING FAILED", r.returncode == 1 and "SOMETHING FAILED" in r.stdout and "integrity" in r.stdout)
        check("can fail: the pieces are still made and still last", r.stdout.index("SOMETHING FAILED") < r.stdout.index("5. MADE FROM THIS RUN"))

        # 6. the simulations can find a violation: a sharing rule that makes a unit from nothing
        S, M = W.load_mirrors(lib)
        true_step = S.step
        def leaky(c, f, u, v):
            t, d = true_step(c, f, u, v)
            if t:
                f[v] += 1
            return t, d
        S.step = leaky
        _, viol, _ = W.simulate_sharing(S, random.Random(1), trials=1)
        S.step = true_step
        check("can fail: a rule that creates a unit is caught", viol > 0, str(viol))
        _, viol, _ = W.simulate_sharing(S, random.Random(1), trials=1)
        check("the true rule under the same seed: no violation", viol == 0)

        # 7. the sandpile check can fail: a topple that depends on the order
        true_topple = M.topple
        calls = [0]
        def odd(N, i, j, z):
            calls[0] += 1
            z = true_topple(N, i, j, z)
            if calls[0] % 7 == 0:
                z = dict(z); z[(i, j)] = z.get((i, j), 0) + 1
            return z
        M.topple = odd
        _, viol = W.simulate_sandpile(M, random.Random(2), cases=20)
        M.topple = true_topple
        check("can fail: a topple that adds grains is caught", viol > 0, str(viol))

        # 8. entropy: a beacon that answers is mixed in and named; one that does not is reported
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"pulse": {"outputValue": "FEEDFACE" * 8}}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)
            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            os.environ.pop(k, None)
        os.environ["no_proxy"] = "127.0.0.1"
        beacons = [("test beacon", "http://127.0.0.1:%d/" % srv.server_port, "outputValue"),
                   ("dead beacon", "http://127.0.0.1:9/", "randomness")]
        s1, lines = W.gather_entropy(False, None, beacons)
        srv.shutdown()
        check("beacon that answers is used and named", lines[1] == ("test beacon", "FEEDFACEFEEDFACE…", True), str(lines))
        check("beacon that does not answer is reported, run goes on", lines[2][2] is False and "did not answer" in lines[2][1] and len(s1) == 32)
        s2, lines = W.gather_entropy(True, None, beacons)
        check("--offline asks nobody", len(lines) == 2 and lines[1][2] is False and s1 != s2)

        print("\n%d checks passed" % ok)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
