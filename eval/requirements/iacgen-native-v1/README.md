# IaCGen requirements extraction — scoped protocol v1

Kết quả 18/12/2026: [báo cáo tiếng Việt và biểu đồ](../../../docs/reports/requirements_stage_report.md).

Nguồn là 153 prompt của [IaCGen](https://github.com/Tianyi2/IaCGen), commit
`f2c609a104e4d2d81fd55c8a81d3510dfd5a65fb`. CSV tải lại đã khớp SHA-256
`132b2d55021eb30c907b7c2edd2099a8557fca627b8c2f55c2a3916a6c286cea`.
License Apache-2.0 được giữ cùng dataset. Không thay CloudFormation thành Terraform.

Chọn sáu prompt đầu theo thứ tự upstream ở mỗi mức khó 1–5, tổng 30 ca. Danh
sách được interleave theo mức; mười ca đầu là hai ca/mức dùng cho screening.
Hai mươi ca còn lại không dùng để chỉnh prompt sau khi xem kết quả model.
Quy tắc chọn cấu hình và danh sách ca nằm trong `experiment-plan.json`.

Gold được gắn nhãn từ nội dung user prompt, không lấy mọi resource trong template
tham chiếu làm yêu cầu user. Source template có thể thêm VPC/KMS/IAM như chi tiết
triển khai; chúng không tự trở thành user facts. Model chỉ nhận prompt/history,
không nhận ID, độ khó, gold, resource list hay template tham chiếu.

Đây là **phép đo có scope**, không phải gold đầy đủ của toàn bộ kiến trúc. Các
field được chấm công bố trong `cases.json`: services, region, instance type/count,
CIDRs, versioning, một số security/HA/budget và định dạng output. Những thuộc
tính AWS đặc thù chưa gắn nhãn được lưu để review và không bị gọi là đúng hoặc
sai ngữ nghĩa. Optional service references được liệt kê rõ; không thưởng/phạt
cho việc có hay không có các service còn mơ hồ ấy. Database engine/output format
được so không phân biệt chữ hoa; literal tên/ID/CIDR giữ nguyên.

Không có gold upstream về câu hỏi hội thoại, mâu thuẫn hoặc assumptions theo
contract mới. Những metric ấy được đánh dấu không áp dụng. Chỉ số unsupported
fact rate giới hạn ở các field đã gắn nhãn, không đại diện mọi câu model nói.

Mỗi cấu hình chạy ba lần độc lập. Zero-shot `structured` và các biến thể few-shot
có cùng canonical output contract, là đối chứng chính. Prompt app legacy đo
qua projection của facts có cấu trúc; việc projection trống không chứng minh
model không hiểu câu trả lời tự do, nên không dùng điểm đó làm baseline ngữ nghĩa.

Prompt mapping được phát triển từ mười ca screening, rồi đóng băng trước khi
chấm các ca validation. Validation dùng để chọn cấu hình; không có tập test
độc lập bổ sung sau lựa chọn. Đây không phải điểm sinh CloudFormation/Terraform,
điểm native DPIaC-Eval, điểm từ chối, scanner hay deployment.

```bash
.venv/bin/python -m iac_agent.evaluation.requirements \
  --cases eval/requirements/iacgen-native-v1/cases.json --check-dataset
.venv/bin/python -m iac_agent.evaluation.requirements_matrix \
  --cases eval/requirements/iacgen-native-v1/cases.json \
  --method fewshot_format --registry config/requirements-models.yaml \
  --profile flash --env .env --repeats 3 \
  --output eval/results/UNIQUE-iacgen-flash-fewshot-format
```

`--limit 10` chạy screening. Mọi output directory là mới; raw JSONL, usage,
prompt/model/source hashes nằm cùng summary. Cache chỉ dùng lại đúng replicate,
không nhân một response thành ba lần đo.
