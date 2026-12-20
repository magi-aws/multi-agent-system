# Bàn giao tạo và kiểm chứng dataset AWS IaC

Tạo corpus để học và đánh giá đủ ba hướng: **yêu cầu → blueprint**, **yêu cầu →
code trực tiếp**, **blueprint → code**. Blueprint chung mô tả được Terraform và
CloudFormation. Ưu tiên intake hội thoại, gồm code user đính kèm; giữ view intake
catalog của engine trên cùng nghĩa tài nguyên. Hoàn tất dữ liệu, review toàn bộ,
sửa/lọc và double-check rồi mới benchmark chọn model, sau đó mới LoRA.

Đây là task giao việc, **không phải báo cáo dataset đã hoàn tất**. Working
directory là `multi-agent-system/` trong workspace `magi-aws`.

## Giao cho các agent

| Agent | Đọc task | Trách nhiệm và đầu ra |
| --- | --- | --- |
| A — tạo dữ liệu | [dataset-builder-task-v1.md](dataset-builder-task-v1.md) | Pipeline annotate cặp gốc, augmentation có provenance, corpus ứng viên và raw calls |
| B — kiểm chứng | [dataset-verifier-task-v1.md](dataset-verifier-task-v1.md) | Công cụ kiểm tra, review từng mẫu, báo lỗi và double-check mọi mẫu giữ lại sau sửa |
| Điều phối/release | Tài liệu này và checklist | Nhận verdict theo hash, freeze split theo nhóm nguồn, xuất dataset private trên Kaggle |

A và B có thể viết công cụ song song. B review snapshot bất biến của A; A sửa
sang revision mới rồi B kiểm lại. Không sửa trực tiếp gold đang được review.
Lượt double-check cuối dùng context mới, tốt nhất một agent khác; ghi đúng
reviewer/model/run, không gọi agent review là human gold.

## Dữ liệu và bằng chứng đã có

Snapshot kiểm tra ngày 20/12/2026:

- [Source bank private, 78 seed](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-iac-source-bank-20261220):
  `source-index.csv`, `source-bank.zip`, `input/<id>.txt`, `code/<id>/`.
  Có **64 cặp yêu cầu/code Terraform** và **14 template CloudFormation chỉ có
  code**. Chưa có nhãn blueprint được chấp nhận trong bank này. 35 seed bị
  flag source context cần xem xét; flag không tự chứng minh cặp dữ liệu sai.
- [Preview 8 mẫu đã double-check](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-blueprint-preview-20261220):
  tham khảo schema/folder và hard negatives; chỉ hai family VPC/S3, không đủ để
  chọn model hay train. Đây là mẫu agent biên soạn, không phải human gold.
- `eval/results/2026-12-20-blueprint-expanded-sources-v1/`: source gốc,
  revisions, code hashes, declarations về license và benchmark exclusions.
- `eval/results/2026-12-20-blueprint-native-preflight-v2/`: 16 project/template
  tự soạn qua native checks; tổng preflight cũ 36 PASS, 12 WITHHELD. Không diễn
  giải số này thành 36 nhãn tốt hoặc cả 78 nguồn mới đã native PASS.
- `experiments/blueprint-dataset/blueprint_data.py`: contract
  `magi.aws-blueprint.v1`, parser và kiểm schema/source quotes.
- `experiments/blueprint-dataset/{bridge,targets,native_validate,recheck}.py`:
  compiler có giới hạn, reference context, native checks và source audit.
- [Protocol hiện có](../../experiments/blueprint-dataset/pipeline-plan.json)
  và [kế hoạch LoRA](blueprint-lora-plan-v1.md).

Nguồn upstream có yêu cầu không đồng nghĩa yêu cầu do người thật viết. Giữ
đúng `source_request` và nhãn synthetic/unknown của nguồn. Số repository hay
graph shape không tự bằng số kiến trúc độc lập.

Notebook DeepSeek bản 6 trước đây compose yêu cầu từ blueprint/code. Nhánh đó
là **augmentation**, chưa phải pipeline annotate cặp yêu cầu/code gốc cần làm
trong task này. Không khởi chạy nhầm notebook đó rồi tính là hoàn thành task.

