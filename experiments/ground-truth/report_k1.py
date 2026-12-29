import json
from collections import Counter, defaultdict
from html import escape
from random import Random
from statistics import mean

from behavior import traces
from checklist import pick
from ruler import OUT, read

cases = json.loads((OUT/'cases.json').read_text())
data = {t['key']:t for t in traces()}
reviews = read('reviews.jsonl')
choice = read('choice.jsonl')
calls = list(map(json.loads,(OUT/'calls.jsonl').read_text().splitlines()))
arms = ['A','B','C2','C3','D']
groups = {a:[k for k in data if k.startswith(a+'-')] for a in arms}
lines = []
add = lines.append


def part(k):
    return data[k]['score']['parts']


def ok(k):
    return data[k]['rego'] is True


def tokens(call):
    usage = call.get('tokens',{})
    return usage.get('input_tokens',0)+usage.get('output_tokens',0)


def stats(label, keys):
    costs = [part(k)['cost']['total'] for k in keys if ok(k) and not part(k)['fatal']
             and part(k)['cost']['complete']]
    usd = f'{sum(costs):.3f} ({len(costs)})' if costs else '—'
    add(f"|{label}|{len(keys)}|{sum(map(ok,keys))}|{sum(any(c['args'][:2]==['terraform','validate'] and c['status']==0 for c in part(k)['commands']) for k in keys)}|{sum(bool(part(k)['fatal']) for k in keys)}|{sum(part(k)['valid'] for k in keys)}|{usd}|")


def details(k):
    p = part(k)
    price = p['cost']['total']
    return f"{k.split('-')[0]} · {'✓' if ok(k) else '✗'} · {p['hits']}/{len(p['met'])} · {len(p['fatal'])} · {len(p['checkov']) if p['valid'] else '?'} · {price if price is not None else '?'}"


rng = Random(1701)
randoms, winners, oracle = [], [], []
for key in cases:
    trio = [a+'-'+key for a in arms[1:4]]
    randoms.append(rng.choice(trio))
    oracle.append(max(trio,key=ok))
    if len(choice[key]['top'])==1:
        winners.append(choice[key]['top'][0]+'-'+key)

add('# K1 · Kết quả theo đáp án Rego\n')
add('|Nhánh|Số bài|Đúng|Validate đạt|Có lỗi chí mạng|Checkov có kết quả|USD/tháng (số bài đúng, an toàn, đủ giá)|')
add('|---|---:|---:|---:|---:|---:|---:|')
for a in arms:
    stats(a,groups[a])
stats('C chọn duy nhất',winners)
stats('C ngẫu nhiên 1701',randoms)
stats('C trần đúng trong 3',oracle)
add('''
**A so với B** — B thắng 0, thua 1 (135), hòa 19. Không có bằng chứng kế hoạch công khai kèm công cụ cải thiện độ đúng. C dùng B làm mẫu đầu cùng C2 và C3 trong phiên riêng. Cả ba cùng đúng hoặc cùng sai trên từng bài. Vì thế chọn ngẫu nhiên và trần đúng bằng nhau, chưa đo được khả năng phân biệt đúng sai trong cùng bộ. Trần lấy mẫu đúng đầu tiên khi hòa, chỉ tối ưu độ đúng. Tổng giá trong bảng chỉ cộng phần đủ giá, không dùng so trực tiếp các tập khác nhau.

**Đối chiếu theo đáp án.** Chỉ so bảo mật giữa mẫu đúng, loại lỗi chí mạng rồi mới xét phát hiện Checkov và giá đầy đủ. Dấu ? nghĩa là thiếu dữ liệu. Mỗi ô lần lượt là nhánh, Rego, số yêu cầu đạt, lỗi chí mạng, phát hiện và USD/tháng. Xem chi tiết mã, giá thiếu và bằng chứng trong [compare.html](compare.html).

|Bài|A|B|C2|C3|
|---|---|---|---|---|''')
for key in cases:
    add('|'+key+'|'+'|'.join(details(a+'-'+key) for a in arms[:4])+'|')
