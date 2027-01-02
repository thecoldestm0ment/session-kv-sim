"""Render the GPU evidence overview from released E1/P4 CSVs (standard library)."""
from pathlib import Path
import csv, statistics as st, html
root=Path(__file__).resolve().parent
def read(path):
    with (root/path).open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))
e1=read("e1/three-pairs.csv")
p4=[r for r in read("p4/triples.csv") if r["case"]=="tight_overlap" and r["metric"]=="A" and r["matched"]=="True"]
assert len(e1)==len(p4)==3 and all(r["valid"]=="True" and r["matched"]=="True" for r in e1)
m=[st.median(float(r[k]) for r in e1) for k in ("layer_jit_ms","prefetch_jit_ms","prefetch_hint_ms")]
paired=[st.median(float(r[k]) for r in e1) for k in ("layer_minus_hint_ms","prefetch_jit_minus_hint_ms")]
d=sorted(float(r["always"])-float(r["jit"]) for r in p4)
assert [round(x,1) for x in m+paired]==[329.8,195.7,75.7,248.9,122.6]
assert [round(x,1) for x in d]==[118.0,139.9,218.3]
D={
"en":dict(title="Pre-arrival KV restoration: timing and contention",sub="SGLang Direct Linker · RTX 3080 · Qwen3-0.6B · external DRAM · matched microbenchmarks",
a="A   Hint effect, with the default mode as reference",at="Median TTFT (ms); 3 matched seeds per arm",arms=["Layer-wise JIT","Prefetch JIT","Prefetch + hint"],axis="TTFT (ms)",p1="vs. default layer-wise (mode + hint)",p2="Hint effect (same prefetch mode)",delta="Paired median TTFT change",
b="B   Recovery cost under competing demand",bt="P4 competing-demand fixture · target event times",ev=["Start hint","B arrives","A returns"],ev2=["2,048 tokens","cancel requested","re-read needed"],note="A canceled hint needs a fresh on-demand restore.",note2="In-flight reads can occupy the queue until completion.",dot="Returning A: Always − JIT (ms)",foot="E1/P4 released CSVs · logical KV tokens · controlled external DRAM experiments; SSD/Weka evaluation planned.",
tag="3 paired seeds",goal="Next: schedule recovery around demand and return timing."),
"ko":dict(title="요청 전 KV 복구의 이득과 읽기 경합 비용",sub="SGLang Direct Linker · RTX 3080 · Qwen3-0.6B · 외부 DRAM · 대응 마이크로벤치마크",
a="A   요청 전 복구 효과와 기본 모드 참고값",at="TTFT 중앙값(ms) · 조건별 대응 시드 3개",arms=["Layer-wise JIT","Prefetch JIT","Prefetch + 힌트"],axis="TTFT (ms)",p1="기본 layer_wise 대비(모드 + 힌트)",p2="사전 복구 효과(같은 prefetch 모드)",delta="대응 TTFT 변화량 중앙값",
b="B   요청 경합 시 복구 비용",bt="P4 경합 실험 · 목표 이벤트 시각",ev=["힌트 발행","B 도착","A 복귀"],ev2=["2,048토큰","취소 요청","다시 읽기"],note="취소된 힌트의 복구 결과가 폐기돼 A는 재복구한다.",note2="진행 중인 읽기는 완료될 때까지 큐를 점유할 수 있다.",dot="복귀 A: Always − JIT (ms)",foot="E1/P4 공개 CSV · 논리적 KV 복구량 · 외부 DRAM 실측, 향후 공식 SSD/Weka 환경에서 검증",
tag="대응 시드 3개",goal="다음 단계: 복귀 시점과 읽기 경합을 고려한 정책 설계."),
"zh-CN":dict(title="请求到达前恢复 KV：收益与读取竞争",sub="SGLang Direct Linker · RTX 3080 · Qwen3-0.6B · 外部 DRAM · 匹配微基准",
a="A   提前恢复效果与默认模式参考值",at="TTFT 中位数（ms）· 每组 3 个匹配 seed",arms=["Layer-wise JIT","Prefetch JIT","Prefetch + 提示"],axis="TTFT (ms)",p1="相对默认 layer_wise（模式 + 提示）",p2="提前恢复效果（同一 prefetch 模式）",delta="配对 TTFT 变化中位数",
b="B   竞争请求下的恢复代价",bt="P4 竞争请求场景 · 目标事件时间",ev=["发出提示","B 到达","A 返回"],ev2=["2,048 tokens","请求取消","需要重新读取"],note="提示结果被丢弃，A 到达后按需恢复。",note2="读取开始后可能持续占用队列直至完成。",dot="续轮 A：Always − JIT (ms)",foot="E1/P4 公开 CSV · 逻辑 KV token · 外部 DRAM 实测，后续在官方 SSD/Weka 环境验证。",
tag="3 个匹配 seed",goal="下一步：结合会话返回时机与读取竞争设计策略。")}
def make(lang,t):
    s=['<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="650" viewBox="0 0 1280 650" role="img">','<title>'+html.escape(t["title"])+'</title>','<desc>'+html.escape(t["sub"])+'</desc>']
    def rect(x,y,w,h,fill,rx=0):s.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"/>')
    def ln(x,y,X,Y,c="#c6ced6",sw=1.3,dash=None):
        s.append(f'<line x1="{x}" y1="{y}" x2="{X}" y2="{Y}" stroke="{c}" stroke-width="{sw}"'+(f' stroke-dasharray="{dash}"' if dash else '')+'/>')
    def txt(x,y,value,sz=18,weight=400,color="#21364a",anchor="start"):
        s.append(f'<text x="{x}" y="{y}" font-family="Arial, Noto Sans CJK SC, Noto Sans CJK KR, sans-serif" font-size="{sz}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{html.escape(str(value))}</text>')
    def circle(x,y,r,fill,stroke=None):
        s.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}"'+(f' stroke="{stroke}" stroke-width="2"' if stroke else '')+'/>')
    rect(0,0,1280,650,"#fff")
    txt(40,48,t["title"],32,700,"#132c42")
    txt(40,79,t["sub"],17,400,"#5d6b77")
    ln(40,102,1240,102,"#b8c6d1",1.5)
    txt(40,145,t["a"],22,700);txt(40,174,t["at"],16,400,"#5d6b77")
    txt(700,145,t["b"],22,700);txt(700,174,t["bt"],16,400,"#5d6b77")
    ln(674,126,674,562,"#dce3e8",1)
    x0=224;k=360/540
    for u in range(0,501,100):
        x=x0+u*k;ln(x,195,x,365,"#e5ebf0",1);txt(x,386,str(u),13,400,"#637585","middle")
    txt(402,409,t["axis"],15,400,"#536777","middle")
    for i,(y,val,c) in enumerate(zip([220,280,340],m,["#8c9eaf","#4d79a4","#16847f"])):
        txt(40,y+5,t["arms"][i],17,600)
        rect(x0,y-13,val*k,26,c,3)
        txt(645,y+6,f"{val:.1f}",19,700,c,"end")
    ln(40,435,646,435,"#dce3e8",1)
    txt(40,463,t["delta"],16,600,color="#536777")
    txt(40,493,f"−{paired[1]:.1f} ms",24,700,"#16847f");txt(40,517,t["p2"],15,400)
    txt(352,493,f"−{paired[0]:.1f} ms",20,700,"#637585");txt(352,517,t["p1"],15,400)
    # Timeline: proportional event positions only; no invented read duration.
    tx=[730,930,1164]; yy=236
    ln(tx[0],yy,tx[-1],yy,"#8b9dad",2);s.append(f'<path d="M{tx[-1]-3} {yy-5} L{tx[-1]+6} {yy} L{tx[-1]-3} {yy+5}" fill="#8b9dad"/>')
    for i,(x,ts) in enumerate(zip(tx,["0 ms","+30 ms","+65 ms"])):
        col=["#16847f","#c15b47","#4d79a4"][i];circle(x,yy,7,col)
        txt(x,209,ts,18,700,col,"middle")
        txt(x,270,t["ev"][i],16,700,anchor="middle");txt(x,294,t["ev2"][i],15,400,"#5d6b77","middle")
    txt(700,332,t["note"],16,600);txt(700,355,t["note2"],15,400,"#5d6b77")
    ln(700,377,1238,377,"#dce3e8",1)
    txt(700,406,t["dot"],18,700);txt(1238,404,t["tag"],14,400,"#5d6b77","end")
    sx=735;sk=470/250; sy=463
    ln(sx,sy,sx+470,sy,"#9caebe",1.5)
    for v in range(0,251,50):
        x=sx+v*sk;ln(x,sy-4,x,sy+4,"#9caebe",1);txt(x,sy+25,v,13,400,"#637585","middle")
    for i,v in enumerate(d):
        xp=sx+v*sk;circle(xp,sy,7,"#c15b47","#ffffff")
        label_y=sy-20 if i!=1 else sy+52
        ln(xp,sy-7 if i!=1 else sy+7,xp,label_y+5 if i!=1 else label_y-14,"#c15b47",1)
        txt(xp,label_y,f"+{v:.1f}",15,700,"#c15b47","middle")
    txt(700,550,t["goal"],15,400,"#536777")
    rect(0,580,1280,70,"#f3f6f8")
    txt(40,613,t["foot"],16,400,"#5d6b77")
    s.append("</svg>");return "\n".join(s)+"\n"
dest=root.parent/"docs/img";dest.mkdir(parents=True,exist_ok=True)
for lang,t in D.items():
    name="gpu-evidence"+("" if lang=="en" else "."+lang)+".svg"
    (dest/name).write_text(make(lang,t),encoding="utf-8")
    print("wrote",name)
