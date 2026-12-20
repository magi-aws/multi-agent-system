# Task tiếp theo — hoàn thiện targets và mở rộng corpus sau pilot

Đọc brief/checklist v1 và kết quả final review thực tế trước khi chạy. Đây là
task thực hiện trên VM/Kaggle, source trao đổi bằng Git, artifact ngoài Git.
Không sửa app/engine production hoặc tự chọn model/train trong task này.

## Điểm xuất phát và thứ tự ưu tiên

B01 có 116 candidate từ 34 nguồn: 32 cặp Terraform gốc và 2 nguồn CFN code-only,
EN58/VI58. Bản revision 2 sửa 51 row, giữ nguyên mọi input và 42 target-code
projects. Có 28 row intake ready chưa có target code; writer views của chúng
được withheld. Có 44 row blocked và 2 row inspect-only. F01 đã bàn giao đủ
116 verdict PASS cho phạm vi nội dung hiện có: 288 serialized task view PASS,
56 writer PENDING, 4 N/A. Source final review là
`64b126eede16f55352f7957f2d6fdc83a271c1a2`; gói đã kiểm 761 file. Global gates
vẫn có 27 PASS/13 PENDING, fully accepted 0. Chỉ dùng đúng verdict/hash này.

1. Xử lý các issue còn lại trong final review sang revision mới, rồi fresh
   double-check lại mọi row/view giữ lại. Không mở rộng lỗi đã biết.
2. Hoàn thiện target code cho **28 row ready bị withheld**, ưu tiên nhiều
   kiến trúc. Khi cần gộp EN/VI dùng cùng target, kiểm đồng nghĩa trước và chỉ
   tái sử dụng proof khi toàn bộ code/context/tool hashes khớp.
3. Annotate **32 cặp Terraform gốc còn lại** trong bank 64 cặp. Giữ nguyên NL
   gốc và reference; tạo VI có origin riêng. Tiếp tục 12 CFN code-only còn
   lại như synthetic augmentation, không gọi chúng là original request/code.
4. Sau khi labels và complete targets của các nguồn đã đúng, tạo dialogue
   variants/cross-format derivatives đủ ma trận bên dưới. Hướng tới mốc
   1.000 accepted/50 independent groups/8 architecture categories trong brief;
   không xem số row/paraphrase là bằng chứng đủ hay độc lập.

Không gọi một row ready thiếu code là clarification. Nếu IR/native profile
không hỗ trợ, giữ intake hợp lệ và ghi writer withheld/partial scope. Không
đánh đồng giới hạn pipeline với thiếu thông tin của người dùng.

## Phân công dùng ba worker slots

Coordinator quản lý contract/property catalogue, manifests, groups, native
proof bindings và exporter. Hai worker annotate hai nửa 16 nguồn gốc mới;
worker thứ ba hoàn thiện các writer target đang withheld. Khi một worker giao
snapshot, giao reviewer **khác context** kiểm toàn bộ và đổi vai cho batch sau.
Chỉ ba worker đồng thời cộng coordinator; queue phần còn lại. Dùng reasoning
high đã được user yêu cầu, model mặc định thực của phiên đăng nhập hiện tại.
Giữ logs/run/model/origin thật; không bịa DeepSeek call/token/human gold.

Input bank B01 bất biến nằm ở `/home/ubuntu/magi-dataset-input/source-bank/`.
Dùng `seeds.jsonl`, provenance và source audit theo hash của profile. Danh sách
nguồn chưa dùng phải tính từ IDs thực, không hardcode theo thứ tự file.
Các template ở `cfn-project-discovery-v4` là inventory mới, không tự thêm vào
bank cũ hay sửa manifest của B01. Đọc báo cáo
`docs/data/cloudformation-source-gap-v1.md` trước khi dùng chúng: 17/18 template
chứa type ngoài registry hiện tại. Source chỉ chuyển local→VM bằng artifact
riêng sau khi kiểm hash, không chuyển credentials.

## Labels và complete targets

- Có property/value catalogue có version: literals, typed parameters,
  resource refs, counts/collections, units, names/tags, AMI lookup và constraints.
  Dùng cùng cách diễn đạt nghĩa ở Terraform/CFN. Không chuẩn hoá bằng cách
  xoá property/context khó. Một thay đổi contract hay payload làm verdict cũ
  hết hiệu lực cho nội dung đổi; cần review lại.
- Với fragment, dựng project có provider/variables/outputs/external bindings
  đúng quyền user cho phép. Quyết định triển khai nằm trong plan/provenance,
  không tự thành user fact. Unmet/extra behavior của reference phải repair hoặc
  quarantine theo từng source; giữ nguyên bản gốc và diff replay được.
