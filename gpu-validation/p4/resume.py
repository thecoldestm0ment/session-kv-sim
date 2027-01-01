import subprocess,sys,time,json
from pathlib import Path
p=Path(__file__).resolve().parent
cases=['wide_hit','tight_wrong','tight_hit','wide_wrong','tight_overlap','wide_smallhit']
arms=['jit','always','select'];begin=time.monotonic();idx=0
for seed in [0,1,2]:
 for i in range(6):
  case=cases[(i+2*seed)%6];order=(i+seed)%3
  for j in range(3):
   arm=arms[(j+order)%3];idx+=1
   if time.monotonic()-begin>65*60:print('BUDGET STOP',flush=True);sys.exit(6)
   print('BEGIN',seed,case,arm,time.time(),flush=True)
   prog='run_fixture2.sh' if case=='tight_overlap' else 'run.sh'
   group='main2' if case=='tight_overlap' else 'main'
   d=p/'runs'/f'{group}_s{seed}_{case}_{arm}'
   if (d/'result.json').exists():continue
   if d.exists():raise RuntimeError('preserve existing run '+str(d))
   with (p/'driver.log').open('a') as out:
    z=subprocess.run(['bash',str(p/prog),arm,str(seed),case,str(10+idx),group],stdout=out,stderr=subprocess.STDOUT)
   print('DONE',seed,case,arm,z.returncode,time.time(),flush=True)
   if z.returncode!=0:
    print('STOP inspect failed run',d,flush=True);sys.exit(7)
