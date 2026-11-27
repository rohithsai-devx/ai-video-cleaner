import json,sys,re,yaml,glob,os
E=str(__import__("pathlib").Path(__file__).resolve().parents[1])
def ctx(text,t,n=60):
    i=text.casefold().find(t); return None if i<0 else text[max(0,i-n):i+n].replace('\n',' ')
cases=sys.argv[1:] or [os.path.basename(p) for p in sorted(glob.glob(E+'/renders/*'))]
for c in cases:
    case=yaml.safe_load(open(f'{E}/cases/{c}/case.yaml'))
    r=json.load(open(f'{E}/renders/{c}/result.json')); s=r['state']
    words=' '.join(w['w'] for w in s['pre']['words'])
    script=' '.join(b['text'] for b in (s['script'] or {}).get('blocks',[]))
    kt=(s.get('transcript_ctx') or {}).get('key_terms',[])
    print('=='*5,c); print(' intent:',case['intent']); print(' must_say:',case['must_say'],' key_terms:',kt)
    for t in case['must_say']:
        print(f'  [{t}] source:',ctx(words,t)); print(f'  [{t}] script:',ctx(script,t))
    for ch in s.get('checks',[]):
        if not ch.get('passed'): print('  FAILED CHECK',json.dumps(ch)[:400])