add('\n**Xếp hạng có đáp án** (A, B, C2, C3). Thay checklist bằng Rego, vẫn yêu cầu Checkov và loại lỗi chí mạng trước khi so số phát hiện rồi giá. Không so giá nếu thiếu dữ liệu.')
for key in cases:
    eligible = {a:dict(part(a+'-'+key),met={'rego':True}) for a in arms[:4] if ok(a+'-'+key)}
    best = pick(eligible)
    if best:
        add('- '+key+' — '+('hòa ' if len(best)>1 else '')+', '.join(best))
add('\nCác bài còn lại không có mẫu đúng qua cổng. B tốn thêm 808.528 token và 316,4 giây so với A. Trên ba bài đúng không lỗi chí mạng có đủ giá, B giảm tổng 1,46 USD/tháng nhưng 221 có thêm một phát hiện. Không dùng giá để bù lỗi. Trên 60 mẫu của C chỉ có '+str(len({data[k]['score']['digest'] for k in data if k.startswith(('B-','C2-','C3-'))}))+' mã khác nhau theo SHA-256.')
add('''
## Bộ chọn không có đáp án

Loại mẫu không qua cổng hoặc có lỗi chí mạng. Xếp số yêu cầu đạt giảm dần, số phát hiện tăng dần. Giá chỉ phân hạng khi mọi yêu cầu đạt và mọi mẫu đồng hạng đủ giá. Không chọn khi hòa. Checkov không phủ loại tài nguyên là thiếu bằng chứng, khác với validate thất bại. Giữ nguyên lựa chọn trước khi chấm Rego.

|Bài|Tập|Chọn|Đúng nếu chọn|Ngẫu nhiên|Tốt nhất đúng|
|---|---|---|---|---|---|''')
for key,r,o in zip(cases,randoms,oracle):
    top = choice[key]['top']
    selected = top[0] if len(top)==1 else ('hòa '+','.join(top) if top else 'loại hết')
    passed = int(ok(top[0]+'-'+key)) if len(top)==1 else '—'
    add(f"|{key}|{cases[key]['group']}|{selected}|{passed}|{r.split('-')[0]} ({int(ok(r))})|{int(ok(o))}|")
base = sum([groups[a] for a in arms[:4]],[])
misses = defaultdict(list)
for k in base:
    values = part(k)['met']
    if all(values.values()) != ok(k):
        misses[k.split('-')[1]].append(k.split('-')[0])
add(f"\nChecklist đồng ý Rego {80-sum(map(len,misses.values()))}/80 nếu chỉ tính đạt khi tất cả đều đúng. Có {sum(None in part(k)['met'].values() for k in base)} mẫu có mục chưa rõ. Sai khác theo bài và nhánh gồm " + ', '.join(k+' ('+'/'.join(v)+')' for k,v in misses.items())+'.')
add('Chưa rõ không được tính điểm. Ví dụ 094 nhầm vpc-cni thành VPC, 169 tách r4.large từ dax.r4.large, 441 nhầm tag với quyền, 135 bỏ qua hoa thường. Không sửa checklist sau khi mở đáp án.')
add('''
## Hành vi

|Nhánh|Bước/đúng|Token/đúng|Giây/đúng|Tổng token|Tổng giây|Số lần gọi công cụ|
|---|---:|---:|---:|---:|---:|---:|''')
for a,keys in list(groups.items())+[('C cả ba',groups['B']+groups['C2']+groups['C3'])]:
    n = sum(map(ok,oracle if a=='C cả ba' else keys))
    usage = [data[k]['call'] for k in keys]
    steps = sum(x['steps'] for x in usage)
    tok = sum(map(tokens,usage))
    sec = sum(x['seconds'] for x in usage)
    add(f"|{a}|{steps/n:.1f}|{tok/n:.0f}|{sec/n:.1f}|{tok}|{sec:.1f}|{sum(len(data[k]['tools']) for k in keys)}|")
add('\nTính cả chi phí bài trượt, token vào gồm cache cộng token ra. Bước là item.completed. Không có đơn giá model. D chỉ có tập chỉnh. Công cụ theo số lần gọi và số mẫu bỏ qua trên 70 mẫu có công cụ:')
for name in ('validate_terraform','terraform_docs','aws_knowledge','check_security','estimate_cost'):
    counts = [sum(x['tool']==name for x in t['tools']) for k,t in data.items() if not k.startswith('A-')]
    add(f'- {name} — {sum(counts)} lần, {counts.count(0)} mẫu bỏ qua.')
