"""python -m unittest -v"""
import json
import os
import random
import unittest

import experiments
import figures
from extract_turns import session_turns
from kvsim import CHUNK, FIXED, KV, OUT_BUDGET, PREFILL, Hazard, Session, Sim

ALL = dict(experiments.POLICIES, gap=experiments.GAP, oracle=experiments.ORACLE,
           hint=dict(experiments.LPM, prefetch="hint0.5"))
CAUSAL = ("fcfs", "lpm", "lpm-all", "gap", "lpm+gap", "lpm+limit")
RATE = 7e9 / KV


def synthetic(n=40, turns=12, seed=0, first=(20, 300), grow=(20, 300)):
    """Sessions in the format of data/turns.json. first, grow: prompt size in 64-token blocks."""
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        s, prompt = [], 0
        for i in range(turns):
            reuse = prompt
            prompt += 64 * rnd.randint(*(grow if i else first))
            gap = rnd.choice((0.5, 2.0, 5.0, 40.0)) * rnd.uniform(0.5, 1.5)
            s.append([prompt, reuse, rnd.choice((30, 300, 9000)), gap if i + 1 < turns else None])
        out.append(s)
    return out


def sim(sessions, policy, cls=Sim, background=None, **kw):
    cfg = dict(dict(engine="layer_wise", l1=400_000, bw=7, n=8, seed=0, check=1), **policy)
    cfg.update(kw)
    background = background or synthetic(20, seed=99)
    return cls(sessions, background, Hazard(background), cfg)


def paused(turns, res=0, at=0):
    """A session in the middle of a pause, before turn `at`."""
    x = Session(turns, True)
    x.i, x.known, x.res = at, turns[at][1], res
    return x


def bare(*sessions, **cfg):
    """A simulator that holds only the given paused sessions."""
    s = sim([sessions[0].turns], experiments.BASE, **cfg)
    s.ev, s.live = [], {x: None for x in sessions if x.res}
    s.used = sum(x.res for x in sessions)
    return s


class Invariants(unittest.TestCase):
    def test_capacity_accounting_and_same_turns(self):
        """run() asserts that L1 is never over capacity, that the token count adds up
        (check=1), and that the simulation does not stall. Every policy must report
        exactly the same turns."""
        for engine in experiments.ENGINES:
            for l1 in (250_000, 400_000, 800_000):
                for name, p in ALL.items():
                    with self.subTest(engine=engine, l1=l1, policy=name):
                        r = sim(synthetic(), p, engine=engine, l1=l1).run()
                        self.assertEqual(r["resumed_turns"], 40 * 11)
                        self.assertLessEqual(r["late_share"], 1)

    def test_no_late_reads_when_everything_fits(self):
        for name, p in ALL.items():
            with self.subTest(policy=name):
                r = sim(synthetic(), p, l1=10**9).run()
                self.assertEqual((r["late_share"], r["l3_read_tokens"], r["stall_mean"]), (0, 0, 0))


class KnownAnswers(unittest.TestCase):
    TURNS = [[8192, 0, 10, 5.0], [8256, 8192, 10, None]]
    COMPUTE = FIXED + 64 / PREFILL

    def arrive(self, res, engine="layer_wise"):
        x = paused(self.TURNS, res, 1)
        s = bare(x, engine=engine)
        s.arrive(x)
        while not s.rec:
            e = s.ev.pop(0)
            s.now = e[0]
            getattr(s, e[2])(*e[3:])
        return s.rec[0]

    def test_a_hit_costs_only_the_new_tokens(self):
        for engine in experiments.ENGINES:
            r = self.arrive(8192, engine)
            self.assertAlmostEqual(r["ttft"], self.COMPUTE)
            self.assertEqual((r["late"], r["stall"]), (0, 0))

    def test_layer_wise_read_overlaps_with_compute(self):
        r = self.arrive(0)
        self.assertAlmostEqual(r["ttft"], 8192 / RATE)
        self.assertAlmostEqual(r["stall"], 8192 / RATE - self.COMPUTE)

    def test_queued_read_comes_before_compute(self):
        r = self.arrive(0, "queued")
        self.assertAlmostEqual(r["ttft"], 8192 / RATE + self.COMPUTE)
        self.assertAlmostEqual(r["stall"], 8192 / RATE)

    def test_a_late_read_hidden_by_compute_is_not_a_stall(self):
        r = self.arrive(8192 - 512)                 # 0.019 s of transfer, 0.038 s of compute
        self.assertEqual((r["late"], r["stall"]), (512, 0))
        self.assertAlmostEqual(r["ttft"], self.COMPUTE)

    def test_request_larger_than_l1_is_rejected(self):
        with self.assertRaises(ValueError):
            sim(synthetic(), experiments.BASE, l1=20_000)


