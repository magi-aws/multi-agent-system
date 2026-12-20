# Blueprint dataset và phân vai LoRA v1

Phạm vi theo yêu cầu ngày 19/12/2026: tạo dữ liệu trước, sàng lọc model trên
đủ ba hướng đánh giá, rồi fine-tune model được chọn bằng LoRA và đo lại. Các job
tạo dữ liệu bằng model, đánh giá và training chạy trên Kaggle hoặc VM Codex CLI
được user cấp thêm ngày 20/12; dataset lưu private trên Kaggle. Source/task trao
đổi qua Git; artifact từ VM được kéo về local rồi upload bằng credential local.
Không chuyển credential local lên VM. Repo giữ code, contract và manifest.

## Vai trò và ranh giới

| Thành phần | Trách nhiệm | Training target v1 | Cách thực thi |
| --- | --- | --- | --- |
| Intake | Đọc hội thoại và code đính kèm, nhận biết create/modify/inspect, trích facts có nguồn, phát hiện thiếu/mâu thuẫn, tạo câu hỏi | Input hội thoại/files → blueprint chung | LoRA `intake`, một call mỗi lượt |
| IaC Builder | Chuyển blueprint đủ thông tin thành kế hoạch triển khai ngắn, file IaC và checklist đối chiếu | Blueprint đã chốt + target format → plan có cấu trúc + files | LoRA `iac`, một call đầu; sửa khi validator trả lỗi |
| Reviewer | Đối chiếu user intent, blueprint và mã; chỉ ra field chưa được hỗ trợ hoặc thay đổi ngoài phạm vi | Chưa quyết định LoRA riêng trước khi có phép đo | Thử prompt riêng trên cùng base, chỉ gọi khi cần |
| Parser/normalizer | Đọc HCL/YAML/JSON, giữ source span và chuẩn hóa resource types/references | Không dùng label LLM thay parser | Code xác định; lỗi parse được giữ là lỗi |
| Gate/validator | Kiểm schema, evidence, conflict, readiness, Terraform/CFN và policy | Không fine-tune để thay kết quả công cụ | Code và công cụ; LLM chỉ đề xuất sửa |
| Orchestrator | Chọn adapter, giữ state/revision, hỏi user và chuyển bước | Không cần LoRA riêng | LangGraph/config; không tự coi đề xuất là user đã chọn |

Sàng lọc hai khả năng riêng: model giỏi intake chưa chắc giỏi sinh IaC. Một
backbone + hai adapter là phương án cần kiểm chứng; nếu một base không đạt cả
hai nhiệm vụ thì báo trade-off thay vì ép dùng một model. Nhiều adapter không
làm reviewer trở thành một nguồn kiểm chứng độc lập với cùng base.

## Blueprint chung

Blueprint giữ resource graph AWS theo loại khái niệm ổn định, thuộc tính, các
quan hệ và constraints. `output_format` là đích mã hóa, không phải service.
Code đính kèm là trạng thái quan sát được; phần user yêu cầu sửa là desired
state. Các dữ kiện có provenance trỏ tới turn/file và quote. Biểu thức chưa
giải được được giữ như biểu thức có ngôn ngữ nguồn, không tự biến thành literal.

Không đoán ngược mọi default trong code thành yêu cầu user. Không biến hidden
intent của benchmark mơ hồ thành facts. Unknowns/conflicts/proposals tách khỏi
facts; đủ thông tin mới mở generation gate. Khi cần tham số hóa, phải nêu rõ
parameter và cách cung cấp, không lấp chỗ thiếu bằng giá trị ngẫu nhiên.

Hai training target:

1. `intake`: `messages + input_files` → `blueprint` (JSON).
2. `iac`: `blueprint + target_format + existing_files` → `implementation_plan`
   ngắn, `files`, `checks`. Plan là các quyết định công khai có thể đối chiếu,
   không yêu cầu ghi chuỗi suy nghĩ nội bộ dài.

Theo làm rõ tiếp theo, dataset phải xuất được ba view: `intake` (prompt →
blueprint), `planning` (blueprint → kế hoạch), `generation` (blueprint + kế
hoạch → files). View Builder gộp planning/generation được giữ để so sánh với
pipeline tách Planner/Writer. Hai adapter ở bảng là phương án khởi đầu cần đo,
không phải kết luận đã chọn trước khi benchmark.

