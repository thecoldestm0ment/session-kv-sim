from pathlib import Path
from collections import defaultdict
from statistics import median
import csv
b=Path(__file__).resolve().parent
def read(p):return list(csv.DictReader((b/p).open(newline='')))
p3=read('p3/fixed-pairs.csv')
assert len(p3)==3 and all(r['valid']=='True' and r['same_input_output_state']=='True' for r in p3)
for r in p3:
 assert float(r['baseline_load_total'])==float(r['hint_load_total'])==2048
 assert float(r['baseline_critical_load_tokens'])==2048 and float(r['hint_critical_load_tokens'])==0
print('P3 paired TTFT reduction median (ms):',round(median(float(r['delta_ms']) for r in p3),3))
p4=read('p4/runs.csv');assert len(p4)==54
groups=defaultdict(list)
for r in p4:groups[(r['seed'],r['case'])].append(r)
assert len(groups)==18
for k,a in groups.items():
 assert {r['arm'] for r in a}=={'jit','always','select'} and len(a)==3
 for col in ('free','prep','input_output','hint'):assert len({r[col] for r in a})==1,(k,col)
trip=read('p4/triples.csv'); assert all(r['matched']=='True' for r in trip)
for s in read('p4/summary.csv'):
 a=[x for x in trip if x['case']==s['case'] and x['metric']==s['metric']]
 assert len(a)==int(s['n'])
 for col in ('jit','always','select','jit_minus_select','always_minus_select','jit_minus_always'):
  assert abs(median(float(r[col]) for r in a)-float(s[col]))<0.0011,(s['case'],s['metric'],col)
print('P4: 54 runs, 18 matched triplets; all published summary medians recomputed.')
