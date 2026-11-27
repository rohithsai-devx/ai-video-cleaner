import json, sys, yaml
from pathlib import Path
E = Path(str(__import__("pathlib").Path(__file__).resolve().parents[1]))
CASES = {
 'capcut-CapCut_A_Task_2_8_26_25_11_55-930':'go',
 'gimp-GIMP_B_Task_2_8_29_2025_20_12_04-2280':'go',
 'photoshop-Photoshop_A_Task_2_9_3_25_6_04-1350':'go',
 'powerpoint-PowerPoint_B_Task_2_8_26_2025_16_36_41-2250':'go',
 'excel-Excel_B_Task_1_8_30_25_3_54-840':'go',
 'figma-Figma_A_Task_1_8_23_2025_12_16_27-1260':'keep',
}
ov = lambda a,b: max(0.0, min(a[1],b[1])-max(a[0],b[0]))
for cid, kind in CASES.items():
    case = yaml.safe_load(open(E/'cases'/cid/'case.yaml'))
    r = json.load(open(E/'renders'/cid/'result.json'))
    s = r['state']; pre = s['pre']; fps = pre['fps']
    pieces = [(tuple(p['src']), u['block_id']) for u in r['units'] for p in u['pieces']]
    segs = {g['seg_id']: g for g in pre['segments']}
    ctx = {c['seg_id']: c for c in s['seg_contexts']}
    print('='*100); print(cid, kind, 'dur', pre['duration'], 'notes:', case.get('notes'))
    spans = case['must_go'] if kind=='go' else case['must_keep']
    for sp in spans:
        tot = sum(ov(p, sp) for p,_ in pieces)
        red = (any(ov(p,sp) > 1/fps for p,_ in pieces)) if kind=='go' else tot < min(0.5,(sp[1]-sp[0])/2)
        print(f'SPAN {sp} overlap={tot:.2f} RED={red}')
        for p,b in pieces:
            if ov(p,sp)>0: print('   piece', p, b)
        for g in pre['segments']:
            if ov((g['start'],g['end']), sp)>0 or (kind=='keep' and g['end']>=sp[0]-1):
                c = ctx.get(g['seg_id'], {})
                print(f"   seg {g['seg_id']} [{g['start']},{g['end']}] active={g['active']} label={c.get('label')!r} by={c.get('by')} idle={c.get('idle')} cut={c.get('cuttable')} min={c.get('min_dur')} max={c.get('max_dur')} spd={c.get('max_speed')} mk={c.get('must_keep')}")
                print('       actions:', (c.get('actions') or [])[:6], 'events:', json.dumps(c.get('events'))[:200])
        for e in s['edit_plan']['entries']:
            if ov(tuple(e['src']), sp)>0 or any(ov((g['start'],g['end']),sp)>0 and g['seg_id']==e['seg_id'] for g in pre['segments']):
                print('   EDIT', e['seg_id'], e['src'], e['action'], e['speed'], '|', e['reasoning'])
        w = [x['w'] for x in pre['words'] if ov((x['start'],x['end']+0.001), sp)>0]
        print('   words in span:', ' '.join(w)[:300])
