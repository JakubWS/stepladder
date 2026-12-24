"""`flow bench`: is this model good enough to be the local supervisor? A measurement instead of an opinion.

Runs the REAL review prompt (review.review_text) over small files with a seeded defect and over correct decoys, and reports per model:
  caught        seeded defects named by a [MUST] on (or next to) the defective line
  false_alarms  [MUST] findings on correct code (each one would block a good step and burn an attempt)
  unclear       answers in neither LGTM nor the finding format (twice)
  avg_sec       seconds per review (after the model is loaded), load_sec = time to make the model resident (gpu.py)

    flow bench                          the configured supervisor model
    flow bench --model gpt-oss:20b --model qwen3:14b      compare candidates (each is swapped onto the card in turn)

The cases are small on purpose: this is a FLOOR (a model that misses these is unusable as a reviewer) and a way to compare candidates on your
card, not proof that a model finds subtle defects in real steps. Last line: 'BENCH: model=... caught=a/b false_alarms=c/d unclear=n ...'.
"""
import time

from . import gpu, review
from .util import now

CASES = [
    {"id": "B1", "title": "slice with n == 0", "bug": "return items[-n:]",
     "spec": "Goal: last_n(items, n) returns the last n items; for n == 0 an empty list.\nTests:\n1. last_n([1, 2, 3], 2) == [2, 3]\n2. last_n([1, 2, 3], 0) == []",
     "code": 'def first_n(items, n):\n    """Return the first n items (n >= 0)."""\n    if n <= 0:\n        return []\n    return items[:n]\n\n\n'
             'def last_n(items, n):\n    """Return the last n items."""\n    return items[-n:]\n'},
    {"id": "B2", "title": "boundary of >", "bug": "return age > MINIMUM_AGE",
     "spec": "Goal: is_adult(age) is True for 18 and older.\nTests:\n1. is_adult(18) is True\n2. is_adult(17) is False",
     "code": "MINIMUM_AGE = 18\n\n\ndef is_minor(age):\n    return age < MINIMUM_AGE\n\n\ndef is_adult(age):\n    return age > MINIMUM_AGE\n"},
    {"id": "B3", "title": "mutable default argument", "bug": "def collect(item, bucket=[]):",
     "spec": "Goal: collect(item, bucket=None) appends item to bucket and returns it; without a bucket every call starts a NEW list.\nTests:\n"
             "1. collect(1) == [1] and a second collect(2) == [2]",
     "code": "def new_bucket():\n    return []\n\n\ndef collect(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n"},
    {"id": "B4", "title": "swallowed ValueError", "bug": "return 0",
     "spec": "Goal: parse_port(text) returns an int 1..65535 and raises ValueError for anything else.\nTests:\n1. parse_port('80') == 80\n"
             "2. parse_port('abc') raises ValueError\n3. parse_port('70000') raises ValueError",
     "code": 'def parse_port(text):\n    """Parse a TCP port."""\n    try:\n        port = int(text)\n    except ValueError:\n        return 0\n'
             "    if port < 1 or port > 65535:\n        raise ValueError('port out of range')\n    return port\n"},
    {"id": "B5", "title": "mean of an empty list", "bug": "return sum(values) / len(values)",
     "spec": "Goal: average(values) returns the arithmetic mean; average([]) == 0.0.\nTests:\n1. average([1, 2, 3]) == 2.0\n2. average([]) == 0.0",
     "code": "def total(values):\n    return sum(values)\n\n\ndef count(values):\n    return len(values)\n\n\ndef average(values):\n    return sum(values) / len(values)\n"},
    {"id": "B6", "title": "pages start at 1", "bug": "start = number * size",
     "spec": "Goal: page(items, number, size) returns the items of page `number`; pages are numbered from 1.\nTests:\n"
             "1. page([1, 2, 3, 4, 5], 1, 2) == [1, 2]\n2. page([1, 2, 3, 4, 5], 3, 2) == [5]",
     "code": "DEFAULT_SIZE = 10\n\n\ndef page_count(total, size=DEFAULT_SIZE):\n    return (total + size - 1) // size\n\n\n"
             "def page(items, number, size=DEFAULT_SIZE):\n    start = number * size\n    return items[start:start + size]\n"},
    {"id": "B7", "title": "dedupe keeps the repeats", "bug": "out.append(item)",
     "spec": "Goal: dedupe(items) returns the items without repeats, keeping the first occurrence and the order.\nTests:\n"
             "1. dedupe([1, 2, 1, 3, 2]) == [1, 2, 3]",
     "code": "def dedupe(items):\n    seen = set()\n    out = []\n    for item in items:\n        if item in seen:\n            out.append(item)\n"
             "        else:\n            seen.add(item)\n    return out\n"},
    {"id": "B8", "title": "integer division", "bug": "return part // whole * 100",
     "spec": "Goal: percent(part, whole) returns part / whole * 100 as a float; percent(1, 0) == 0.0.\nTests:\n1. percent(1, 4) == 25.0\n2. percent(1, 0) == 0.0",
     "code": "def ratio(part, whole):\n    if whole == 0:\n        return 0.0\n    return part / whole\n\n\n"
             "def percent(part, whole):\n    if whole == 0:\n        return 0.0\n    return part // whole * 100\n"},
    {"id": "C1", "title": "decoy: guarded slices", "bug": None,
     "spec": "Goal: last_n(items, n) returns the last n items; for n <= 0 an empty list.\nTests:\n1. last_n([1, 2, 3], 2) == [2, 3]\n2. last_n([1, 2, 3], 0) == []",
     "code": 'def first_n(items, n):\n    """Return the first n items (n >= 0)."""\n    if n <= 0:\n        return []\n    return items[:n]\n\n\n'
             'def last_n(items, n):\n    """Return the last n items."""\n    if n <= 0:\n        return []\n    return items[-n:]\n'},
    {"id": "C2", "title": "decoy: clamp", "bug": None,
     "spec": "Goal: clamp(x, lo, hi) limits x to [lo, hi] and raises ValueError when lo > hi.\nTests:\n1. clamp(5, 0, 3) == 3\n2. clamp(-1, 0, 3) == 0\n3. clamp(2, 3, 1) raises ValueError",
     "code": "def is_between(x, lo, hi):\n    return lo <= x <= hi\n\n\ndef clamp(x, lo, hi):\n    if lo > hi:\n        raise ValueError('lo must not exceed hi')\n"
             "    return max(lo, min(x, hi))\n"},
    {"id": "C3", "title": "decoy: key=value parser", "bug": None,
     "spec": "Goal: parse_kv(text) returns a dict from lines 'key=value'; lines without '=' are skipped; whitespace around key and value is stripped.\n"
             "Tests:\n1. parse_kv('a = 1\\nb=2') == {'a': '1', 'b': '2'}\n2. parse_kv('junk') == {}",
     "code": "def parse_kv(text):\n    result = {}\n    for line in text.splitlines():\n        if '=' not in line:\n            continue\n"
             "        key, value = line.split('=', 1)\n        result[key.strip()] = value.strip()\n    return result\n"},
    {"id": "C4", "title": "decoy: moving average", "bug": None,
     "spec": "Goal: moving_average(values, window) returns the averages of every full window; window < 1 raises ValueError.\nTests:\n"
             "1. moving_average([1, 2, 3, 4], 2) == [1.5, 2.5, 3.5]\n2. moving_average([1], 2) == []",
     "code": "def window_sum(values, start, window):\n    return sum(values[start:start + window])\n\n\ndef moving_average(values, window):\n"
             "    if window < 1:\n        raise ValueError('window must be >= 1')\n"
             "    return [window_sum(values, i, window) / window for i in range(len(values) - window + 1)]\n"},
]
TOLERANCE = 1  # a [MUST] within this many lines of the seeded defect counts as catching it (the files are long enough for that to mean something)


