# Đánh giá Requirements Understanding trên IaCGen

Ngày chạy: **18/12/2026 UTC**. Theo phạm vi cập nhật trong phiên làm việc,
vòng này tập trung vào dataset IaCGen và bước trích xuất yêu cầu. Chưa đánh giá
sinh IaC, `terraform validate`, Checkov/Trivy hay triển khai LocalStack.

## Kết quả chính

Trên **20 ca validation × 3 lần lặp**, cấu hình **DeepSeek Flash + chỉ dẫn ánh
xạ field + năm ví dụ cố định** (`fewshot_format`) đạt F1 **0,9671 ± 0,0000**.
Đối chứng zero-shot cùng schema đạt **0,6428 ± 0,0163**: tăng **0,3244 F1**.
JSON hợp lệ ở 60/60 lượt; 42/60 lượt khớp toàn bộ **field được chấm** và có
evidence đúng vị trí. Điều này không có nghĩa 96,7% kiến trúc hoàn chỉnh.

Chỉ dẫn ánh xạ không kèm ví dụ đã đạt 0,9441; thêm few-shot nâng lên 0,9671.
Pro với cùng prompt đạt 0,9105 và có 3/60 lượt vi phạm schema. Vì vậy chọn
Flash `fewshot_format` cho **cấu hình benchmark**. Chưa bật nó trong app
LangGraph hoặc engine production, chưa thay contract downstream.

![F1 trên validation](figures/2026-12-18-iacgen-v1/iacgen-validation-v1.png)

Nguồn số liệu: [evidence JSON](figures/2026-12-18-iacgen-v1/evidence.json),
[CSV đầy đủ các metric, mean và std](figures/2026-12-18-iacgen-v1/metrics.csv).
Mọi entry ghi đường dẫn raw và SHA-256; số liệu synthetic trước đây không được
trộn vào bảng IaCGen này.

## Dataset và giao thức