## Luồng tạo nhãn bắt buộc

1. Giữ nguyên yêu cầu gốc và code gốc, pin revision/hash/license/provenance.
2. Teacher được xem **yêu cầu + code tham chiếu** để tạo gold blueprint và
   `source_alignment_audit`. Yêu cầu là căn cứ quyết định desired state.
3. Chi tiết code không có trong yêu cầu là implementation choice hoặc observed
   context, không tự thành user fact. Code tham chiếu không phải file user đính
   kèm nếu nguồn không có hành động đính kèm đó.
4. Đối chiếu hai chiều: yêu cầu nào code chưa thực hiện, và hành vi nào code
   thêm ngoài yêu cầu. Sửa reference có lineage/diff riêng hoặc quarantine;
   không sửa ngầm yêu cầu gốc cho khớp code.
5. Tạo tiếng Việt/Anh và các biến thể hội thoại sau khi hiểu cặp gốc. Giữ cùng
   family/split với bản gốc. Nguồn code-only được ghi là synthetic augmentation.
6. Tạo reference code hoàn chỉnh nếu task đòi project hoàn chỉnh; giữ nguyên
   source fragment ở provenance. Không tự bịa resource/data source bị thiếu.
7. Review mọi mẫu, sửa/lọc; double-check nội dung cuối cùng rồi mới freeze.

Ví dụ phải bắt: seed `tf-3932648608500379` có yêu cầu tạo S3 state bucket
nhưng code nguồn chỉ tham chiếu bucket qua backend. Backend không chứng minh
bucket được tạo. Ngược lại, backend/default được yêu cầu nói rõ có thể hợp lệ:
biểu diễn chúng trong constraints/bindings hoặc giữ view chưa hỗ trợ; không
loại mọi flag source context một cách máy móc.

## Contract và độ phủ

Giữ `intent`, `resources`, `observed_resources`, `constraints`, `evidence`,
`questions`, `conflicts`, `proposals`, `ready` nhất quán. Đọc contract thật;
không tự tạo schema cạnh tranh hoặc bỏ field để validator dễ PASS.

| Nhóm ca | Hành vi gold cần thể hiện |
| --- | --- |
| Yêu cầu đầy đủ | Giữ đúng facts/constraints; đủ thông tin thì cho sinh mã |
| Thiếu thông tin | Unknown rõ ràng, hỏi đúng điều thiếu, không tự điền default |
| Mâu thuẫn chưa giải quyết | Giữ cả hai giá trị có nguồn, hỏi lại, chưa sinh code |
| User sửa quyết định | Quyết định mới thay điều được sửa, giữ phần không liên quan |
| Follow-up ngắn | Gắn câu trả lời ngắn vào câu hỏi đang mở |
| Code đính kèm / edit | Tách observed/desired; chỉ kế thừa baseline khi user chấp nhận; sửa đúng phạm vi |
| Chỉ inspect code | Giữ intent inspect và observed state; không tự tạo desired deployment hay câu hỏi không cần thiết |
| Assistant đề xuất chưa xác nhận | Để trong proposals, không biến thành desired facts |

Cả Terraform/CloudFormation và tiếng Việt/Anh phải có ở các split; báo ma trận
coverage theo scenario, ngôn ngữ, format, resource/architecture và entry point.
Không lấp ô coverage bằng ví dụ chỉ đổi tên/region rồi đếm là nguồn độc lập.

Các quy tắc dễ sai:

- `ready` là đủ yêu cầu để thực hiện, khác `training_ready` là corpus đã duyệt.
  Không bắt hỏi region trong mọi ca; chỉ block khi policy/yêu cầu cần fixed
  region. Tham số user cho phép có thể để symbolic, không bắt có literal value.
- Đưa source IDs rõ vào payload (`turn:0`, `turn:2`, `file:main.tf`). Evidence
  là JSON pointer hợp lệ, quote nguyên văn đúng source. Không trích paraphrase,
  assistant suggestion hoặc code reference ẩn làm bằng chứng user quyết định.