## Dữ liệu và tiêu chí chấp nhận

Luồng chính dùng các cặp **yêu cầu gốc + code tham chiếu → gold blueprint +
audit độ khớp**. Teacher/agent được xem cả hai để làm nhãn; student intake chỉ
nhận yêu cầu và code mà user thực sự đính kèm. Các giá trị code tự chọn không
được tự biến thành yêu cầu user. Cặp không khớp phải sửa hoặc quarantine. Nguồn
chỉ có code được ghi rõ là augmentation tổng hợp. Nhánh compose của notebook
bản 6 thuộc nhóm augmentation; nó không thay thế việc annotate cặp gốc.

Bộ đọc thử đã đăng riêng tại
[CSV và folder preview](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-blueprint-preview-20261220):
8 mẫu agent biên soạn và double-check, hai họ kiến trúc VPC/S3, năm code reference
qua native checks. Bộ này giúp xem schema và chạy thử, chưa đủ độ phủ để train
hay chọn model cuối. Dataset đầy đủ cần mở rộng số nguồn/project độc lập trước
khi tăng biến thể hội thoại, và giữ các biến thể cùng family trong một split.

- Dùng nguồn đã pin revision/license trong danh mục ngày 19/12. Thu seed AWS
  Terraform và CloudFormation; giữ project context, source hash và attribution.
- IaCGen/IaC-Eval cùng các dẫn xuất được đặt trong vùng evaluation. Kiểm trùng
  code và template trước split; giữ mọi paraphrase/ngôn ngữ/biến thể cùng family
  trong một split. Không gọi những ca đã dùng chỉnh prompt là test mới.
- Mỗi seed có thể tạo yêu cầu đầy đủ, thiếu thông tin, mâu thuẫn, sửa quyết định,
  follow-up ngắn, code inspection và code edit. Có tiếng Việt và tiếng Anh.
- Label là đầu ra mong muốn, không phải chỉ một mô tả nhiệm vụ. Tất cả record
  phải qua schema và source/evidence checks; nhãn do model tạo ghi rõ synthetic.
  Nhãn chưa đạt đưa vào quarantine, không tính là train-ready.
- Generator labels giữ đúng format và file boundaries. Validation có trạng thái
  `PASS/FAIL/NOT_RUN`, không đổi `NOT_RUN` thành thành công. Kiểm intent và code
  riêng với kiểm syntax; không coi parse được là triển khai thành công.
- Không đưa `.env` hoặc key vào dataset. User đã bật `DEEPSEEK_API_KEY` trong
  Kaggle Secrets và pilot chạy qua giao diện web đã gọi API thành công. CLI
  không chuyển quyền Secrets sang job; bản tạo nhãn mới cần **Edit → giữ Secret
  được bật → Save Version → Save & Run All**. Không cần thêm hoặc gửi lại key.
  Local chỉ chuẩn bị code và kiểm thử nhỏ; các job tạo dữ liệu, benchmark và
  training chạy trên Kaggle.

## Sàng lọc, training và đo lại

Thứ tự bắt buộc theo xác nhận cuối của user: **hoàn tất dataset → review toàn
bộ dataset một lượt → sửa/lọc và đóng băng split → benchmark chọn model → mới
fine-tune LoRA**. Pilot label/review là kiểm tra quy trình tạo dữ liệu, không
thay cho lần review toàn bộ corpus cuối. Không bắt đầu training trước khi có
báo cáo dataset audit và bằng chứng benchmark model được chọn.

Đóng băng dataset trước khi benchmark. So base + instruction/schema, base +
few-shot và base + verify pass với cùng inputs/gold/decoder budget. Đo từng
nhiệm vụ: field P/R/F1, evidence, false-ready, câu hỏi cần thiết, format/code
validity, intent preservation, latency và token. Prompt/schema parsing lỗi vẫn
được tính; không sửa theo gold sau sinh.

