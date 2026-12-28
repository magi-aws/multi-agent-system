# Task Agent B — verify toàn bộ corpus và double-check sau sửa

Bạn kiểm chứng dữ liệu của Agent A. Verdict của creator hoặc một cờ PASS chung
không thay cho việc review của bạn. Làm trong `multi-agent-system/`, đọc:

1. [Brief chung](dataset-agent-handoff-v1.md).
2. [Checklist máy đọc được](../../experiments/blueprint-dataset/dataset-quality-checklist-v1.json).
3. Contract/parser/native tools và **source snapshot đúng version** dùng tạo batch.
4. Candidate manifest, raw source/request/code, lineage và case-level evidence.

## Thực hiện

1. Pin batch và kiểm hash trước khi review. Ghi rõ reviewer/model/run/context;
   không gọi agent/machine review là human gold. Không cho creator đổi snapshot
   đang xét và giữ nguyên schema chỉ để tăng acceptance.
2. Viết/chạy verifier theo checklist, xuất **một verdict cho từng record và
   từng task view áp dụng**. Review semantic mọi row, không chỉ lấy vài mẫu.
   Structural PASS là điều kiện cần, không phải verdict semantic cuối.
3. Đọc yêu cầu gốc + code tham chiếu + gold blueprint. Kiểm hai chiều: unmet
   requirements và extra behavior. Kiểm facts có đúng nghĩa/typed value/source,
   không lấy code implementation choices thành user facts hoặc baseline chưa
   được user chấp nhận. Review cả ca đủ thông tin và ca phải hỏi lại.
4. So code target với cả yêu cầu và blueprint. Kiểm relations/multiplicity,
   parameters, region, defaults/policies/backend, resource ngoài yêu cầu và
   preservation **toàn bộ context baseline** ngoài phần được sửa. Không chỉ
   so các resource attrs mà bỏ qua variables/provider/outputs.
5. Chạy native static checks trên VM hoặc Kaggle bằng provider/toolchain đã pin và
   allowlist. Không deploy AWS. Ví dụ `terraform validate` có thể PASS nhưng
   target S3 dùng `Disabled` thay vì `Suspended` vẫn không đạt nghĩa của ca edit.
   Ghi `NOT_APPLICABLE` có căn cứ khi ca blocked không có code; không đổi
   `NOT_RUN` hoặc lỗi tool thành PASS.
6. Báo A sửa theo record/path/issue/evidence. Bạn không sửa ngầm input/gold và
   tự phê duyệt. Nhận revision mới, kiểm lại các thay đổi theo hash mới.
7. Khi sửa xong, mở context mới hoặc giao reviewer khác để **double-check mọi
   record/task view giữ lại**, kể cả các row đã PASS trước đó. Tạo
   `final-double-check.json` pin nội dung cuối. Một repair sau đó làm verdict
   của row đó hết hiệu lực cho đến khi được kiểm lại.
8. Chỉ khi tất cả record giữ lại qua gates mới kiểm group/splits và freeze.
   Các bản dịch, sửa nhỏ, cross-format cùng family không được lọt qua các
   split. Source benchmark/dev/test và hai preview family không được dùng làm
   untouched test. Kiểm coverage thực sau group; báo thiếu thay vì lấp bằng
   paraphrase. Không tự benchmark/train để thay cho chất lượng dataset.
9. Bàn giao ZIP/checksum/source commit cho điều phối local để upload. Kiểm gói
   publish private trên Kaggle bằng download lại: row counts, mọi
   file/hash, CSV paths, các task views, source/licensing/provenance. Xử lý cả
   ZIP nguyên và ZIP bị Kaggle tự bung. Không đưa cache/weights/Secrets vào gói.
   Không yêu cầu chuyển Kaggle credential lên VM; dữ liệu trao đổi bằng
   artifact riêng, source trao đổi qua Git branch.

## Các lỗi phải chủ động bắt

- Source gốc nói tạo tài nguyên nhưng code chỉ reference/backend, hoặc bỏ hẳn.
- Quote sai turn/file, quote paraphrase, JSON pointer sai, quote boolean ở chỗ
  không chứng minh property, hoặc source code ẩn lọt vào student input/evidence.
- Mâu thuẫn chưa chốt vẫn `ready=true`; user chưa chọn format nhưng model tự
  chọn; assistant proposal bị coi là yêu cầu; bắt hỏi literal của parameter đã
  được user cho phép; bắt fixed region cho mọi ca.
- Native auxiliary S3 resources bị bịa thành type ngoài canonical contract.
- Provider/default/policy/context không được biểu diễn, code-only case giả
  làm yêu cầu thật, fragment giả làm complete project.
- Source/graph/cross-format duplicate đổi ID/region vẫn lọt qua split.
- Sửa baseline ngoài phạm vi; orphan/duplicate helpers; code native PASS nhưng
  không thực hiện đủ yêu cầu. Các parser/profile chưa hỗ trợ phải báo rõ,
  không kết luận mọi code tương đương đều sai chỉ vì checker hạn chế.
- CSV/folder đẹp nhưng training JSONL leak gold, bỏ hard negatives, trùng ID,
  hoặc không còn cùng bản đã review.

## Bàn giao bắt buộc

`case-review.jsonl`, `dataset-audit.json/.md`, `source-context-audit.json`,
`construction-recheck-manifest.json`, `final-double-check.json`, coverage và
duplicate/split reports; sau gates mới có `frozen-manifest.json` cùng content
hashes/URLs/versions. Mỗi check có PASS/FAIL/PENDING/N/A, lý do và evidence.

Nếu checklist chưa đủ tooling hoặc IR không biểu diễn được một yêu cầu, bổ
sung verifier/contract có version hoặc withhold đúng scope. Không giả đủ
coverage; không tự hạ cổng nghiệm thu. Kết quả partial ghi chính xác phần đã
duyệt, phần pending/quarantine và lý do; `training_ready` vẫn false khi corpus
chưa hoàn tất nghiệm thu. Tập trung làm dữ liệu đủ tin cậy để phase sau có
thể chọn model trên cả ba hướng, rồi mới LoRA.
