# Task Agent A — tạo dataset yêu cầu / blueprint / IaC

Bạn phụ trách tạo corpus ứng viên, không tự duyệt thành phẩm của mình.
Làm trong `multi-agent-system/`. Đọc trước:

1. [Brief chung](dataset-agent-handoff-v1.md).
2. [Checklist](../../experiments/blueprint-dataset/dataset-quality-checklist-v1.json).
3. `experiments/blueprint-dataset/{README.md,blueprint_data.py,collect.py,targets.py,recheck.py}`.
4. `docs/data/blueprint-lora-plan-v1.md` và `experiments/blueprint-dataset/pipeline-plan.json`.

## Việc cần thực hiện

1. Lấy source bank private
   `phanmnhtn/magi-aws-iac-source-bank-20261220`, đối chiếu source hashes và
   provenance. Đây là 64 cặp Terraform yêu cầu/code + 14 CFN code-only, chưa
   có nhãn được duyệt. Mở rộng nguồn độc lập nếu coverage còn thiếu.
2. Viết pipeline annotate **yêu cầu gốc + reference code → gold blueprint +
   source alignment**. Giữ nguyên cặp gốc. Teacher được xem reference;
   student chỉ thấy hội thoại và file user thực sự đính kèm. Không dùng nhánh
   compose từ code để giả là annotation yêu cầu gốc.
3. Đối chiếu facts với yêu cầu và hành vi code. Defaults/metadata/backend hay
   policy không được tự biến thành user facts. Reference không khớp phải có
   repair lineage hoặc quarantine. Giữ code gốc riêng với target code đã sửa.
4. Tạo EN/VI, đủ bảy scenario hội thoại chính và code inspection trong brief.
   Code-only/translation/paraphrase/
   authored data có origin riêng và cùng source family với bản gốc. Ưu tiên
   dữ liệu intake hội thoại; giữ mapping tương ứng cho intake catalog.
5. Xuất pilot 64–128 ứng viên theo đúng CSV/folders/JSONL trong brief. Gắn
   `PENDING_REVIEW`, không tự đặt `training_ready=true`. Triển khai structural
   checks và chạy materialization/native checks trên VM hoặc Kaggle; lưu bằng chứng.
6. Gửi Agent B snapshot bất biến cùng manifest hashes. Sau verdict, sửa sang
   revision mới, ghi diff/reason và đưa lại B. Giữ những ca chưa đạt ngoài
   accepted views; không lặng lẽ bỏ chúng khỏi thống kê thất bại.
7. Sau khi pilot được review, mở rộng có budget hướng tới mốc trong brief.
   Chỉ mở rộng batch khi các lỗi contract/grounding đã được sửa; không nhân
   hàng nghìn lỗi giống nhau. Giao bản partial nếu chưa đủ số nguồn/coverage.

Mỗi row ready phải có reference code đúng và đủ context. Row create/modify blocked có target
`needs_clarification/files={}` ở views sinh code, không có file code vật lý.
Plan là decisions/bindings/checks ngắn có thể kiểm, không phải chain-of-thought.
Inspect-only có writer view N/A được định nghĩa trước, không bịa clarification.

## Phạm vi code và phối hợp

Ưu tiên code mới tại `experiments/blueprint-dataset/paired/`, prompts, exporters
và tests của builder. Agent B sở hữu verifier/audit. Thống nhất contract version
trước khi đổi file chung, không ghi đè snapshot B đang review. Không sửa app/
engine production hoặc các notebook preview/benchmark của phiên hiện tại.

DeepSeek Secret đã tồn tại trong editor; không xin giá trị key. Nếu job CLI
không có grant, giao notebook private đã chuẩn bị đầy đủ kèm bước web-editor
cần thiết, không retry CLI để mong Secret tự chuyển qua. Dùng giới hạn pilot
và batch trong brief; ghi số call/token/retry thực. Dùng Codex CLI đã login trên
VM để tạo nhãn nếu không có API key tại VM; ghi đúng origin/run. Không chuyển
credential local. Không chạy inference ở máy local hiện tại.

## Bàn giao bắt buộc

- Code pipeline + prompt/schema/tool versions và checks đã chạy.
- URL/version Kaggle, batch/candidate manifest có hashes và raw calls không key.
- Dataset đọc được: `index.csv`, input/blueprint/plan/code/review theo ID.
- `source-alignment.jsonl`, source-context flags với lý do từng seed.
- Số nguồn, split groups dự kiến, candidates/quarantine, coverage và phần thiếu.
- Danh sách repair theo revision để Agent B double-check, chưa freeze/train.
- Commit source trên branch task; ZIP artifact/checksum nằm ngoài Git để điều
  phối kéo về local rồi upload Kaggle bằng credential local.

Không kết thúc bằng một kế hoạch chưa chạy rồi gọi là corpus đã tạo. Không
chọn model hay fine-tune trong task này; nghiệm thu của bạn là corpus ứng viên
có thể tái tạo và kiểm chứng độc lập.
