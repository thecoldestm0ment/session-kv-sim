"""Draw the README figures as SVG files in docs/img/, in English, Korean, and Chinese.

python figures.py
"""
import html
import os

import experiments as x
from kvsim import FIXED, KV, PREFILL

OUT = os.path.join(x.HERE, "docs", "img")
FONT = ("-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', 'PingFang SC', "
        "'Microsoft YaHei', 'Apple SD Gothic Neo', 'Malgun Gothic', Helvetica, Arial, sans-serif")
INK, GRAY, GRID = "#0d0d0d", "#595959", "#e4e4e4"
READ, PREFETCH, QUIET = "#e0560f", "#00866b", "#257de0"     # same meaning in every figure
OWN, OTHERS, WAIT, COMPUTE = "#4a5f7a", "#c5d2de", "#e6e6e6", "#3d3d3d"


def text(x0, y, s, size=23, weight=400, fill=INK, anchor="start"):
    return (f'<text x="{x0:g}" y="{y:g}" font-family="{FONT}" font-size="{size}" font-weight="{weight}"'
            f' fill="{fill}" text-anchor="{anchor}">{html.escape(s)}</text>')


def rect(x0, y, w, h, fill="#ffffff", stroke="none", width=2, r=10, dash=""):
    return (f'<rect x="{x0:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{r}" fill="{fill}" stroke="{stroke}"'
            f' stroke-width="{width}"' + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")


def line(d, stroke=INK, width=2.5, dash="", arrow=""):
    return (f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{width}" stroke-linejoin="round"'
            + (f' stroke-dasharray="{dash}"' if dash else "")
            + (f' marker-end="url(#{arrow})"' if arrow else "") + "/>")


def badge(x0, y, n):
    return f'<circle cx="{x0:g}" cy="{y:g}" r="17" fill="{INK}"/>' + text(x0, y + 8, str(n), 22, 700, "#ffffff", "middle")


def card(w, h, t, body):
    heads = "".join(
        f'<marker id="{i}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">'
        f'<path d="M0 0.6L10 5L0 9.4z" fill="{c}"/></marker>' for i, c in (("k", INK), ("r", READ), ("p", PREFETCH)))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img"'
            f' aria-labelledby="t d"><title id="t">{html.escape(t["title"])}</title>'
            f'<desc id="d">{html.escape(t["sub"])}</desc><defs>{heads}</defs>'
            + rect(1, 1, w - 2, h - 2, stroke="#d0d7de", r=16)
            + text(40, 60, t["title"], 31, 700) + text(40, 100, t["sub"], 24, 400, GRAY) + body + "</svg>\n")


def blocks(x0, y, colors):
    return "".join(rect(x0 + 36 * i, y, 30, 30, c, r=5) for i, c in enumerate(colors))