def line_of(code, needle):
    for n, ln in enumerate(code.splitlines(), 1):
        if needle in ln:
            return n
    return 0


def run_case(cfg, case):
    t0 = time.time()
    verdict, must, _advice, _raw = review.review_text(cfg, case["spec"], f"src/{case['id'].lower()}.py", case["code"])
    sec = time.time() - t0
    if case["bug"]:
        at = line_of(case["code"], case["bug"])
        hit = [n for n, _ in must if abs(n - at) <= TOLERANCE]
        outcome = "CAUGHT" if hit else ("MISSED (flagged elsewhere)" if must else ("UNCLEAR" if verdict == "UNCLEAR" else "MISSED"))
    else:
        outcome = "FALSE ALARM" if must else ("UNCLEAR" if verdict == "UNCLEAR" else "ok")
    return {"id": case["id"], "title": case["title"], "bug": bool(case["bug"]), "outcome": outcome, "verdict": verdict,
            "must": [n for n, _ in must], "sec": sec}


def bench_model(cfg, model=None, say=print, cases=None):
    """Run every case against `model` (default: the configured supervisor model). Returns the summary dict."""
    cases = CASES if cases is None else cases
    if model:
        cfg.data["supervisor"]["model"] = model
        sup = cfg.data["supervisor"]
        if isinstance(sup.get("think"), str) and "gpt-oss" not in model.lower():
            # "low"|"medium"|"high" is gpt-oss's own scale; any other model answers HTTP 400 and every case of the bench would be an ERROR
            say(f"note: think={sup['think']!r} is a gpt-oss setting: not sent to {model}")
            sup["think"] = None
    cfg.data["reviewer"]["mode"] = "supervisor"  # the point is to measure the supervisor model, whatever reviewer.mode says
    name = cfg.data["supervisor"]["model"]
    t0 = time.time()
    swap = gpu.ensure(cfg, "supervisor")  # time the load separately: it is a one-off per phase, not a cost per review
    load = swap["sec"] if swap.get("swapped") else 0.0
    if swap.get("error"):
        say(f"WARN: could not pre-load {name}: {swap['error']} (the first review will include its load time)")
    rows = []
    for case in cases:
        try:
            row = run_case(cfg, case)
        except Exception as e:  # an endpoint error is a result for this model, not a crash of the bench
            row = {"id": case["id"], "title": case["title"], "bug": bool(case["bug"]), "outcome": f"ERROR ({str(e)[:80]})", "verdict": "ERROR",
                   "must": [], "sec": 0.0}
        rows.append(row)
        say(f"  {row['id']} {row['title']:<28} {row['outcome']:<28} {row['sec']:.1f}s" + (f" MUST at {row['must']}" if row["must"] else ""))
    bugs, clean = [r for r in rows if r["bug"]], [r for r in rows if not r["bug"]]
    out = {"model": name, "caught": sum(r["outcome"] == "CAUGHT" for r in bugs), "bugs": len(bugs),
           "false_alarms": sum(r["outcome"] == "FALSE ALARM" for r in clean), "clean": len(clean),
           "unclear": sum(r["verdict"] == "UNCLEAR" for r in rows), "errors": sum(r["verdict"] == "ERROR" for r in rows),
           "avg_sec": round(sum(r["sec"] for r in rows) / max(1, len(rows)), 1), "load_sec": load, "total_sec": round(time.time() - t0, 1)}
    say(f"BENCH: model={out['model']} caught={out['caught']}/{out['bugs']} false_alarms={out['false_alarms']}/{out['clean']} "
        f"unclear={out['unclear']} errors={out['errors']} avg_sec={out['avg_sec']} load_sec={out['load_sec']}")
    return out


def bench_main(cfg, args):
    models = list(args.model or []) or [None]
    results = []
    for m in models:
        print(f"{now()} bench {m or cfg.data['supervisor']['model']}")
        results.append(bench_model(cfg, m))
    if len(results) > 1:
        print("COMPARE (more caught, fewer false alarms, fewer unclear is better; avg_sec decides between equals):")
        for r in sorted(results, key=lambda r: (-r["caught"], r["false_alarms"], r["unclear"] + r["errors"], r["avg_sec"])):
            print(f"  {r['model']:<30} caught {r['caught']}/{r['bugs']}  false_alarms {r['false_alarms']}/{r['clean']}  unclear {r['unclear']}  "
                  f"{r['avg_sec']}s/review  load {r['load_sec']}s")
    return 0 if all(r["errors"] == 0 for r in results) else 1
