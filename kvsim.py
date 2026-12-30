"""Closed-loop, trace-driven simulation of KV-cache policies for agent sessions.

This is a simplified CPU model for choosing which policy idea is worth building.
All times are simulated.

Model
- N clients replay main-agent turns. The next turn arrives (recorded gap) seconds
  after the simulated end of the previous one, so a slow server delays later turns.
  When a session ends, its client starts another one.
- L1 (GPU KV memory, modeled as one pool) holds one contiguous prefix per session.
  Eviction trims its tail. Sessions share nothing, because the trace's block ids are
  local to a session.
- L3 (remote store) holds every finished prompt; writing to it is free. One L3->L1
  link serves demand reads before prefetch chunks. Tokens count as present in L1
  only after their transfer has finished.
- One prefill server; decode runs beside it at a fixed time per token.
- engine="layer_wise": the L3 read runs inside the forward pass, so the server is
  held for max(load, compute). engine="queued": the read starts while the request
  waits, into reserved L1 space (an idealised load_mode=prefetch).
- A request reserves its prompt plus OUT_BUDGET tokens, because the server does not
  know the output length. Longer outputs take more space as they are generated.
- KV of a waiting request without a reservation can still be evicted, after idle
  sessions, newest waiter first. Ended sessions stay in L1 until they are evicted.

Configuration keys
- evict: "lru", "hazard" (keep the sessions most likely to return within H seconds,
  estimated from calibration sessions), "oracle" (true next arrival).
- prefetch: "none", "jit" (the session's own median gap), "hintX" (a signal X seconds
  before the next turn), "oracle".
- abstain: a prefetch never evicts a session with a better eviction score.
- quiet: a prefetch is dropped as soon as a request waits for L1 space or the server.
- sched: "fcfs" (default), "lpm" (longest prefix still in L1 first), or "lpm-all"
  (longest reusable prefix first, whether it is in L1 or only in L3).
- gate=(tau, max_hold): router-side session limit. New sessions wait while the
  sessions already let through would not fit in L1 together with them. A paused
  session keeps its place for tau seconds (tau < 0: -tau times its restore time) and
  gives it up after max_hold seconds if others wait. This is a soft limit: a session
  that was let in may still grow.

"oracle" reads the future and serves as a reference point. "hintX" is also fed from the recorded next arrival: it stands for a notice
from the agent runtime that the trace does not contain. The other policies see only
past events. In particular, they do not know output lengths or that a session ended.
"""
import bisect
import heapq
import itertools
import random

KV = 262144            # bytes per token, Qwen3-32B
CHUNK = 4096           # prefetch chunk in tokens
OUT_BUDGET = 4096      # output tokens reserved at admission (SGLang clips its estimate here)
PREFILL = 8000.0       # new tokens per second (assumed)
FIXED = 0.03           # seconds per prefill step (assumed)
TPOT = 0.025           # seconds per output token (assumed)
INF = float("inf")


def gbin(g):
    """Bucket of the previous gap; 5 means there was none."""
    return 5 if g is None else bisect.bisect_right((3, 10, 60, 300), g)


class Hazard:
    """P(return within H | idle for e, class), counted on calibration sessions.
    Sessions that never return count as an infinite gap."""

    def __init__(self, sessions):
        self.t = {}
        for s in sessions:
            prev = None
            for _, _, out, gap in s:
                for key in ((gbin(prev), out < 100), None):
                    self.t.setdefault(key, []).append(INF if gap is None else gap)
                prev = gap
        for v in self.t.values():
            v.sort()

    def p(self, cls, e, H):
        v = self.t.get(cls)
        if v is None or len(v) - bisect.bisect_left(v, e) < 30:
            v = self.t[None]
        a = bisect.bisect_left(v, e)
        return (bisect.bisect_left(v, e + H) - a + 0.5) / (len(v) - a + 1.0)


class Session:
    def __init__(self, turns, measured):
        self.turns, self.measured = turns, measured
        self.i = 0             # next turn
        self.res = 0           # tokens in L1 (while busy: tokens reserved)
        self.known = 0         # tokens of the reusable prefix that exist in L3
        self.last = 0.0        # end of the last turn
        self.busy = False      # reserved or running, cannot be evicted
        self.wait = 0          # arrival number while waiting without a reservation
        self.next = INF        # true next arrival (read by the oracle only)
        self.gaps = []         # past gaps
        self.cls = None