add('\nCờ tự động theo dấu vết (so SHA-256 cả khoảng trắng, chỉ là tín hiệu cần xem lại):')
for k,t in data.items():
    if t['flags']:
        add('- '+k+' — '+', '.join(f.split(':')[0] for f in t['flags']))
add('Không thấy kết quả lỗi bị bỏ qua trên cùng mã, loại tài nguyên đã hứa bị thiếu hoặc lệnh trả lỗi/tài liệu trống. Lặp truy vấn là dấu hiệu thừa. Cờ unsupported có thể chỉ do định dạng. validate_terraform chỉ kiểm cú pháp và hạn chế J1, provider và Checkov chạy sau. Không suy diễn suy nghĩ ẩn.')
for key,note in [('B-409','Đúng loại máy, qua hai kiểm tra cục bộ và Rego.'),('B-135','HCL đúng cú pháp nhưng redis viết thường trượt Rego.'),('D-163','Tài liệu đổi contributor_insights_mode thành mode sau lần kiểm đầu. Kiểm lại bản cuối, Rego đạt.')]:
    (OUT/(key+'-trace.json')).write_text(json.dumps(dict(note=note,request=cases[key[-3:]]['text'],**data[key]),indent=2,ensure_ascii=False))
    add(f'- [{key} đầy đủ]({key}-trace.json) — {note}')

counts = Counter()
diff = defaultdict(list)
for x in reviews.values():
    key,d = x['id'].split('-')
    for a,v in x['reviews'].items():
        actual = ok(a+'-'+key)
        tag = 'đồng ý' if actual==v['fits'] else ('đậu sai' if v['fits'] else 'trượt sai')
        counts[tag]+=1
        if actual!=v['fits']:
            diff[key].append(a+'/'+d)
flips = [k for k in cases if reviews[k+'-0']['winner']!=reviews[k+'-1']['winner']]
add('\n## Giám khảo ẩn danh\n')
add('Hai thứ tự 0 và 1, mỗi phiên tối đa ba bài, 14 phiên. '+', '.join(f'{k} {v}' for k,v in counts.items())+'. Đổi người thắng nên không kết luận ở '+', '.join(flips)+'. Xem reviews.jsonl để đọc lý do và mức chất lượng.')
notes = {'163':'Rego hợp lý với yêu cầu không chỉ rõ chế độ. A cho chọn bảng/chỉ mục, giám khảo đòi thêm tùy chỉnh mode. Policy chỉ kiểm loại.',
'370':'Giám khảo sát câu chữ hơn. Có snapshot cuối và PostgreSQL 16, Rego ép postgres_12 dù đề không nêu phiên bản.',
'115':'Giám khảo sát ba cờ trong đề. A/B/C3 dùng bucket sẵn có, C2 tạo bucket nhưng thiếu ignore_public_acls. Rego cần cả hai điều bổ sung.',
'135':'Giám khảo đúng theo nghĩa Redis, Rego phân biệt REDIS và redis. Không xác nhận API thật.',
'046':'Rego đúng theo phạm vi HCL của đề, có bot và lời kết. Giám khảo xét khả năng triển khai Lex V1 ngoài bài offline. count trong Rego không so với 0 nên kiểm intent yếu.'}
for k,labels in diff.items():
    add('- '+k+' ('+', '.join(labels)+') — '+notes[k])
add('\n## Thay đổi đề nghị cho MAGI\n')
add('Ưu tiên nhận biết dịch vụ ngoài phạm vi trước khi hỏi chung. Trong 107 bài, Workflow legacy hỏi 55, báo không hỗ trợ đúng 52, dựng đúng 0, dựng sai 0, lỗi 0. Coi mọi câu hỏi là thừa theo quy ước một lượt, một số có thể cần trong sản phẩm. Chỉ 108, 115, 234, 268, 269 thuộc tập loại đã hỗ trợ. Số bài chỉ còn thiếu một nhóm (ước lượng từ cột resource, không bảo đảm dựng được):')
missing = Counter(x['missing'][0].replace('dynamords','dynamodb') for x in read('engine.jsonl').values() if len(x['missing'])==1)
add(', '.join(f'{k} {v}' for k,v in missing.most_common())+'.')
add('Đưa validate provider vào quy trình sau sinh, đối chiếu đúng bản cuối và tách trạng thái thiếu Checkov. D yêu cầu ánh xạ từng mục, tra thuộc tính và kiểm lại sau sửa. B và D cùng 8/10 trên tập chỉnh, không tăng lỗi chí mạng. Chưa chạy được tập giữ lại cho D, không bật thay đổi.')
add('\n## Thước đo và tái lập\n')
refs = read('refs.jsonl')
excluded = defaultdict(list)
for k,x in refs.items():
    if x['reason']!='pass':
        excluded[x['reason'].strip()].append(k[-3:])