class TransfersTakeTime(unittest.TestCase):
    """KV that is still on the wire is not in L1."""

    def start(self, engine="layer_wise"):
        x = paused([[CHUNK, 0, 10, 5.0], [CHUNK, CHUNK, 10, None]], 0, 1)
        s = bare(x, engine=engine)
        s.want(x, 1)
        return s, x

    def test_request_waits_for_the_chunk_and_does_not_read_it_twice(self):
        for engine in experiments.ENGINES:
            with self.subTest(engine=engine):
                s, x = self.start(engine)
                self.assertEqual((x.res, s.used), (0, CHUNK))
                s.now = 0.001
                s.arrive(x)
                while not s.rec:
                    e = s.ev.pop(0)
                    s.now = e[0]
                    getattr(s, e[2])(*e[3:])
                self.assertGreaterEqual(s.now, CHUNK / RATE)
                self.assertEqual((s.rec[0]["late"], s.read), (CHUNK, CHUNK))

    def test_chunk_is_dropped_when_the_prefix_below_it_was_evicted(self):
        x = paused([[3 * CHUNK, 0, 10, 5.0], [3 * CHUNK, 3 * CHUNK, 10, None]], CHUNK, 1)
        s = bare(x)
        s.want(x, 1)
        s.set_res(x, CHUNK - 64)
        s.pf.clear()
        s.now = s.link_until
        s.chunk_done(s.fly)
        self.assertEqual((x.res, s.used), (CHUNK - 64, CHUNK - 64))


class QuietSpy(Sim):
    chunks = 0

    def transfer(self, tokens, *event):
        if event[0] == "chunk_done":
            self.chunks += 1
            assert not self.q, "prefetch while a request waits"
        super().transfer(tokens, *event)


class Quiet(unittest.TestCase):
    def test_no_prefetch_starts_while_a_request_waits(self):
        s = sim(synthetic(), ALL["lpm+hint2+quiet"], cls=QuietSpy)
        s.run()
        self.assertGreater(s.chunks, 20)
        with self.assertRaises(AssertionError):     # positive control
            sim(synthetic(), ALL["lpm+hint2"], cls=QuietSpy).run()


class QueueOrder(unittest.TestCase):
    def test_which_kv_counts_towards_the_place_in_line(self):
        """A has the longer reusable prefix, all of it in L3. B has one chunk in L1.
        Then two chunks of A are prefetched."""
        for sched, before, after in (("fcfs", 0, 0), ("lpm", 1, 0), ("lpm-all", 0, 0)):
            with self.subTest(sched=sched):
                a = paused([[4 * CHUNK, 0, 10, 5.0], [4 * CHUNK, 4 * CHUNK, 10, None]], 0, 1)
                b = paused([[2 * CHUNK, 0, 10, 5.0], [2 * CHUNK, 2 * CHUNK, 10, None]], CHUNK, 1)
                s = bare(a, b, sched=sched)
                queue = [dict(x=a), dict(x=b)]
                s.q = queue
                self.assertEqual(s.pick(), before)
                s.q = []
                s.want(a, 1)
                for _ in range(2):
                    s.now = s.link_until
                    s.chunk_done(s.fly)
                self.assertEqual((a.res, b.res), (2 * CHUNK, CHUNK))
                s.q = queue
                self.assertEqual(s.pick(), after)