- Mỗi giá trị mâu thuẫn có evidence riêng. Trích đúng ý nghĩa, không chỉ tìm
  một chuỗi `true` hay tên biến xuất hiện ở chỗ bất kỳ trong file.
- Chuẩn hóa S3 versioning/encryption/public-access helpers thành properties
  của `s3.bucket`; không bịa type như `s3.bucket.versioning`. Trong ca bucket
  đang bật versioning cần tắt, target dùng `Suspended`, không dùng `Disabled`.
- Tên resource do implementation tự chọn phải được ghi là binding, không giả
  làm tên user bắt buộc. Semantic evaluator cần cho phép đổi tên hợp lệ;
  chỉ bắt đúng logical ID/parameter name khi user yêu cầu tên đó.
- Blueprint chung phải giữ relations, typed values, parameter policy và các
  hành vi quan trọng: backend/defaults/policies khi đã được yêu cầu hoặc user
  chấp nhận baseline. Unsupported context phải được công khai, không bỏ qua.

Mốc giao việc ban đầu: pilot **64–128 ứng viên**, qua review trước khi mở rộng.
Sau đó hướng tới **ít nhất 1.000 mẫu đã duyệt, 50 nhóm nguồn/family đã kiểm
trùng, ít nhất 8 nhóm kiến trúc**; tăng tiếp nếu coverage hoặc độ bất định khi
benchmark còn yếu. Đây là mục tiêu thực thi đề xuất, không phải chứng minh đủ
để train. Thiếu nguồn/chất lượng thì giao bản partial kèm phần thiếu, không
đổi cách đếm để đạt chỉ tiêu. Không release formal với chỉ các family preview.

## Dạng dataset phải bàn giao

```text
dataset/
  README.md
  index.csv
  blueprint_summary.csv
  input/<id>.json             # chỉ input student thực sự được xem
  input/<id>.txt              # bản đọc thuận tiện
  input/<id>/<filename>       # chỉ file user thực sự đính kèm
  blueprint/<id>.json
  plan/<id>.json              # ca ready; plan ngắn có thể đối chiếu
  code/<id>/<filename>        # ca ready và reference được chấp nhận
  review/<id>.json
  metadata/records.jsonl
  metadata/source-alignment.jsonl
  metadata/source-context-audit.json
  metadata/case-review.jsonl
  metadata/dataset-audit.json
  metadata/dataset-audit.md
  metadata/construction-recheck-manifest.json
  metadata/final-double-check.json
  metadata/frozen-manifest.json
  metadata/content-manifest.json
  provenance/                 # code gốc, revision, license/NOTICE, lineage
  quarantine/                # lý do và raw outputs; không vào training views
  views/{train,validation,test}/
    requirements_to_blueprint.jsonl
    requirements_to_code.jsonl
    blueprint_to_code.jsonl
```

ID ổn định và liên kết được giữa CSV/folders/views. `index.csv` phải có input
text, format/language/scenario, source/family/split, ready, review status và
đường dẫn blueprint/code/review. Không nhét toàn bộ dữ liệu vào vài field khó
đọc rồi bắt người dùng tự giải mã JSONL.

Ca create/modify bị block vì thiếu/mâu thuẫn không có file code vật lý. Target
của hai view sinh code vẫn có
`status=needs_clarification`, `files={}` và câu hỏi cần thiết để học biết dừng;
không bỏ toàn bộ hard negatives khỏi writer dataset. Plan triển khai có thể
`NOT_APPLICABLE` với lý do. Ca ready thiếu reference hợp lệ phải sửa hoặc
withhold view đó và báo thiếu, không tính là corpus đủ ba hướng.

Ca chỉ inspect, không yêu cầu tạo/sửa IaC, được ghi `NOT_APPLICABLE` cho writer
views với lý do và `task_availability` đã chốt theo gold trước benchmark.
Không chế câu hỏi thiếu thông tin để ép inspect thành bài sinh code. Không
dùng availability để loại một ca create/modify khó sau khi nhìn model output.

Plan chỉ gồm quyết định triển khai ngắn, bindings, files/checks có thể kiểm;
không yêu cầu ghi chuỗi suy nghĩ nội bộ dài của teacher.