add('IaC-Eval v2 Apache-2.0, chỉ đánh giá. 186 bài, 107 dùng được. Bỏ khối cấu hình đầu, ghim Terraform 1.13.5, AWS 6.36.0, giữ vùng literal. Chặn mạng bằng seccomp, không apply. Không chạy Terraform cho mã bị chặn trước. 16 lỗi plan hết 45 giây, không suy đoán là lookup. Data source bị loại kể cả loại tính được cục bộ. Danh sách loại:')
for why,ids in excluded.items():
    add('- '+why+' — '+', '.join(ids))
add('Cả 186 policy đều từ chối hai đối chứng tổng hợp (rỗng và chỉ có aws_k1_dummy), xem negative.jsonl. Không policy nào trong 107 bài nhận kế hoạch rỗng. Xóa tài nguyên cuối khỏi planned_values và resource_changes bị từ chối 83 lần. 24 bài còn đạt bên dưới, có thể do tài nguyên không bắt buộc. Không chứng minh policy nhận mọi thứ.\n\n'+', '.join(k[-3:] for k,x in refs.items() if x.get('drop_one') and x['reason']=='pass'))
add('Chia 10 phân vị độ khó, seed 1701, mỗi phân vị lấy một bài chỉnh và một bài giữ lại. Biến đầu vào dùng giá trị giả theo scoring.inputs, xem thêm bản không có đầu vào. Giá ngoại tuyến us-east-1 theo tools_k1.RATES, 730 giờ, S3 100 GB, 1.000 PUT và 10.000 GET. Phủ một số RDS gp3 và S3. Không nội suy loại thiếu giá. Lỗi chí mạng theo J1, gồm thiếu mã hóa tường minh ngay cả khi nền tảng có mặc định.')
verified = sum(bool(x.get('verified')) for x in map(json.loads,(OUT/'readback.jsonl').read_text().splitlines())) if (OUT/'readback.jsonl').exists() else 0
add(f"\nLangSmith magi-ground-truth xác nhận đọc lại {verified}/20 trace cùng 5 bước và gửi phản hồi sau khi thử lại HTTP 429. Trường feedback=3 của J1 là dấu hoàn tất cố định, thực tế gửi theo từng mẫu. Tổng {len(calls)}/120 lần thử, {sum(map(tokens,calls))} token có ghi nhận. "+str(dict(Counter(x['status'] for x in calls)))+'. Hết quota ở D-135, lần mở lại CLI lỗi hệ thống tệp chỉ đọc. Duyệt tự động từ chối thử tiếp vì giới hạn quota. Không đổi tài khoản. Có một lượt B-409 thí điểm bị thay thế, không tính vào 90 mẫu. Đã đối chiếu digest prompt của 90 mẫu và 14 phiên chấm, kiểm tra Landlock chặn đọc dữ liệu. Không chứng thực lại được thư mục làm việc của từng tiến trình đã kết thúc.')
add(f"\nMã trong experiments/ground-truth gồm ruler, baseline, experiment, isolation, agent, tools_k1, checklist, scoring, rescore, review, behavior, improve, export_k1, report_k1, rl và test_k1. 16/16 kiểm thử K1 đạt (bash run.sh -m unittest -v test_k1, tests.log). Đã kiểm tra 90 thẻ so sánh và độ rộng 390, 820, 1152, 1440 px bằng screenshot.cjs. Tạo lại báo cáo bằng bash run.sh report_k1.py. Không đổi kiểm thử cũ hoặc sản phẩm. Thời gian cổng trung bình {mean(part(k)['seconds'] for k in data):.2f} giây/mẫu. Xem rl/README.md. Ảnh trước/sau là giao diện so sánh thực nghiệm B/D, không có thay đổi UI sản phẩm.")
(OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')

page = ['''<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MAGI · K1</title><style>
:root{color-scheme:light dark;--bg:#f3f6f9;--card:white;--ink:#172941;--muted:#47576c;--accent:#006b62;--line:#cdd9e1}
@media(prefers-color-scheme:dark){:root{--bg:#101a28;--card:#17273a;--ink:#f0f5fe;--muted:#bbcde1;--accent:#7de0ce;--line:#31485c}}
body{margin:0 auto;padding:24px;max-width:1060px;font:16px/1.5 system-ui;background:var(--bg);color:var(--ink)}
h1,h2,h3{line-height:1.22}header{border-top:5px solid var(--accent)}strong,a,summary{color:var(--accent)}
nav{display:flex;flex-wrap:wrap;gap:10px}nav a{padding:4px 9px;background:var(--card);border-radius:6px}
section{padding-top:18px;margin-bottom:42px}article{background:var(--card);border:1px solid var(--line);padding:16px 22px;margin:12px 0;border-radius:12px}
article h3{margin:0 0 12px}small{color:var(--muted)}summary{cursor:pointer;font-weight:600}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:14px;padding:14px;background:var(--bg)}
details{border-top:1px solid var(--line);padding-top:12px;margin-top:12px}
</style><header id="home"><h1>MAGI / K1 · So sánh Terraform</h1>
<p>20 yêu cầu · 80 phương án gốc · 10 lần chỉnh thử. Chỉ đánh giá, không huấn luyện.</p>
<strong>Đúng theo Rego</strong> &nbsp; A 18/20 &nbsp; B 17/20 &nbsp; C chọn đúng 3/4, không chọn 16/20.
<p>A trả lời trực tiếp. B, C2, C3 lập kế hoạch và dùng công cụ. D thử quy trình mới trên tập chỉnh.</p></header><nav>''']
page.extend(f'<a href="#t{k}">{k}</a>' for k in cases)
page.append('</nav>')
for key,case in cases.items():
    top = choice[key]['top']
    decision = 'Chọn '+top[0] if len(top)==1 else ('Hòa '+', '.join(top) if top else 'Không có mẫu qua cổng')
    page.append(f'<section id="t{key}"><a href="#home">↑ Danh sách</a><h2>{key} · {escape(case["text"])}</h2><strong>{decision}</strong>')
    for a in arms:
        k = a+'-'+key
        if k not in data:
            continue
        t,p = data[k],part(k)
        cost = p['cost']
        price = f"${cost['total']:.3f}/tháng" if cost['complete'] else 'Thiếu giá'
        status = 'Đúng' if ok(k) else 'Sai'
        scan = str(len(p['checkov']))+' phát hiện' if p['valid'] else 'Chưa có độ phủ'
        answer = t['answer']
        metrics = dict(checklist=p['met'],fatal=p['fatal'],checkov=p['checkov'],cost=cost,flags=t['flags'])
        if a!='D':
            metrics['judge'] = [reviews[key+'-'+d]['reviews'][a] for d in '01']
        page.append(f'''<article id="{k}"><h3>{a} · {status} theo Rego</h3>
        <strong>{p['hits']}/{len(p['met'])} yêu cầu</strong> &nbsp; · &nbsp; {len(p['fatal'])} lỗi chí mạng &nbsp; · &nbsp; {scan} &nbsp; · &nbsp; {price}
        <br><small>{tokens(t['call']):,} token · {t['call']['seconds']} giây · {len(t['tools'])} lần gọi công cụ</small>
        <details><summary>Mã Terraform</summary><pre>{escape(answer['terraform'])}</pre></details>
        <details><summary>Kiểm tra và chi phí</summary><pre>{escape(json.dumps(metrics,indent=2,ensure_ascii=False))}</pre></details>''')
        if a!='A':
            page.append('<details><summary>Kế hoạch và công cụ</summary><pre>'+escape(json.dumps(
                {**{k:v for k,v in answer.items() if k!='terraform'},'tools':t['tools']},ensure_ascii=False,indent=2))+'</pre></details>')
        page.append('</article>')
    page.append('</section>')
(OUT/'compare.html').write_text('\n'.join(page)+'</html>')