def overview(t):
    """One round trip of an agent session."""
    b = "".join(rect(40 + o, 148 - o, 860, 140, stroke="#b5b5b5", width=1.5, r=14) for o in (16, 8))
    b += rect(40, 148, 860, 140, "#f6f6f6", GRAY, r=14) + text(60, 182, t["agent"], 22, 700)
    b += text(880, 182, t["many"], 23, 400, GRAY, "end")
    b += rect(90, 204, 210, 62, stroke=INK) + text(195, 243, t["ask"], 24, 600, anchor="middle")
    b += rect(640, 204, 210, 62, stroke=INK) + text(745, 243, t["tool"], 24, 600, anchor="middle")
    b += line("M640 235H306", arrow="k")

    b += rect(40, 368, 860, 356, "#f6f6f6", GRAY, r=14) + text(60, 402, t["server"], 22, 700)
    for x0, (name, note) in zip((90, 365, 640), t["stages"]):
        b += rect(x0, 420, 210, 78, stroke=INK) + text(x0 + 105, 453, name, 24, 600, anchor="middle")
        b += text(x0 + 105, 482, note, 21, 400, GRAY, "middle")
    b += line("M195 266V414", arrow="k") + badge(195, 330, 3) + text(222, 338, t["request"], 23, 400, GRAY)
    b += line("M745 420V272", arrow="k") + badge(745, 330, 1) + text(772, 338, t["answer"], 23, 400, GRAY)
    b += line("M300 459H359", arrow="k") + line("M575 459H634", arrow="k") + badge(604, 432, 5)

    b += rect(64, 524, 812, 180, stroke=INK) + text(84, 562, "L1", 26, 700) + text(84, 592, t["l1"], 23, 400, GRAY)
    bx = 330
    b += blocks(bx, 544, [OTHERS] * 15) + blocks(bx, 588, [OWN] * 3 + [OTHERS] * 12)
    b += rect(bx + 104, 584, 182, 38, "none", INK, 2.5, 7, "6 4")
    b += badge(bx + 60, 662, 2) + text(bx + 34, 670, t["evicted"], 23, 400, GRAY, "end")
    b += rect(640, 648, 22, 22, OWN, r=4) + text(670, 667, t["own"], 23, 400, GRAY)
    b += rect(t["x_others"], 648, 22, 22, OTHERS, r=4) + text(t["x_others"] + 30, 667, t["others"], 23, 400, GRAY)

    b += rect(40, 818, 860, 112, "#f6f6f6", GRAY, r=14) + text(60, 860, "L3", 26, 700) + text(60, 890, t["l3"], 23, 400, GRAY)
    b += blocks(bx, 862, [OWN] * 8) + rect(bx + 104, 858, 182, 38, "none", INK, 2.5, 7, "6 4")
    b += text(bx + 304, 885, t["copy"], 23, 400, GRAY)
    b += line(f"M{bx + 150} 856V630", READ, 4, arrow="r") + badge(bx + 150, 770, 4)
    b += text(bx + 122, 778, t["read"], 23, 700, READ, "end")
    b += line(f"M{bx + 240} 856V630", PREFETCH, 4, "9 6", "p")
    b += text(bx + 258, 766, "prefetch", 23, 700, PREFETCH) + text(bx + 258, 794, t["early"], 23, 400, GRAY)

    y, top = 186, []
    for i, (head, *rest) in enumerate(t["steps"]):
        top.append(y)
        b += badge(1000, y, i + 1) + text(1034, y + 9, head, 25, 700)
        b += "".join(text(1034, y + 41 + 29 * k, s, 23, 400, GRAY) for k, s in enumerate(rest))
        y += 98 + 29 * len(rest) + (24 if i == 1 else 0)
    a, z = top[2] - 26, y - 58
    b += line(f"M968 {a}h-14V{z}h14")
    b += (f'<text transform="translate(938 {(a + z) / 2:g}) rotate(-90)" text-anchor="middle" font-family="{FONT}"'
          f' font-size="26" font-weight="700" fill="{INK}">TTFT</text>')
    return card(1440, 966, t, b)


def timeline(t, reused=131_904, new=1_664):
    """Two requests, layer_wise reads: A arrives just before B. Token counts are trace medians."""
    compute, read = FIXED + new / PREFILL, reused * KV / 7e9
    x0, scale = 400, 158
    b = ""
    for s in range(6):
        b += line(f"M{x0 + s * scale} 138V404", GRID if s else GRAY, 1.5)
        b += text(x0 + s * scale, 434, f"{s}{t['s']}", 21, 400, GRAY, "middle")
    for case, (name, first) in enumerate(zip(t["cases"], (compute, max(read, compute)))):
        y = 150 + 136 * case
        b += text(40, y + 54, name, 25, 700)
        for row, who, a, z, c, note in ((0, "A", 0, first, READ if case else COMPUTE, t["read"]),
                                        (1, "B", 0, first, WAIT, t["wait"]), (1, "", first, first + compute, COMPUTE, "")):
            yy = y + 52 * row
            b += rect(x0 + a * scale + 1, yy, (z - a) * scale - 2, 42, c, r=5)
            b += text(x0 - 22, yy + 29, who, 24, 600, anchor="end")
            if case and note:
                b += text(x0 + 18, yy + 29, note, 23, 600, INK if row else "#ffffff")
            if row == 0 or a:
                b += text(x0 + z * scale + 14, yy + 29, f"{z:.2f}{t['s']}", 24, 700)
        if not case:
            b += line(f"M40 {y + 118}H1400", GRID, 1.5)
    b += rect(40, 418, 22, 22, COMPUTE, r=4) + text(70, 437, t["compute"], 23, 400, GRAY)
    return card(1440, 470, t, b)