class Watched(Sim):
    """Logs every eviction, and when a hidden difference first becomes visible."""

    def __init__(self, *a):
        self.log, self.seen = [], float("inf")
        super().__init__(*a)

    def set_res(self, x, tokens):
        if tokens < x.res:
            self.log.append((self.now, x.turns[0][:2], x.i, tokens))
        super().set_res(x, tokens)

    def watch(self):
        self.seen = min(self.seen, self.now)


class NoFutureInformation(unittest.TestCase):
    """Two runs that differ only in something the server cannot know yet. Until the
    difference happens, a causal policy must take exactly the same decisions."""
    SEEDS = 5

    def runs(self, policy, seed, change):
        base = synthetic(seed=seed, first=(400, 700), grow=(1, 20))
        out = []
        for sessions, cls in change(base):
            s = sim(sessions, policy, cls=cls, background=synthetic(20, seed=99, first=(400, 700), grow=(1, 20)),
                    l1=250_000, n=16, prefill=1e6)
            s.run()
            out.append(s)
        seen = min(s.seen for s in out)
        return [[e for e in s.log if e[0] < seen] for s in out]

    @staticmethod
    def next_arrival(base):
        """Every second session returns for turn 2 after 20 s or after 600 s.
        Others pause for up to 60 s, so the change also reorders the next arrivals."""
        class Until(Watched):
            def arrive(self, x):
                if x.measured and x.i >= 2 and x.turns[1][3] in (20.0, 600.0):
                    self.watch()
                super().arrive(x)
        for gap in (20.0, 600.0):
            yield [s[:1] + [s[1][:3] + [gap]] + s[2:] if n % 2 else s for n, s in enumerate(base)], Until

    @staticmethod
    def output_length(base):
        """Turn 1 of every second session generates 5,000 or 30,000 tokens."""
        class Until(Watched):
            def first(self, j):
                if j["x"].measured and j["out"] in (5000, 30000):
                    self.at(self.now + 5000 * 0.025, "watch")
                super().first(j)
        for out in (5000, 30000):
            yield [s[:1] + [s[1][:2] + [out, s[1][3]]] + s[2:] if n % 2 else s for n, s in enumerate(base)], Until

    def test_causal_policies_ignore_the_future(self):
        for change in (self.next_arrival, self.output_length):
            for engine in experiments.ENGINES:
                for name in CAUSAL:
                    evictions = 0
                    for seed in range(self.SEEDS):
                        with self.subTest(change=change.__name__, engine=engine, policy=name, seed=seed):
                            a, b = self.runs(dict(ALL[name], engine=engine), seed, change)
                            self.assertEqual(a, b)
                            evictions += len(a)
                    self.assertGreater(evictions, 0, "no evictions, so the test proves nothing")

    def test_the_check_catches_an_oracle(self):
        """Positive control: policies that do read the future must fail the same check."""
        for name in ("oracle", "lpm+oracle"):
            with self.subTest(policy=name):
                runs = [self.runs(ALL[name], seed, self.next_arrival) for seed in range(self.SEEDS)]
                self.assertTrue(any(a != b for a, b in runs))

    def test_policies_do_not_see_the_next_gap_or_the_end(self):
        """After a turn, the plans of a causal policy are the same whether the session
        returns after 60 s, after 600 s, or never."""
        for name in CAUSAL:
            state = []
            for gap in (60.0, 600.0, None):
                x = paused([[8192, 0, 10, 2.0], [8256, 8192, 10, gap], [8320, 8256, 10, None]], 8192, 1)
                x.gaps = [1.0, 5.0, 20.0]
                s = bare(x, **ALL[name])
                s.arrive(x)
                while x.i < 2:
                    e = s.ev.pop(0)
                    s.now = e[0]
                    getattr(s, e[2])(*e[3:])
                state.append((x.res, x.known, x.last, x.cls, x in s.active,
                              sorted((e[0], e[2]) for e in s.ev if e[2] in ("want", "expire"))))
            with self.subTest(policy=name):
                self.assertEqual(state[0], state[1])
                self.assertEqual(state[0], state[2])

    def test_admission_does_not_see_the_output_length(self):
        kept = []
        for out in (100, 30_000):
            other = paused([[8000, 0, 10, 50.0], [8000, 8000, 10, None]], 8000, 1)
            x = paused([[6000, 0, out, None]])
            s = bare(other, x, l1=2 * (OUT_BUDGET + 8000), background=[[[100, 0, 1, None]]] * 9)
            s.cap = 15_000
            s.arrive(x)
            kept.append(other.res)
        self.assertEqual(kept[0], kept[1])


