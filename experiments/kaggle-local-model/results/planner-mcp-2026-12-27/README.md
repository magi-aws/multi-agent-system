# Kiểm tra Planner với Qwen và AWS Knowledge MCP ngày 27/12/2026

**Kết luận** — Qwen chọn được tool tra tài liệu với giao thức mới. Chưa đủ bằng chứng dùng Qwen 3B cho bước chốt thiết kế trong production.

## Kết quả sau khi giới hạn token

[Kernel CPU mới](https://www.kaggle.com/code/phanmnhtn/magi-planner-constrained-20261227) dùng cùng model và ba cấu hình. [Báo cáo](constrained.json) ghi nhận **6/6** lần gọi AWS Knowledge MCP thành công và **6/6** thiết kế qua validator của engine. Giao thức trước ràng buộc đạt 1/6 thiết kế. [Kết quả bổ sung trên T4](before-t4.json) của giao thức cũ cũng có 6/6 lỗi tham số.

Bản mới rút tài liệu gửi lại model xuống tối đa 900 ký tự và dùng `prefix_allowed_tokens_fn` giới hạn JSON theo các lựa chọn engine cấp. Model được chọn tra cứu hoặc chốt thiết kế ở bước đầu. Sau khi gọi tool duy nhất, chỉ còn một lựa chọn hợp lệ là thiết kế đã xác định. Kết quả đo tính hợp lệ của giao thức trong tập lựa chọn đóng. Không thể suy ra model hiểu đủ tài liệu, tự thiết kế được hạ tầng mới, hay đủ chất lượng để triển khai. Không tách được tác động của từng thay đổi trong hai thay đổi cùng lúc. Lần này dùng tối đa 129 token, 180 giây mỗi lượt trên CPU. Không dùng DeepSeek.

## Hai lần đo trước ràng buộc

Hai kernel riêng tư trên Kaggle CPU dùng cùng Qwen2.5-3B-Instruct, revision `aa8e72537993ba99e69dfaafa59ed015b17504d1`, FP32, greedy, tối đa 512 token và 180 giây mỗi lượt sinh. Mỗi phiên chạy ba cấu hình tổng hợp hai lần. Bản mặc định cho phép tự chọn. Bản có chỉ dẫn yêu cầu tra cứu trước. Mỗi ca chỉ có một tool khả dụng. Không gộp các lần này thành sáu workload độc lập.

| Lần chạy | Gọi thành công AWS Knowledge MCP | Thiết kế được engine chấp nhận ngay |
| --- | ---: | ---: |
| [Giao thức cũ](https://www.kaggle.com/code/phanmnhtn/magi-planner-cpu-20261227), mặc định | 0/3 | 0/3 |
| Giao thức cũ, có chỉ dẫn | 0/3 | 0/3 |
| [Chọn từ danh sách](https://www.kaggle.com/code/phanmnhtn/magi-planner-choices-20261227), mặc định | 3/3 | 1/3 |
| Chọn từ danh sách, có chỉ dẫn | 3/3 | 0/3 |

- Trước khi sửa, model chọn đúng tên tool nhưng thêm tham số trong cả 6 lượt. Engine từ chối với `TOOL_ARGUMENTS_INVALID`. Chưa có truy vấn nào được gửi đi.
- Sau khi sửa, model chọn `{"lookup":"search_aws_documentation"}` hợp lệ trong cả 6 lượt. Worker tự tạo câu tìm từ các dịch vụ đã chốt và gọi MCP công khai. Mỗi lượt nhận được kết quả thật.
- Với prompt mặc định, S3 Tokyo có versioning trả thiết kế hợp lệ. Ở cả hai phiên bản prompt, VPC hai subnet và EC2 kèm S3 trả JSON dở dang khi chép lại nội dung tài liệu. Ca S3 có chỉ dẫn trả `action=lookup` thay vì `final`. Cả năm bị chặn với `MODEL_OUTPUT_INVALID`. Chưa đo được tác động riêng của thời gian chờ hoặc giới hạn token.
- Đây là phép thử riêng bước Planner với yêu cầu và thiết kế cho phép đã xác định từ catalog. Không có retry, intake, Writer, Terraform apply, SageMaker hay kiểm thử chọn giữa nhiều nguồn. Không dùng kết quả này để suy ra tỷ lệ thành công của ứng dụng. Phép đo tiếp theo ở đầu báo cáo kiểm tra hai thay đổi này.

[Phản hồi trước sửa](before.json) và [phản hồi sau sửa](after.json) lưu quyết định của model. Đã bỏ phần trích tài liệu công khai trong bốn phản hồi JSON dở dang sau khi kiểm tra file gốc. Kiểm tra lại từ thư mục engine bằng các lệnh sau. Kết quả phân loại từ bản rút gọn khớp với bản gốc.

```bash
dir=experiments/kaggle-local-model
.venv/bin/python "$dir/verify_planner.py" "$dir/results/planner-mcp-2026-12-27/before.json"
.venv/bin/python "$dir/verify_planner.py" "$dir/results/planner-mcp-2026-12-27/after.json"
.venv/bin/python "$dir/verify_planner.py" "$dir/results/planner-mcp-2026-12-27/constrained.json"
```