def prefetch(t, bw=7):
    """What always prefetching on a 2 s notice changes, for three orders of the queue."""
    m = x.means(x.read("results", "eval"))
    series = (("lpm", INK, ""), ("lpm-all", QUIET, ""), ("fcfs", PREFETCH, "9 7"))
    change = lambda l1, name, k: 100 * (m["layer_wise", l1, bw, name + "+hint2"][k] / m["layer_wise", l1, bw, name][k] - 1)
    mark = lambda px, py, c, dash: (f'<circle cx="{px:.1f}" cy="{py:.1f}" r="8" fill="{"#ffffff" if dash else c}"'
                                    f' stroke="{c if dash else "#ffffff"}" stroke-width="{3 if dash else 2}"/>')
    b = text(40, 154, t["order"], 23, 600)
    for (_, c, dash), name, lx in zip(series, t["series"], t["x_series"]):
        b += line(f"M{lx} 146h44", c, 4, dash) + mark(lx + 22, 146, c, dash) + text(lx + 56, 154, name)
    y = lambda v: 418 - 8 * v
    for x0, key, name in zip((130, 830), ("ttft_mean", "ttft_p95"), t["panels"]):
        px = lambda l1: x0 + 207 * (l1 - 1)
        b += text(x0 - 30, 212, name, 25, 700)
        for v in (-20, -10, 0, 10, 20):
            b += line(f"M{x0 - 30} {y(v):g}H{x0 + 545}", GRID if v else GRAY, 1.5 if v else 2)
            b += text(x0 - 40, y(v) + 7, f"{v:+d}%" if v else "0%", 21, 400 if v else 700, GRAY, "end")
        b += text(x0 + 545, y(20) + 28, t["slower"], 21, 400, GRAY, "end")
        b += text(x0 - 22, y(-20) - 12, t["faster"], 21, 400, GRAY)
        b += text(x0 - 40, 622, "L1", 23, 600, anchor="end")
        for l1 in x.SIZES:
            b += text(px(l1), 622, f"{l1:g}M", 23, 600, anchor="middle")
        for name, c, dash in reversed(series):
            v = [change(l1, name, key) for l1 in x.SIZES]
            b += line("M" + "L".join(f"{px(l1):.1f} {y(u):.1f}" for l1, u in zip(x.SIZES, v)), c, 4, dash)
            b += "".join(mark(px(l1), y(u), c, dash) for l1, u in zip(x.SIZES, v))
        last = sorted(change(3, name, key) for name, *_ in series)
        ends = [f"{v:.0f}%" for v in (last[-1], last[0])]
        b += text(px(3) + 18, y(sum(last) / 3) + 8, ends[0] if ends[0] == ends[1] else t["to"].format(*ends), 23, 700)
        if key == "ttft_p95":
            b += text(px(1) + 18, y(change(1, "lpm", key)) - 10, f"{change(1, 'lpm', key):+.0f}%", 23, 700)
    return card(1440, 650, t, b)


EN = dict(
    overview=dict(
        title="While a tool runs, the session's KV is pushed out of GPU memory",
        sub="One round trip of session A. Each small square is a block of KV.",
        agent="Agent A", many="32 agents like this run at once", ask="Next request", tool="Run the tool",
        server="GPU server", stages=(("Queue", "space and turn"), ("Prefill", "one at a time"), ("Decode", "rest of answer")),
        request="request", answer="answer", l1="GPU memory", l3="Remote store", evicted="A's blocks evicted",
        own="A", others="others", x_others=706, copy="keeps a full copy", read="read what is missing",
        early="before the request arrives",
        steps=(("The answer ends", "A's KV stays in L1."),
               ("A's KV is evicted", "Other sessions take the space", "while A runs its tool."),
               ("A returns and waits", "For L1 space and for its turn.", "Most of the TTFT is spent here."),
               ("Missing KV is read", "Requests behind A wait too."),
               ("The first token comes out",))),
    timeline=dict(
        title="Two requests, with and without a slow read",
        sub="Worked example at 7 GB/s. A arrives just before B, and B's KV is in L1. Bars end at the TTFT.",
        cases=("A's KV is in L1", "A's KV is only in L3"), read="A reads its KV from L3", wait="B waits for A",
        compute="compute", s=" s"),
    prefetch=dict(
        title="What prefetching on a 2-second notice does to TTFT",
        sub="Simulated change against the same queue order without prefetch, 7 GB/s, reads inside the forward pass.",
        order="Queue order:", series=("LPM, counts L1 only", "LPM, counts L1 and L3", "FCFS"), x_series=(190, 530, 880),
        panels=("Mean TTFT", "p95 TTFT (slow requests)"), slower="slower", faster="faster", to="{} to {}"))