## Các cổng nghiệm thu

Checklist máy đọc được:
[dataset-quality-checklist-v1.json](../../experiments/blueprint-dataset/dataset-quality-checklist-v1.json).
Đó là đặc tả cần thực thi, không phải bằng chứng các mục đã PASS.

1. **Nguồn:** pin/hash khớp; license/attribution giữ nguyên; không dùng nguồn
   được registry dành cho benchmark/dev/eval làm training seed. Giữ exclusions
   IaCGen/IaC-Eval/Multi-IaC-Eval và kiểm near-duplicates, không chỉ hash byte.
2. **Mỗi mẫu:** schema, source quotes, ý nghĩa/kiểu facts, state conversation,
   unknowns/conflicts/questions/readiness, observed/desired/proposals đều đúng.
   Cả positive và negative đều phải được review.
3. **Code:** đúng yêu cầu và blueprint, đủ project context, không thêm/sửa ngoài
   phạm vi. Kiểm resources/relations, multiplicity, references, parameters,
   region, defaults/policies và giữ baseline ngoài phần user sửa.
4. **Native:** Terraform fmt/init `-backend=false`/validate hoặc cfn-lint trên
   Kaggle. Pin Terraform `1.17.2`, AWS provider `6.36.0`, cfn-lint `1.64.0`,
   PyYAML `6.0.4` khi dùng toolchain hiện có. Không plan/apply/deploy AWS.
   Chỉ chạy provider đã allowlist; không tự chạy module/provisioner từ nguồn.
   Lint PASS chưa chứng minh đúng intent hoặc chạy được trên AWS thật.
   Có thể cache proof cho đúng project/context/tool hashes; nội dung thay đổi
   phải kiểm lại, không lấy PASS của seed khác gắn vào row mới.
5. **Review và sửa:** mọi mẫu giữ lại có verdict và evidence riêng. A sửa sang
   revision mới; B kiểm lại mọi thay đổi. `NOT_RUN`, `PENDING`, machine verdict
   chung hoặc vài ca spot-check không đủ để gọi toàn corpus đã duyệt.
6. **Double-check cuối:** xem lại mọi mẫu/task view giữ lại theo hash nội dung
   sau sửa. Mẫu đổi sau verdict phải trở lại pending. Báo đúng reviewer context;
   mọi kiểm tra áp dụng đều PASS, N/A phải có căn cứ.
7. **Split:** gộp cùng project/template, bản dịch/paraphrase, code/BP tương
   đương, cross-format và descendants vào một `split_group`. Không trùng group
   giữa train/validation/test. Hai family preview
   `bridge-v1:isolated_vpc`, `bridge-v1:private_versioned_bucket` đã lộ ở dev,
   không được gọi là untouched test. Kiểm coverage sau khi group, không split
   ngẫu nhiên theo row. Hướng tới ít nhất 10 group trong validation và test;
   nếu thiếu phải mở rộng nguồn và báo hạn chế, không dùng augmentation để giả
   tăng số group. Tỷ lệ split là thứ yếu so với independence/coverage.
8. **Freeze/publication:** manifest pin toàn bộ nội dung/splits/tools/prompts;
   export private Kaggle CSV + ZIP/folders sạch cache/weights/Secrets. Tải lại
   asset để kiểm hash, row count, links, license và views. Kaggle có thể bung
   ZIP tự động: kiểm file bên trong bằng manifest, không giả định ZIP còn nguyên.

Không đánh dấu dataset hoàn tất nếu mới đủ các kiểm tra tự động. Phải có review
ngữ nghĩa từng mẫu và double-check cuối. Không gọi agent/machine review là độc
lập với con người. Không đổi production app/engine trong task dữ liệu.

## VM, Git và Kaggle

