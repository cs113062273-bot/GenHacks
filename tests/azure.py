"""Adapt Azure Functions Invocation Trace 2021 (Microsoft, CC BY 4.0). See docs/evaluation.md."""
import csv, math, json, sys
from pathlib import Path
starts=[43200*i for i in range(28)]
schedules=[[] for _ in starts]
with Path(sys.argv[1]).open(encoding='utf-8-sig') as f:
    reader=csv.DictReader(f)
    for r in reader:
        arrival=float(r['end_timestamp'])-float(r['duration'])
        halfday=math.floor(arrival/43200)
        if 0<=halfday<len(starts):
            offset=arrival-starts[halfday]
            if offset<480:
                schedules[halfday].append(math.floor(offset*50))
for s in schedules:
    s.sort()
    assert 0<len(s)<=4500
print(reader.line_num-1, [len(a) for a in schedules])
Path('docs/azure-windows.json').write_text(json.dumps(schedules)+'\n')