KO = dict(
    overview=dict(
        title="도구를 쓰는 동안 KV가 GPU 메모리에서 밀려난다",
        sub="세션 A의 한 바퀴. 작은 네모 하나가 KV 블록이다.",
        agent="Agent A", many="이런 agent 32개가 동시에 실행", ask="다음 요청", tool="도구 실행",
        server="GPU 서버", stages=(("대기열", "자리와 순서"), ("Prefill", "한 번에 하나"), ("Decode", "나머지 답변")),
        request="요청", answer="답변", l1="GPU 메모리", l3="원격 저장소", evicted="밀려난 A의 블록",
        own="A", others="다른 세션", x_others=706, copy="전체 사본이 있다", read="빠진 KV 읽기",
        early="요청이 오기 전에",
        steps=(("답변이 끝난다", "A의 KV는 L1에 남아 있다."),
               ("KV가 밀려난다", "A가 도구를 쓰는 동안", "다른 세션이 자리를 차지한다."),
               ("돌아와서 기다린다", "L1 자리와 처리 순서를 기다린다.", "TTFT의 대부분이 이 시간이다."),
               ("빠진 KV를 읽는다", "뒤에 있는 요청도 함께 기다린다."),
               ("첫 token이 나온다",))),
    timeline=dict(
        title="요청 A와 B가 첫 token을 받기까지",
        sub="7 GB/s에서 계산한 예시. A가 B보다 조금 먼저 왔고 B의 KV는 L1에 있다. 막대 끝이 TTFT다.",
        cases=("A의 KV가 L1에 있을 때", "A의 KV가 L3에만 있을 때"), read="A가 L3에서 KV를 읽음", wait="B는 A를 기다림",
        compute="연산", s="초"),
    prefetch=dict(
        title="2초 전 신호로 prefetch하면 TTFT가 얼마나 바뀌나",
        sub="처리 순서는 그대로 두고 prefetch만 켰을 때의 변화(모의실험, 7 GB/s, forward 안에서 읽기).",
        order="처리 순서:", series=("LPM (L1에 있는 KV만 셈)", "LPM (L1과 L3의 KV를 셈)", "FCFS"), x_series=(165, 510, 860),
        panels=("평균 TTFT", "p95 TTFT (느린 요청)"), slower="느려짐", faster="빨라짐", to="{} ~ {}"))
ZH = dict(
    overview=dict(
        title="工具运行期间，会话的 KV 会被挤出 GPU 显存",
        sub="会话 A 的一次往返。每个小方块是一个 KV 块。",
        agent="Agent A", many="32 个这样的 agent 同时运行", ask="下一个请求", tool="运行工具",
        server="GPU 服务器", stages=(("队列", "等空间和轮次"), ("Prefill", "一次一个"), ("Decode", "其余回答")),
        request="请求", answer="回答", l1="GPU 显存", l3="远端存储", evicted="A 被淘汰的块",
        own="A", others="其他会话", x_others=706, copy="保留完整副本", read="读取缺失的 KV",
        early="在请求到达之前",
        steps=(("回答结束", "A 的 KV 还留在 L1。"),
               ("KV 被淘汰", "A 运行工具期间，", "其他会话占用了空间。"),
               ("A 返回并等待", "等待 L1 空间和处理轮次。", "TTFT 大部分花在这里。"),
               ("读取缺失的 KV", "排在后面的请求也要等。"),
               ("输出首个 token",))),
    timeline=dict(
        title="请求 A 和 B 拿到首个 token 的过程",
        sub="按 7 GB/s 计算的示例。A 比 B 稍早到达，B 的 KV 在 L1 中。条形末端就是 TTFT。",
        cases=("A 的 KV 在 L1 中", "A 的 KV 只在 L3 中"), read="A 从 L3 读取 KV", wait="B 等待 A",
        compute="计算", s=" 秒"),
    prefetch=dict(
        title="提前 2 秒收到提示就预取，TTFT 会怎样变化",
        sub="处理顺序不变，只打开预取后的变化（模拟结果，7 GB/s，在 forward 内读取）。",
        order="处理顺序：", series=("LPM（只计 L1 中的 KV）", "LPM（计入 L1 和 L3 的 KV）", "FCFS"), x_series=(165, 505, 880),
        panels=("平均 TTFT", "p95 TTFT（慢请求）"), slower="变慢", faster="变快", to="{} 至 {}"))


def figures():
    """{file name: SVG text}"""
    return {f"{f.__name__}{suffix}.svg": f(labels[f.__name__])
            for suffix, labels in (("", EN), (".ko", KO), (".zh-CN", ZH)) for f in (overview, timeline, prefetch)}


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for name, svg in figures().items():
        with open(os.path.join(OUT, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)
        print("docs/img/" + name)