Theo cập nhật của user ngày 20/12, collection/materialization/LLM labeling/
review/native validation được chạy trên **VM đã đăng nhập Codex CLI hoặc Kaggle**.
Source/task trao đổi qua Git trên branch riêng. Artifact dữ liệu đưa về máy
local rồi upload Kaggle private bằng credential đang có tại local. Không
chuyển credential local lên VM; VM dùng phiên Codex CLI đã được user đăng nhập.
Giữ dataset/weights/cache/raw logs ngoài Git; commit source, task và manifest
không chứa bí mật. Local chuẩn bị code, unit/parser checks, inspect artifacts
và upload; inference không chạy trên máy local hiện tại.

Giữ raw calls hoặc agent-run traces, model revision/API model ID,
prompt/schema/tool hashes, token usage, retry/call budget và lỗi thực tế.
Nếu Codex CLI trực tiếp biên soạn nhãn, ghi `agent_authored` và run/model thực
tế; không giả là DeepSeek đã gọi hoặc là human gold. Chạy creator và verifier
trong hai context riêng, lưu checkpoint để tiếp tục khi session kết thúc.

`DEEPSEEK_API_KEY` đã được user cấu hình/bật trong editor trước đây. CLI push
không chuyển Secrets grant sang job. Nếu cần notebook mới, chuẩn bị đầy đủ
notebook private và cell chỉ báo secret khả dụng true/false; hướng dẫn bật
Secret cho notebook đó rồi Save Version → Save & Run All. Không yêu cầu gửi
lại key, không upload `.env`/key hay ghi request Authorization headers.

Dùng batch có giới hạn cứng. Pilot API nhỏ tối đa 16 call tạo nhãn + 16 call
review; mở rộng theo batch có manifest/budget rõ, không vượt giới hạn notebook
đã cấu hình, không retry vô hạn. Nếu dùng teacher open-weight thay API, ghi rõ
nguồn và vẫn áp dụng cùng review gates. Không tính notebook Quick Save hoặc
`COMPLETE` không có output thành job đã chạy thành công.

Agent VM bàn giao ZIP, checksum, source commit và báo cáo/cổng nghiệm thu cho
điều phối local. Điều phối kiểm artifact, upload Kaggle và tải lại để xác minh
publication. Agent VM không yêu cầu Kaggle key để tự upload.

Tạo notebook/dataset theo batch ID riêng; lưu URL/version thực Kaggle trả về.
Không ghi đè preview/benchmark đang có. Nên đặt code mới dưới
`experiments/blueprint-dataset/paired/` và tests tương ứng. Đọc code hiện có,
không mặc định `read_source`, `bridge` hay bộ chấm VPC/S3 preview đã đủ hỗ trợ
mọi resource/context. Nếu mở rộng contract, version rõ và giữ tương thích;
unsupported case phải được báo hoặc quarantine.

Tham khảo entry points `iac_agent/intake.py`, `iac_agent/requirements/` và
`../app/backend/iac_studio/` nếu chúng có trong checkout để chuẩn bị view
hội thoại/catalog; pipeline dataset phải chạy độc lập theo contract blueprint.
Không chặn tạo dữ liệu vì branch task không chứa source production chưa commit.
Chưa tích hợp
model mới vào production trong task này. Giữ nguyên các thay đổi repo ngoài
phạm vi dataset đang tồn tại.

## Sau khi dataset được nghiệm thu

Benchmark trên split validation đã freeze, so ba hướng chính với trọng số
ngang nhau và pipeline dùng **blueprint model thực sự sinh**. Không thay bằng
gold trong pipeline, không cho code đáp án vào bài yêu cầu-only. Đo F1/facts,
evidence, false-ready/clarification, semantic code correctness, native pass,
thay đổi ngoài yêu cầu, latency/tokens/VRAM. Báo độ bất định theo group; không
che lỗi nguy hiểm bằng trung bình. Chọn cấu hình/model trước, rồi mới LoRA và
so adapter với unchanged base trên untouched test. Dataset agents không tự
train hoặc chọn model từ preview 8 mẫu.

Mỗi agent kết thúc bằng paths/URLs/version/hash, số nguồn/nhóm/ứng viên/accepted/
quarantine, ma trận coverage, số call/token/native checks, các lỗi còn lại và
cổng nào thực sự đã PASS. Phân biệt rõ **đã chạy**, **đã chuẩn bị**, **pending**.