- Không hardcode source ID→PASS hoặc dùng checker chỉ nhận đúng text creator.
  Assertions phải biểu diễn yêu cầu và baseline, xét resource relationships,
  multiplicity, parameters, full provider/backend/variable/output context,
  unknown/default policy và mọi thay đổi ngoài phạm vi.
- Native checks phải chạy thật trên VM/Kaggle với versions/hashes được pin.
  Chỉ static parse/fmt/validate/lint; không plan/apply/deploy hoặc chạy
  provisioner/module tuỳ ý. Dependency/provider bổ sung cần provenance,
  checksum và allowlist tường minh. Không đổi NOT_RUN/unsupported thành PASS.
- Giữ nguồn và trạng thái license/NOTICE/attribution chính xác. Không đổi
  dataset-declared thành upstream-verified hoặc gắn một license chung lên
  mọi nguồn. Ghi bằng chứng và disposition theo source/checklist.

## Ma trận bổ sung có nghĩa

Mỗi loại variant phải có thay đổi hội thoại và target tương ứng, được review
theo nghĩa; không chỉ nhân template đổi output name.

| Variant | Trường cần trải rộng |
| --- | --- |
| Complete | graph nhiều resource, params hợp lệ, TF/CFN, cả EN/VI |
| Missing | format, workload choice, key type, handler, scope/baseline, network intent |
| Conflict | region, CIDR, quantity, instance class, policy/retention, output format |
| Correction | user rút lại một lựa chọn, các fact khác giữ nguyên |
| Follow-up | trả lời đúng câu hỏi đang mở, không hỏi lại fact đã biết |
| Proposal | assistant gợi ý chưa được user chấp nhận, không promote thành fact |
| Scoped edit | baseline đính kèm thật, giữ toàn bộ phần không được sửa |
| Inspect | observed khác desired; writer N/A có căn cứ |

Có request đời thường, người chưa biết AWS và câu hỏi làm rõ dễ trả lời, bên
cạnh request kỹ thuật có code đính kèm. Cả hai vẫn phải grounded và giữ đúng
origin. Ưu tiên intake hội thoại. Catalog engine cần view/adapter rõ contract
và capability limits; unsupported engine không làm blueprint đầy đủ bị gán
nhãn thiếu yêu cầu. Không lấy code reference ẩn cho vào student attachments.

Cross-format augmentation chỉ dùng khi nghĩa của yêu cầu và target biểu diễn
được ở cả hai dạng. Không thay chữ Terraform→CloudFormation một cách mù quáng
với backend/workspace/packaging/provider-only requirements. Derived request
phải có origin/lineage và cùng group với parent; không rewrite original pair.

## Review, freeze và bàn giao

Mỗi batch: creator → semantic review mọi row/applicable view → repair revision
mới → reviewer/context mới double-check mọi nội dung cuối. CSV đẹp/schema
green/native PASS không thay semantic review. Dùng concise decisions/bindings/
checks có thể kiểm, không tạo chain-of-thought dài làm nhãn suy luận.

Audit source/project/template, near duplicates, cross-format và bản dịch trước
split. Nhóm type chung không tự chứng minh cùng family hay độc lập. Giữ các
family đã dùng để benchmark/tune prompt trong dev; việc con người xem để gán
nhãn không tự đồng nghĩa student model đã được tune trên test. Báo provenance
và exposure chính xác. Chỉ freeze khi đủ groups/coverage và mọi gate áp dụng
đã PASS; thiếu thì giao partial với ma trận thiếu, không tự hạ gates.

Xuất CSV và folders theo ID, source alignment, từng task view, concise plans,
case verdicts, native proofs, repair ledger và hash-bound final double-check.
Giữ ba hướng chính requirement→BP, requirement→code, gold BP→code riêng nhau.
Pipeline chẩn đoán dùng **BP dự đoán thật**, không fallback gold. Không gán
writer target mới mà chưa có semantic/native evidence.

Commit source/tests/docs trên branch task; ZIP/hash/result.json ngoài Git.
Local controller upload private Kaggle và download lại để kiểm mọi path/hash.
Kaggle tự bung ZIP dưới tên file: `paired-review.zip` cần entry phẳng để
`paired-review/...` trong CSV đúng. Cả index và summary CSV phải được kiểm.

Lượt mở rộng có cap 90 phút, checkpoint định kỳ, lỗi auth/credit thì dừng có
bằng chứng. Bàn giao output thực và phần còn thiếu nếu chưa hoàn tất mốc toàn
corpus. Formal model selection rồi LoRA là phase sau, không thay cho dataset
nghiệm thu đầy đủ.