So sánh đủ ba hướng: **yêu cầu → code trực tiếp**, **yêu cầu → blueprint**,
**gold blueprint → code**. Đo thêm pipeline dùng blueprint model thực sự sinh
để xác định lỗi lan truyền. Các hướng chính có trọng số chất lượng ngang nhau;
báo riêng false-ready, code native/requirement pass, sửa ngoài yêu cầu, latency,
token và VRAM. Code không bị chấm theo độ giống chuỗi với một đáp án duy nhất.
Preview nhỏ là development evaluation theo yêu cầu mới; lựa chọn model/LoRA
vẫn phải chờ corpus đầy đủ, double-check và split được đóng băng.

| Hướng đánh giá | Input student được xem | Tiêu chí chính |
| --- | --- | --- |
| Yêu cầu → code | Hội thoại và file user đính kèm | Đủ yêu cầu, đúng region/tham số, qua native checks, không thêm tài nguyên hoặc sửa ngoài phạm vi; hỏi lại khi chưa đủ |
| Yêu cầu → blueprint | Cùng hội thoại/files, không có code đáp án | Facts đúng kiểu và ý nghĩa, evidence, mâu thuẫn/correction, readiness và câu hỏi cần thiết |
| Gold blueprint → code | Blueprint chuẩn và baseline user đính kèm | Sinh mã đúng graph, quan hệ/thuộc tính, giữ baseline, qua native checks |
| Pipeline chẩn đoán | Blueprint model thực sự sinh từ yêu cầu | Tỷ lệ hoàn thành toàn luồng và lỗi truyền từ intake; không thay bằng gold |

Mỗi hướng chính chiếm 1/3 điểm chất lượng. Luôn tách ca đủ yêu cầu và ca cần
hỏi lại; model chỉ hỏi lại mọi ca không được xem là giỏi sinh code. False-ready
và sinh code khi yêu cầu còn mâu thuẫn phải được báo riêng, không che bởi điểm
trung bình. Lựa chọn cuối cần qua gate chất lượng/safety đã chốt trước benchmark
validation; sau đó so chi phí, token, latency và VRAM giữa các cấu hình đạt gate.
Giữ raw outputs, lỗi parser và native logs để kiểm tra cách chấm. Không dùng
độ giống chuỗi code làm thước đo chính.

Chọn open-weight model có thể train dựa vào kết quả validation và giới hạn GPU.
Chỉ sau đó train LoRA, giữ base và prompt làm control, đo lại trên test được
đóng băng. Training loss thấp không đủ chứng minh chức năng tốt hơn. Nếu LoRA
không cải thiện hoặc làm tăng false-ready thì báo kết quả và giữ control.

## Trạng thái

- Đã khảo sát 23 nguồn và lưu metadata/license/revision.
- Kaggle báo còn 22,75 GPU giờ ở snapshot ngày 19/12; cần kiểm tra lại trước
  khi chạy model. Các job nguồn và kiểm tra code của đợt dataset mới dùng CPU.
- Native preflight ngày 20/12 đã hoàn tất: 16/16 project/template tự soạn theo
  cùng graph đều qua kiểm tra native; tổng 48 ca có 36 PASS và 12 WITHHELD.
  Đây là kiểm tra code, chưa phải 36 nhãn hội thoại đạt chất lượng.
- Notebook tạo nhãn đã lưu bản 6, chưa có output corpus mới ở lần kiểm tra
  hiện tại. Kế hoạch là 52 ca pilot, sau đó 412 ca corpus nếu pilot đạt ngưỡng.
  Tất cả vẫn phải qua lượt review dataset cuối trước benchmark.
- Review bổ sung phải phát hiện backend, default biến, policy và ngữ cảnh khác
  có trong code nguồn nhưng chưa được mô tả trong blueprint. Code native PASS
  vẫn chưa đủ để chấp nhận target sinh code thiếu căn cứ yêu cầu.
- Preview tám mẫu đã double-check và đăng CSV/folder trên Kaggle. Notebook
  riêng tư so ba model đang chạy development preview cho đủ ba hướng và pipeline,
  chưa phải benchmark chọn model cuối. Snapshot quota trước lượt chạy này là
  20,78 GPU giờ còn lại, giới hạn lượt chạy hai giờ.
- Chưa có corpus đầy đủ train-ready, chưa chọn model và chưa train LoRA.
  Các bước đó còn thuộc mục tiêu đang thực hiện.