class Sim:
    """One run. An event (time, order, name, *args) calls the method of that name.

    measured: the sessions whose turns are reported, the same for every policy.
    background: sessions that warm the system up and keep the load steady until the
    last measured session has ended. Their turns are not reported."""

    def __init__(self, measured, background, hazard, cfg):
        self.c, self.haz, self.cap = cfg, hazard, cfg["l1"]
        if max(t[0] for s in itertools.chain(measured, background) for t in s) + OUT_BUDGET > self.cap:
            raise ValueError("L1 is smaller than a single request")
        rnd = random.Random(cfg["seed"])
        measured, background = list(measured), list(background)
        rnd.shuffle(measured)
        rnd.shuffle(background)
        warm = [background.pop() for _ in range(min(cfg["n"], len(background) - 1))]
        fill = itertools.cycle(background)
        self.todo = itertools.chain((Session(s, False) for s in warm), (Session(s, True) for s in measured),
                                    (Session(s, False) for s in fill))
        self.left = len(measured)
        self.rate = cfg["bw"] * 1e9 / KV      # tokens per second on the link
        self.ev, self.seq, self.now = [], 0, 0.0
        self.live = {}            # sessions with tokens in L1, in order of insertion
        self.used = 0
        self.nwait = 0
        self.q, self.demand, self.ready = [], [], []
        self.rq, self.active = [], {}         # held at the router; session -> (tokens, since)
        self.pf = []              # sessions to prefetch
        self.fly = None           # prefetch chunk on the wire: [session, first token, tokens]
        self.srv_free, self.srv_free_at = True, 0.0
        self.link_busy, self.link_until = False, 0.0
        self.rec = []
        self.read = 0             # L3 tokens read for measured sessions
        self.spill = 0            # output tokens that found no space
        self.t0 = None            # first measured arrival
        self.out_done = 0         # output tokens finished since then, all sessions

    def at(self, t, *e):
        self.seq += 1
        heapq.heappush(self.ev, (t, self.seq) + e)

    # ---- L1 ---------------------------------------------------------------
    def set_res(self, x, tokens):
        self.used += tokens - x.res
        x.res = tokens
        if tokens:
            self.live.setdefault(x)
        else:
            self.live.pop(x, None)

    def score(self, x):
        """Higher = keep. Only unlocked sessions are compared."""
        p = self.c["evict"]
        if x.wait:                                  # already back: keep, first come first
            return 1e15 - x.wait
        if p == "lru":
            return x.last
        if p == "hazard":
            return self.haz.p(x.cls, self.now - x.last, self.c["H"])
        if p == "oracle":
            return -x.next
        raise ValueError(p)

    def victims(self, me):
        return [x for x in self.live if not x.busy and x is not me]

    def make_room(self, need, me, floor=None):
        """Free space for `need` tokens. With `floor`, never evict a better session."""
        short = self.used + need - self.cap
        if short <= 0:
            return True
        v = self.victims(me)
        if floor is not None:
            v = [x for x in v if self.score(x) < floor]
        if sum(x.res for x in v) < short:
            return False
        for x in sorted(v, key=self.score):
            d = min(short, x.res)
            self.set_res(x, x.res - d)
            short -= d
            if short <= 0:
                break
        return True

    # ---- session life cycle -----------------------------------------------
    def start(self):
        x = next(self.todo)
        self.at(self.now, "arrive", x)

    def arrive(self, x):
        prompt, reuse, out, _ = x.turns[x.i]
        if x.measured and self.t0 is None:
            self.t0 = self.now
        x.known = min(x.known, reuse)
        if x.res > reuse:                           # branch: drop the stale tail
            self.set_res(x, reuse)
        self.pf = [y for y in self.pf if y is not x]
        self.nwait += 1
        x.wait = self.nwait
        j = dict(x=x, t=self.now, prompt=prompt, reuse=reuse, out=out, router=0.0)
        if self.c.get("gate"):
            if x in self.active:
                self.active[x] = (prompt + OUT_BUDGET, self.active[x][1])
                self.q.append(j)
            else:
                self.rq.append(j)
                self.open_gate()
        else:
            self.q.append(j)
        self.progress()

    def open_gate(self):
        while self.rq:
            j = self.rq[0]
            f = j["prompt"] + OUT_BUDGET
            if self.active and sum(a for a, _ in self.active.values()) + f > self.cap:
                return
            self.rq.pop(0)
            self.active[j["x"]] = (f, self.now)
            j["router"] = self.now - j["t"]
            self.q.append(j)

    def expire(self, x, i):
        if x.i == i and x in self.active and not x.busy and not x.wait:
            del self.active[x]
            self.open_gate()
            self.progress()

    def pick(self):
        if self.c.get("sched", "fcfs") == "fcfs":
            return 0
        where = "known" if self.c["sched"] == "lpm-all" else "res"
        return max(range(len(self.q)), key=lambda n: (getattr(self.q[n]["x"], where), -n))

    def reserve(self, j):
        """Lock L1 space for the request; fixes how much must still come from L3."""
        x = j["x"]
        fly = self.fly[2] if self.fly and self.fly[0] is x else 0
        if not self.make_room(j["prompt"] + OUT_BUDGET - x.res - fly, x):
            return False
        j["late"] = max(0, j["reuse"] - x.res)      # not in L1 yet
        joined = 0
        if fly:                                     # wait for that chunk, do not read it twice
            if self.fly[1] == x.res:
                joined = min(fly, j["late"])
            self.used -= fly
            self.fly = None
        j["wire"] = j["late"] - joined
        j["reserved"] = self.now
        x.wait, x.busy = 0, True
        self.set_res(x, j["prompt"] + OUT_BUDGET)
        self.count_read(x, j["wire"])
        return True

    def count_read(self, x, tokens):
        if x.measured:
            self.read += tokens

    def progress(self):
        if self.c["engine"] == "queued":
            while self.q:
                n = self.pick()
                if not self.reserve(self.q[n]):
                    break
                j = self.q.pop(n)
                (self.demand if j["late"] else self.ready).append(j)
        self.kick_link()
        if not self.srv_free:
            return
        if self.c["engine"] == "queued":
            if self.ready:
                j = self.ready.pop(0)
                stall = max(0.0, j["loaded"] - max(self.srv_free_at, j["reserved"])) if j["late"] else 0.0
                self.serve(j, self.compute(j), stall)
        elif self.q:
            n = self.pick()
            if self.reserve(self.q[n]):
                j = self.q.pop(n)
                compute, load = self.compute(j), 0.0
                if j["late"]:
                    load = max(0.0, self.link_until - self.now) + j["wire"] / self.rate
                    self.link_until = self.now + load
                self.serve(j, max(compute, load), max(0.0, load - compute))

    def compute(self, j):
        return FIXED + (j["prompt"] - j["reuse"]) / self.c.get("prefill", PREFILL)

    def serve(self, j, busy, stall):
        """stall: time in which nothing but this request's L3 read held it up."""
        self.srv_free = False
        j["stall"] = stall
        self.at(self.now + busy, "first", j)

    def first(self, j):
        x, tpot = j["x"], self.c.get("tpot", TPOT)
        self.srv_free, self.srv_free_at = True, self.now
        if x.measured:
            self.rec.append(dict(first=x.i == 0, ttft=self.now - j["t"], late=j["late"], reuse=j["reuse"],
                                 stall=j["stall"], router=j["router"], compute=self.compute(j)))
        for n in range(OUT_BUDGET, j["out"], OUT_BUDGET):
            self.at(self.now + n * tpot, "grow", x)
        self.at(self.now + j["out"] * tpot, "finish", j)
        self.progress()

    def grow(self, x):
        if self.make_room(OUT_BUDGET, x):
            self.set_res(x, x.res + OUT_BUDGET)
        else:
            self.spill += OUT_BUDGET

    def finish(self, j):
        x = j["x"]
        gap = x.turns[x.i][3]
        x.i += 1
        x.busy = False
        x.last = self.now
        x.known = j["prompt"]
        x.cls = (gbin(x.gaps[-1] if x.gaps else None), j["out"] < 100)
        self.set_res(x, min(x.res, j["prompt"] + j["out"]))
        if self.t0 is not None:
            self.out_done += j["out"]
        if x in self.active:
            tau, hold = self.c["gate"]
            if self.rq and self.now - self.active[x][1] > hold:
                del self.active[x]
                self.open_gate()
            else:
                self.at(self.now + (tau if tau >= 0 else -tau * x.known / self.rate), "expire", x, x.i)
        if gap is None:
            x.next = INF
            self.left -= x.measured
            self.start()
        else:
            gap = min(gap, self.c.get("gapcap", INF))
            x.next = self.now + gap
            self.at(x.next, "arrive", x)
        self.plan(x, gap)
        if gap is not None:
            x.gaps.append(gap)                      # visible to policies at the next finish
        self.progress()

    # ---- pre-arrival prefetch ---------------------------------------------
    def plan(self, x, gap):
        """`gap` is the truth and may be used only by "oracle" and "hintX"."""
        p = self.c["prefetch"]
        restore = x.known / self.rate
        if p == "jit":
            past = sorted(x.gaps[-20:])
            wait = (past[len(past) // 2] if len(past) >= 3 else 2.5) - restore
        elif p == "none" or gap is None:
            return
        elif p == "oracle":
            wait = gap - 1.2 * restore - 0.2
        else:
            wait = gap - float(p.removeprefix("hint"))
        self.at(self.now + max(0.0, wait), "want", x, x.i)

    def want(self, x, i):
        if x.i == i and not x.busy and not x.wait and x.res < x.known and x not in self.pf:
            self.pf.append(x)
            self.kick_link()

    # ---- the L3 link --------------------------------------------------------
    def transfer(self, tokens, *event):
        self.link_busy = True
        self.link_until = self.now + tokens / self.rate
        self.at(self.link_until, *event)

    def kick_link(self):
        if self.link_busy:
            return
        if self.now < self.link_until - 1e-12:      # held by a layer_wise load
            self.link_busy = True
            self.at(self.link_until, "link_free")
            return
        if self.demand:
            j = self.demand.pop(0)
            self.transfer(j["wire"], "demand_done", j)
            return
        while self.pf:
            x = self.pf[0]
            d = min(CHUNK, x.known - x.res)
            floor = self.score(x) if self.c.get("abstain") else None
            held = self.c.get("quiet") and self.q
            if held or x.busy or x.wait or d <= 0 or not self.make_room(d, x, floor):
                self.pf.pop(0)
                continue
            self.used += d                          # reserved now, present when it has arrived
            self.fly = [x, x.res, d]
            self.count_read(x, d)
            self.transfer(d, "chunk_done", self.fly)
            return

    def link_free(self):
        self.link_busy = False
        self.progress()

    def demand_done(self, j):
        j["loaded"] = self.now
        self.ready.append(j)
        self.link_free()

    def chunk_done(self, chunk):
        if self.fly is chunk:                       # otherwise a request has taken it over
            x, start, d = chunk
            self.fly = None
            self.used -= d
            if x.res == start:                      # the prefix below it is still there
                self.set_res(x, max(x.res, min(start + d, x.known)))
        self.link_free()

    # ---- run ------------------------------------------------------------------
    def run(self):
        for _ in range(self.c["n"]):
            self.start()
        while self.left:
            if not self.ev:
                raise RuntimeError("simulation stalled")
            e = heapq.heappop(self.ev)
            self.now = e[0]
            getattr(self, e[2])(*e[3:])
            assert self.used <= self.cap, "L1 over capacity"
            if self.c.get("check"):
                assert self.used == sum(x.res for x in self.live) + (self.fly[2] if self.fly else 0), "L1 accounting"
        r = [x for x in self.rec if not x["first"]]
        t = sorted(x["ttft"] for x in r)
        n = len(r)
        mean = lambda key: sum(x[key] for x in r) / n
        new = [x["ttft"] for x in self.rec if x["first"]]
        return dict(resumed_turns=n, ttft_mean=sum(t) / n, ttft_p50=t[n // 2], ttft_p95=t[int(.95 * n)],
                    ttft_p99=t[int(.99 * n)], ttft_max=t[-1], first_turn_ttft_mean=sum(new) / len(new),
                    late_share=sum(x["late"] for x in r) / max(1, sum(x["reuse"] for x in r)),
                    stall_mean=mean("stall"), router_mean=mean("router"), compute_mean=mean("compute"),
                    l3_read_tokens=self.read, spilled_tokens=self.spill,
                    output_tokens_per_s=self.out_done / (self.now - self.t0))
