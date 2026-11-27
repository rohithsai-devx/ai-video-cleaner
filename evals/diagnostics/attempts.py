import json,sys
d=json.load(open(f"{__import__("pathlib").Path(__file__).resolve().parents[1]}/renders/{sys.argv[1]}/result.json"))
s=d['state']; print('nodes', d['nodes']); print('stage',s['stage'],'flags',s['flags'],'fix_scope',s.get('fix_scope'))
for node,atts in s['attempts_log'].items():
  for a in atts:
    print(f" {node} n={a['n']} score={a['score']} p={a['p_yes']}")
    for i in a['issues']:
      print('    -', i['issue_id'][:40], '|', i['where'], '|', i['problem'][:110], '| FIX:', (i.get('fix') or '')[:120])
print('clip_seconds', s['clip_seconds'])
for c in s['checks']:
  if not c['passed']: 
    print('FAILED', c['name'], c['target']); [print('   ', i['where'], i['problem'][:100], '|', i.get('fix','')[:120]) for i in c['issues']]
