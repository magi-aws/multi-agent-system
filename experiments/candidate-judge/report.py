"""Render only local evidence. Escape model text, including embedded Terraform."""
from collections import Counter, defaultdict
from html import escape
import json
from statistics import median
from analyse import read
from calls import OUT


def summary(c, n):
    p = c['reward']['parts']
    if not p['valid']:
        return '— · loại · '+p['error']
    cost = p['cost']
    price = f"{cost['total']:.4f}" if cost['complete'] else 'thiếu giá'
    return f"{price} · {p['hits']}/{n} · "+('Cờ: '+', '.join(p['fatal']) if p['fatal'] else 'không lỗi chặn')


def reliability():
    answers = defaultdict(list)
    for f in sorted(OUT.glob('pair-*-??.json')):
        for item in json.loads(f.read_text())['result']['pairs']:
            answers[item['id']].append(item['better'])
    counts = defaultdict(Counter)
    path = OUT/'pair-code.json'
    if path.exists():
        for pair in json.loads(path.read_text()):
            if 'code' not in pair:
                continue
            kind = pair['kind']
            a = answers[pair['id']]
            target = 'equal' if kind=='control' else pair['original']
            counts[kind].update(n=1, invalid=int(not pair['valid']), code=int(pair['code']),
                judge=a.count(target), both=int(a==[target,target]), flips=int(len(set(a))>1))
    return counts


def render():
    traces = read('traces.jsonl')
    sections = []
    rows = ['| Yêu cầu | A | B | C | Nhất / nhì |','|---|---|---|---|---|']
    timing = []
    for t in traces:
        key,s,pick = t['key'],t['spec'],t['pick']
        winner = pick['winner'] or '—'
        runner = pick['runner_up'] or '—'
        cards, cells = [], []
        for c in t['candidates']:
            label = c['id']
            value = summary(c,len(s['must']))
            p = c['reward']['parts']
            timing.append(json.loads((OUT/('gate-'+c['gate_id']+'.json')).read_text())['seconds'])
            cells.append(c['author']+' '+value)
            reviews = [next(r for r in v['reviews'] if r['id']==label) for v in t['verdicts']]
            details = ''.join('<details><summary>'+name+'</summary><pre>'+escape(
                x if isinstance(x,str) else json.dumps(x,ensure_ascii=False,indent=2))+'</pre></details>'
                for name,x in [('Yêu cầu và chi phí',p.get('met',{}).__str__()+'\n'+json.dumps(p.get('cost',{}),ensure_ascii=False,indent=2)),
                               ('Checkov',p['checkov']),('Hai lượt chấm',reviews),('Terraform',c['terraform'])])
            cards.append(f"""<article class="{'win' if label==winner else ''}">
            <small>{label} / {c['author']} · {p['plan']}</small><h3>{escape(c['architecture'])}</h3>
            <b>{escape(value)}</b><p>{escape(c.get('response',''))}</p><p>{escape(reviews[0]['reason_vi'])}</p>{details}</article>""")
        rows.append('| '+' | '.join([key,*cells,winner+' / '+runner])+' |')
        sections.append(f"""<section id="{key}"><small>{key} · ngân sách {s['max_usd_month']} USD/tháng</small>
          <h2>{escape(s['request'])}</h2><p>{escape(pick['reason'])} {escape(pick['tradeoff'])}</p>
          <div>{''.join(cards)}</div></section>""")
    nav = ''.join(f'<a href="#{t["key"]}">{t["key"]}</a>' for t in traces)
    (OUT/'compare.html').write_text('''<!doctype html><html lang="vi"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1"><title>MAGI · J1</title>
    <style>body{font:16px/1.5 system-ui;background:#f3f6fa;color:#172946;margin:auto;max-width:1240px;padding:3vw}
    h1,h2,h3{line-height:1.25}small,b,a{color:#075b63}a{display:inline-block;margin:0 1em .4em 0}
    div{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr));gap:16px}
    article{background:white;padding:20px;border:1px solid #ccd7e2;border-radius:14px;overflow-wrap:anywhere}
    .win{border:2px solid #00826a;background:#effff9}section{padding:30px 0;border-bottom:1px solid #ccd7e2}
    summary{cursor:pointer;padding:8px 0;border-top:1px solid #dfe7ef}pre{white-space:pre-wrap;overflow-wrap:anywhere}
    </style><h1>MAGI / So sánh phương án AWS</h1>
    <p>USD/tháng · yêu cầu đạt · lỗi chặn. Viền xanh đánh dấu phương án thắng. Chỉ đánh giá, không huấn luyện.</p>'''
    +nav+''.join(sections)+'</html>')
    calls=read('calls.jsonl')
    tokens=Counter()
    for c in calls:
        tokens.update(c['tokens'] or {})
    print('\n'.join(rows))
    print('Median',median(timing),'mean',sum(timing)/len(timing))
    print(len(calls),Counter(c['status'] for c in calls),tokens)
    print('flips',sum(t['pick']['flip'] for t in traces))
    print('flags',Counter(f['cause'] for f in read('flags.jsonl')))
    for kind,c in reliability().items():
        print(kind,dict(c))


if __name__=='__main__':
    render()