class EvictionSpy(Sim):
    """Counts evictions that removed only the idle sessions returning last."""
    last_first = other = 0

    def make_room(self, need, me, floor=None):
        before = {x: x.res for x in self.victims(me) if not x.wait}
        ok = super().make_room(need, me, floor)
        cut = [x.next for x in before if x.res < before[x]]
        kept = [x.next for x in before if x.res == before[x]]
        if cut and kept:
            if min(cut) >= max(kept):
                self.last_first += 1
            else:
                self.other += 1
        return ok


class Oracle(unittest.TestCase):
    def test_oracle_evicts_the_session_that_returns_last(self):
        for policy, exact in (("oracle", True), ("fcfs", False)):
            with self.subTest(policy=policy):
                s = sim(synthetic(), dict(ALL[policy], prefetch="none"), cls=EvictionSpy, l1=250_000)
                s.run()
                self.assertGreater(s.last_first, 20)
                self.assertEqual(s.other == 0, exact)


class Extraction(unittest.TestCase):
    def test_reuse_and_gap(self):
        d = {"id": "x", "requests": [
            {"t": 0.0, "api_time": 2.0, "out": 7, "hash_ids": [1, 2, 3]},
            {"requests": [{"t": 3.0, "api_time": 4.0}]},
            {"t": 10.0, "api_time": 1.0, "out": 9, "hash_ids": [1, 2, 4, 5]}]}
        self.assertEqual(session_turns(d), [[192, 0, 7, 8.0], [256, 128, 9, None]])


class StoredResults(unittest.TestCase):
    def test_readme_tables_match_results(self):
        with open(os.path.join(experiments.HERE, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn("\n".join(experiments.table()), readme)
        self.assertIn("\n".join(experiments.headroom_table()), readme)

    def test_translated_readmes_have_the_same_numbers(self):
        cells = [line.split(" | ", 1)[1] for line in experiments.table()[2:]]
        for name in ("README.ko.md", "README.zh-CN.md"):
            with self.subTest(readme=name):
                with open(os.path.join(experiments.HERE, name), encoding="utf-8") as f:
                    readme = f.read()
                self.assertIn("\n".join(experiments.headroom_table()[2:]), readme)
                rows = [line.split(" | ", 1)[1] for line in readme.splitlines()
                        if line.count("%") == 4 and line[0] == "|"]
                self.assertEqual(rows, cells)

    def test_figures_match_results(self):
        self.assertEqual(sorted(os.listdir(figures.OUT)), sorted(figures.figures()))
        for name, svg in figures.figures().items():
            with self.subTest(figure=name), open(os.path.join(figures.OUT, name), encoding="utf-8") as f:
                self.assertEqual(f.read(), svg)

    def test_stored_configurations_match_the_code(self):
        for name in ("tune", "eval", "signal", "orders", "instant", "sens"):
            with self.subTest(experiment=name):
                code = json.loads(json.dumps(experiments.configs(name)))
                self.assertEqual([r["cfg"] for r in experiments.read("results", name)], code)

    def test_the_session_limit_is_the_best_calibration_setting(self):
        best = [n for _, n in experiments.tune_ranking() if n != "lpm"][0]
        self.assertEqual(best, "tau={:g}, hold={}".format(*experiments.GATE))


if __name__ == "__main__":
    unittest.main()