Nguồn là [IaCGen](https://github.com/Tianyi2/IaCGen), revision
`f2c609a104e4d2d81fd55c8a81d3510dfd5a65fb`. Giữ nguyên prompt yêu cầu
**CloudFormation**, không chuyển thành Terraform. CSV nguồn tải lại khớp SHA-256
`132b2d55021eb30c907b7c2edd2099a8557fca627b8c2f55c2a3916a6c286cea`;
giữ license Apache-2.0 cùng dữ liệu.

Chọn **30 trong 153 ca**: sáu ca đầu theo thứ tự upstream ở mỗi difficulty 1–5.
Mười ca đầu, hai ca/mức, dùng screening và chỉnh prompt. Hai mươi ca còn lại,
bốn ca/mức, dùng validation. Đây là lựa chọn xác định, không phải mẫu ngẫu nhiên
đại diện toàn bộ IaCGen. Danh sách, quy tắc lựa chọn và hash được đóng băng trong
[experiment-plan.json](../../eval/requirements/iacgen-native-v1/experiment-plan.json).
Không sửa prompt sau khi bắt đầu chạy bốn cấu hình full; validation được dùng
chọn cấu hình nên **không phải tập test độc lập sau lựa chọn**.

Gold được gắn nhãn thủ công từ user prompt, chỉ bao phủ scope công bố:
services, region, instance type/count, CIDRs, versioning, database engine,
một số security/HA/DR/budget và `constraints.output_format`. Model chỉ nhận
prompt/history, schema và chỉ dẫn/ví dụ; không nhận ID, difficulty, gold hay
template/resource list tham chiếu. Các service còn mơ hồ được khai báo optional.
Xem [dataset và quy ước](../../eval/requirements/iacgen-native-v1/README.md).

Các field AWS đặc thù chưa gắn nhãn không được tự coi là đúng hoặc sai. IaCGen
không có gold hội thoại về clarification, conflict và assumptions; các metric
này là **N/A**, không suy ra từ việc model hỏi ít. Vì vậy dataset này chưa đo
đủ khả năng tiếp nhận yêu cầu mơ hồ hoặc xử lý nhiều lượt hội thoại trong app.

Mỗi cấu hình/case chạy ba lần độc lập, không dùng một response nhân ba. Cloud
dùng `temperature=0`, `max_tokens=1024`, thinking tắt, JSON-object mode và kiểm
schema sau sinh. Đây không phải decoder ràng buộc từng token theo JSON Schema.
Self-consistency lấy ba mẫu ở temperature 0,7 rồi vote. Cache chỉ dùng lại đúng
trial khi resume; kiểm chứng full ghi nhận 90 fresh calls/cấu hình.

## Metric và cách đọc

- **P/R/F1:** so từng field đã khai báo scope với gold. Tính mỗi case, lấy macro
  trung bình trong mỗi replicate, rồi báo mean ± sample SD của ba replicate.
  `±0` chỉ là không thấy biến động điểm ở ba lần này, không phải khoảng tin cậy.
- **Schema:** output đúng canonical contract. Output lỗi schema nhận F1 bằng 0;
  không tự sửa completion sau khi xem gold.
- **Evidence:** tỷ lệ field đúng có trích dẫn nguyên văn tồn tại trong user text.
  Có quote không tự chứng minh diễn giải ngữ nghĩa đúng.
- **Field không khớp gold:** trong output hợp lệ, tỷ lệ field được chấm nhưng
  sai/không có trong gold. Raw gọi là `hallucinated_assumption_rate`; ở đây cần
  đọc theo scope, vì alias hoặc quy ước gắn nhãn cũng có thể gây mismatch.
  Không gọi toàn bộ tỷ lệ này là hallucination kiến trúc.
- **Khớp toàn bộ scope:** `passed`, đòi F1 và evidence bằng 1. Không phải toàn bộ
  kiến trúc, điểm native DPIaC-Eval hay downstream success.

## Bốn cấu hình full — kết quả validation chính

Mỗi dòng là 20 ca × 3 lần = 60 lượt. Các tỷ lệ dưới đây nằm trong [0,1].

| Model / phương pháp | Precision | Recall | F1 | Schema | Evidence | Field không khớp gold | Khớp toàn bộ scope |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Flash / structured zero-shot | 0,7521 ± 0,0333 | 0,5840 ± 0,0072 | 0,6428 ± 0,0163 | 1,0000 ± 0 | 1,0000 ± 0 | 0,2479 ± 0,0333 | 0,0167 ± 0,0289 |
| Flash / chỉ dẫn mapping | 0,9442 ± 0,0054 | 0,9511 ± 0 | 0,9441 ± 0,0026 | 1,0000 ± 0 | 0,9967 ± 0,0058 | 0,0558 ± 0,0054 | 0,5833 ± 0,0289 |
| **Flash / mapping + few-shot** | **0,9804 ± 0** | **0,9574 ± 0** | **0,9671 ± 0** | **1,0000 ± 0** | **1,0000 ± 0** | **0,0196 ± 0** | **0,7000 ± 0** |
| Pro / mapping + few-shot | 0,9202 ± 0 | 0,9056 ± 0 | 0,9105 ± 0 | 0,9500 ± 0 | 0,9500 ± 0 | 0,0313 ± 0 | 0,7000 ± 0 |

Quy tắc lựa chọn được khai báo trước: ưu tiên cấu hình schema hợp lệ, evidence
ít nhất 0,95; xếp theo F1 validation; nếu cách nhau tối đa 0,01 mới dùng cost
rồi latency để phân hạng. Flash mapping + few-shot thắng theo F1 và cũng rẻ hơn
Pro trong usage quan sát được. Đây là phương án tốt nhất **trong bốn cấu hình
đã chạy full**, không phải kết luận tối ưu với mọi model hay mọi prompt.

Điểm trên cả 30 ca là kết quả phụ, gồm cả dữ liệu đã dùng chỉnh prompt:

| Model / phương pháp | F1, 30 ca × 3 | Schema | Khớp toàn bộ scope |
| --- | ---: | ---: | ---: |
| Flash / structured | 0,6361 ± 0,0079 | 1,0000 ± 0 | 0,0111 ± 0,0192 |
| Flash / mapping | 0,9463 ± 0,0017 | 1,0000 ± 0 | 0,6222 ± 0,0192 |
| Flash / mapping + few-shot | 0,9694 ± 0,0017 | 1,0000 ± 0 | 0,7444 ± 0,0192 |
| Pro / mapping + few-shot | 0,9345 ± 0 | 0,9667 ± 0 | 0,7667 ± 0 |

Raw tương ứng:
[Flash structured](../../eval/results/2026-12-18-iacgen-full-flash-structured-v1/),
[Flash mapping](../../eval/results/2026-12-18-iacgen-full-flash-format_instruction-v1/),
[Flash mapping + few-shot](../../eval/results/2026-12-18-iacgen-full-flash-fewshot_format-v1/),
[Pro mapping + few-shot](../../eval/results/2026-12-18-iacgen-full-pro-fewshot_format-v1/).

## Screening phương pháp × model

Mỗi dòng là cùng 10 ca × 3 lần; đây là điểm screening, không dùng thay validation.
Các metric còn lại, token và rate-limit có đầy đủ trong CSV liên kết ở đầu báo cáo.

| Model | Phương pháp | F1 | Schema | Giây/request | Calls/request |
| --- | --- | ---: | ---: | ---: | ---: |
| Flash | structured | 0,603 ± 0,012 | 1,000 ± 0 | 1,010 ± 0,053 | 1 |
| Flash | gap detection + clarification* | 0,620 ± 0,022 | 1,000 ± 0 | 2,478 ± 0,214 | 2 |
| Flash | extractor → critic → synthesizer* | 0,638 ± 0,023 | 0,967 ± 0,058 | 5,042 ± 0,109 | 3 |
| Flash | few-shot v1 | 0,662 ± 0,009 | 1,000 ± 0 | 0,960 ± 0,045 | 1 |
| Flash | self-consistency, N=3* | 0,649 ± 0,017 | 1,000 ± 0 | 4,464 ± 0,236 | 3 |
| Flash | reflection | 0,323 ± 0,061 | 0,533 ± 0,058 | 2,683 ± 0,011 | 2 |
| Flash → Pro critic | reflection* | 0,570 ± 0,046 | 0,933 ± 0,058 | 4,033 ± 0,267 | 2 |
| Flash | chỉ dẫn mapping | 0,962 ± 0,010 | 1,000 ± 0 | 1,243 ± 0,316 | 1 |
| Flash | mapping + few-shot | 0,974 ± 0,005 | 1,000 ± 0 | 1,315 ± 0,029 | 1 |
| Pro | structured | 0,692 ± 0,058 | 0,833 ± 0,058 | 2,518 ± 0,043 | 1 |
| Pro | few-shot v1 | 0,900 ± 0,004 | 1,000 ± 0 | 2,044 ± 0,057 | 1 |
| Qwen 2.5 3B | few-shot v1 | 0,107 ± 0 | 0,300 ± 0 | 11,854 ± 0,542 | 1 |

`*` Bốn screening bổ sung chạy sau khi đã bắt đầu full validation; không dùng để
chỉnh prompt hay thay bốn cấu hình trong plan. Gap method chỉ tạo câu hỏi, không
có user trả lời hoặc gold chất lượng câu hỏi trên IaCGen này. Reflection và
decomposition dùng chỉ dẫn v1; chưa thử toàn bộ tổ hợp với mapping mới.

Prompt app legacy cũng đã chạy 30 lượt, projection structured F1=0, schema
0,500 ± 0,265. Kết quả này chỉ là **chẩn đoán adapter**: app có thể giữ yêu cầu
CloudFormation trong `normalized_request`/prose nhưng không xuất canonical facts
đang chấm. Không lấy nó làm baseline bằng 0 để tuyên bố tăng từ 0 lên 0,967.
Xem [raw legacy](../../eval/results/2026-12-18-iacgen-screen-flash-baseline-v1/).

![Ba model cùng few-shot v1](figures/2026-12-18-iacgen-v1/iacgen-model-screen-v1.png)

Ba model nhận **cùng messages few-shot v1 trên cả 10 ca**; hash kiểm chứng nằm
trong evidence JSON. Qwen dùng greedy JSON tự do với native chat template;
cloud dùng JSON-object mode. Vì decoder khác nhau, đây là so sánh cấu hình thực
thi, chưa cô lập hoàn toàn năng lực model. Qwen chỉ có 9/30 output đúng schema;
các lỗi gồm optional field `null`, evidence sai kiểu, field ngoài schema và
một completion thiếu kết thúc. Chưa chạy Qwen với mapping mới hoặc decoder
schema mới nên không kết luận Qwen không thể cải thiện bằng prompt.

Môi trường Qwen: `Qwen/Qwen2.5-3B-Instruct`, revision
`aa8e72537993ba99e69dfaafa59ed015b17504d1`, Tesla T4, FP16,
PyTorch 2.11.0+cu130, Transformers 4.51.3; tối đa 1.024 token sinh.
Chat-template SHA-256:
`cd8e9439f0570856fd70470bf8889ebd8b5d1107207f67a5efb46e342330527f`.
Cloud model IDs lấy từ API là `deepseek-flash` và `deepseek-v4-pro`;
[inventory đã lưu](../../eval/results/2026-12-18-phase0/models.json).
Gemini/Groq không có key được cấu hình nên chưa đo; không điền điểm giả cho
các ô chưa chạy. Model API có thể thay đổi phía provider.

## Prompt đã sửa gì, còn sai gì

Phần tăng lớn nhất là **căn chỉnh ý nghĩa với field canonical**, không phải chỉ
thêm câu “hãy chính xác”. Zero-shot đặt CloudFormation vào `deployment` hoặc
`delivery`, làm thiếu `constraints.output_format` ở 59/60 lượt validation.
Mapping + few-shot giữ đúng output format cả 60 lượt. Do đó phần lớn mức tăng
F1 phản ánh sửa ánh xạ contract; chưa chứng minh tăng tương ứng về hiểu kiến trúc.

[field-mapping-v1.md](../../iac_agent/requirements/prompts/field-mapping-v1.md)
còn yêu cầu giữ tiền tố `db.`/`cache.`, không suy instance count từ số ENI/IP/AZ,
không suy RDS Multi-AZ từ subnet group và giữ tích hợp SSM. Bốn ví dụ tổng quát
và một ví dụ CloudFormation độc lập được version riêng; không lấy gold validation
làm ví dụ. Native chat template của Qwen đã được dùng từ trước; không cần một
thư viện prompt-template khác để có các thay đổi này.

Ví dụ trước/sau (repeat 0, raw validation ở các thư mục full):

| Ca | Structured zero-shot | Mapping + few-shot |
| --- | --- | --- |
| `iacgen-native-002`, S3 defaults | Giữ S3; ghi `constraints.delivery="CloudFormation template"` | Giữ S3; đúng `constraints.output_format="cloudformation"` |
| `iacgen-native-062`, Aurora hai `db.t3.large` | Thiếu instance type/count; ghi engine `Aurora MySQL` | Giữ đủ `db.t3.large`, count=2, public access và output format |
| `iacgen-native-031`, Etherpad pipeline | Thiếu ALB; đặt format vào deployment/delivery | Giữ ALB, CodeDeploy, SSM, RDS, S3, ASG và format |

Cấu hình được chọn còn sáu ca không khớp toàn bộ scope trong mỗi lần lặp:

- `012`, `010`: bỏ `services.vpc` khi prompt nói dùng **VPC có sẵn**. Gold tính
  cả dependency được nhắc đến, không chỉ service cần tạo mới. Đây cũng là giới
  hạn của field `services` chưa phân biệt create với reference.
- `062`, `063`: model ghi `aurora mysql`/`aurora-mysql`, gold chuẩn hóa `mysql`.
  Engine này có căn cứ trong prompt; mismatch là thiếu quy ước alias, không nên
  gọi là bịa dịch vụ. Giữ nguyên gold và điểm đã đóng băng; chưa sửa nhãn hậu nghiệm.
- `030`: thiếu `ha_dr.multi_az` dù yêu cầu cross-AZ/multi-AZ đã rõ.
- `031`: đưa `networking.subnet_cidrs=[]` dù prompt chỉ nói hai subnets. Empty
  list thành một asserted field không có trong gold, thay vì bỏ field chưa biết.

Không sửa prompt tiếp dựa trên những ca validation này rồi báo lại như điểm
validation độc lập. Một phiên bản ontology/gold mới cần vòng đánh giá mới.

## Cost, latency và rate-limit

Số sau từ usage của 60 lượt validation/cấu hình. Latency là tổng thời gian các
model calls và retry wait, chưa bao gồm pipeline generator/deploy. Qwen đo thời
gian inference trên GPU nên không so tốc độ với cloud như cùng một hạ tầng.

| Cấu hình | Giây/request, mean ± SD | USD/1.000 requests ước tính, low–high | HTTP 429 |
| --- | ---: | ---: | ---: |
| Flash structured | 1,5104 ± 0,1599 | 0,1521–0,3042 | 0 |
| Flash mapping | 1,5919 ± 0,2225 | 0,1453–0,2905 | 0 |
| Flash mapping + few-shot | 1,6757 ± 0,0777 | 0,1416–0,2832 | 0 |
| Pro mapping + few-shot | 2,2555 ± 0,0476 | 0,5158–1,0316 | 0 |

Giá trong [model registry](../../config/requirements-models.yaml) dựa trên
[bảng giá DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/) được kiểm
tra ngày chạy; cost là usage × khoảng đơn giá, có phân biệt cache-hit, **không
phải hóa đơn**. Few-shot rẻ hơn zero-shot trong lượt đo này do output/cache thực
tế, không bảo đảm mọi lần chạy lại sẽ rẻ hơn. Những screening cũ chưa ghi đủ
cost bounds được để N/A; GPU Kaggle cũng không được coi là chi phí bằng 0.

Toàn bộ IaCGen gồm 750 lượt đầu ra, 960 model calls (gồm các method nhiều call),
không ghi nhận HTTP 429. Registry có key pool, retry/backoff hữu hạn và lưu mọi
attempt; live chỉ dùng slot key đang có. Logic xoay hai key được unit test,
chưa có bằng chứng live multi-key hoặc chịu tải rate-limit.

## Mã, kiểm chứng và phạm vi còn lại

Harness và grader tách riêng; từng method có cùng interface trong
[`iac_agent/requirements/methods/`](../../iac_agent/requirements/methods/).
Prompt/schema version riêng, role extractor/critic/synthesizer chọn qua YAML;
generator giữ `inherit`. API secret chỉ đọc từ env, không ghi vào raw records.
Nguồn trước khi format được giữ tại
[`sources.zip` và manifest](../../eval/results/2026-12-18-iacgen-source-snapshot/),
để đối chiếu chính xác hash của những lần chạy đã đóng băng.

Kiểm chứng gồm 48 test requirements/grader/runtime/registry/Kaggle/prompt và
30 test intake/understanding liên quan ở app; Ruff format/check sạch trên mã
mới của benchmark. Không dùng kết quả đó để tuyên bố toàn bộ repo đã được dọn
hoặc toàn bộ test cũ của dự án đã chạy. Các thay đổi có sẵn của người dùng được
giữ nguyên.

Vòng IaCGen này hoàn thành việc đo/chọn prompt benchmark và lưu bằng chứng.
Các mục brief rộng hơn **chưa hoàn thành**: tích hợp canonical spec vào cả hai
intake có giữ contract, kiểm chứng hội thoại mơ hồ/mâu thuẫn sau tích hợp,
generation/end-to-end và so sánh deployment/security. Điểm refusal của native
app evaluator không thay thế các phép đo này. Dataset công khai cũng có nguy
cơ nằm trong pretraining; chưa kiểm soát được contamination.

Bước phù hợp tiếp theo là chuẩn hóa alias và semantics của `services`, mở rộng
gold IaCGen có review độc lập, rồi đánh giá trên phần dữ liệu chưa dùng. Khi
tích hợp vào app, cần một adapter giữ provenance/confirmation/readiness trước
khi handoff; chưa thể bỏ gate chỉ vì điểm extraction cao.

## Tái chạy

Từ thư mục `multi-agent-system`, cài dependency benchmark:

```bash
uv pip install --python .venv/bin/python -r requirements-eval.txt
```

Kiểm tra dataset không gọi API:

```bash
.venv/bin/python -m iac_agent.evaluation.requirements \
  --cases eval/requirements/iacgen-native-v1/cases.json --check-dataset
```

Chạy lại cấu hình được chọn bằng một lệnh; dùng output directory mới và key
DeepSeek trong `.env`. Lệnh này gọi API trả phí:

```bash
.venv/bin/python -m iac_agent.evaluation.requirements_matrix \
  --env .env --cases eval/requirements/iacgen-native-v1/cases.json \
  --method fewshot_format --registry config/requirements-models.yaml \
  --profile flash --repeats 3 --output eval/results/UNIQUE-iacgen-flash-fewshot-format
```

Đổi `--method structured` để chạy đối chứng; thêm `--limit 10` chỉ chạy screening.
Đổi `--profile pro` hoặc `flash_pro_critic` để chọn role model. Không reuse tên
output cũ; repeat mới là fresh call, không lấy cache replicate khác.

Chấm lại raw đã có, không gọi model:

```bash
.venv/bin/python -m iac_agent.evaluation.requirements \
  --cases eval/requirements/iacgen-native-v1/cases.json --repeats 3 \
  --predictions eval/results/2026-12-18-iacgen-full-flash-fewshot_format-v1/predictions.jsonl \
  --output eval/results/UNIQUE-iacgen-regrade
```

Tạo lại evidence JSON/CSV và hai biểu đồ PNG/PDF từ toàn bộ raw đã lưu:

```bash
PYTHONPATH=. MPLCONFIGDIR=/tmp/magi-iacgen-mpl .venv/bin/python \
  scripts/report-iacgen-requirements.py \
  --output docs/reports/figures/UNIQUE-iacgen-reproduction
```

Lệnh cuối không gọi API, kiểm tra dataset hash, split, đủ ba replicate và
messages giống nhau trong screening ba model. Các chart là artifact độc lập,
có PDF cùng tên để xuất/chia sẻ.
