# Task chạy trên VM — pilot dữ liệu cặp gốc

Bạn là Agent A, đang chạy bằng Codex CLI đã login trên VM do user cung cấp.
Thực hiện công việc, không chỉ viết plan. Đọc `docs/data/dataset-builder-task-v1.md`,
`docs/data/dataset-agent-handoff-v1.md` và checklist 40 mục được liên kết ở đó.

## Input và output của lượt chạy

- Repo Git hiện tại là source/task được điều phối local đẩy lên branch riêng.
- Input bank: `/home/ubuntu/magi-dataset-input/source-bank/`. Kiểm
  `content-manifest.json`, đọc `seeds.jsonl`, `index.csv`, `input/`, `code/` và
  `collection-evidence/` để giữ nguyên yêu cầu/code/revisions/licensing.
- Gốc artifact ngoài Git:
  `/home/ubuntu/magi-dataset-artifacts/pilot-20261220-a01/`.
- Viết `progress.json` định kỳ và các checkpoint bất biến. Cuối lượt cần
  `ready-for-review.json` chứa source commit, candidate record hashes, artifact
  paths/SHA256 và số candidate/quarantine, coverage, native checks thực tế.
- Mốc đầu là **64–128 candidate**, không tự mở rộng lên 1.000 trước khi Agent B
  review pilot. Chọn nhiều source/project/architecture; cả TF và CFN, EN và VI,
  gồm hard negatives. Source có yêu cầu gốc là nhánh chính; code-only CFN là
  synthetic augmentation riêng, không giả thành cặp yêu cầu gốc.

## Cách thực hiện

1. Kiểm repo/input/tools, cài dependencies nhỏ đã pin trong
   `experiments/blueprint-dataset/requirements-native.txt` vào venv riêng.
2. Implement pipeline mới dưới `experiments/blueprint-dataset/paired/` hoặc
   helpers có version. Dùng schema/parser hiện có nhưng kiểm giới hạn IR;
   không silently drop property/context để PASS. Giữ riêng teacher context và
   student-visible input. Với cặp gốc, không tự viết lại NL theo code.
3. Bạn có thể trực tiếp biên soạn nhãn với vai trò agent teacher. Ghi
   `agent_authored`, run/model thực và template/augmentation khi có; không giả
   DeepSeek API đã chạy. Không cần tìm/copy API key hoặc Kaggle credential.
4. Tạo gold BP, alignment audit, source-backed/repaired target code có lineage,
   conversations/attachments, plan/checks ngắn và các views đủ ba hướng.
   Không xuất chain-of-thought dài. Code reference ẩn không vào input student.
5. Run native static checks thực trên VM cho target ready, lưu commands/exits/
   hashes. Dùng cached proof chỉ khi đúng code/context/tool versions. Không
   plan/apply AWS. Giữ provider cache ngoài artifact; không tải model weights
   vì VM này không có GPU và disk có giới hạn.
6. Giữ status của pilot là `PENDING_REVIEW`, `training_ready=false`; row có lỗi
   phải quarantine hoặc báo view withheld. Không tự đặt final-double-check PASS.
7. Commit source/tests/docs/manifest không chứa bí mật trên branch task; giữ
   dataset ZIP/raw traces ngoài Git. Bàn giao ZIP/checksum + commit hash để
   điều phối local lấy về rồi upload Kaggle. Không upload từ VM.

Các runner cũ có `/kaggle/working` guard. Tạo runtime profile VM tường minh;
không tạo thư mục giả để lách guard hoặc gỡ toàn bộ checks. Không sửa production
engine/app, không benchmark hoặc LoRA trong task này.

## Kết thúc và lỗi

Lưu `result.json` với completed/pending, số source groups/candidates, paths và
cổng còn thiếu. Nếu gặp hạn mức Codex/network/tool thật, ghi trạng thái và lỗi
đã xác minh rồi để checkpoint cho resume; không giả đã chạy thành công. Không
đổi mô hình/credentials để né approval. Giới hạn điều phối lượt này là 90 phút.
Agent B sẽ dùng context riêng để review toàn bộ và yêu cầu repair, sau đó một
lượt mới double-check mọi nội dung giữ lại trước freeze/benchmark.
