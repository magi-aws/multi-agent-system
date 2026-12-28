# Hiện trạng Requirements Understanding

Khảo sát ngày 18/12/2026 (UTC). Theo xác nhận trong phiên làm việc, phạm vi gồm
cả intake hội thoại và intake engine, ưu tiên intake hội thoại. Tài liệu phân
biệt mã đang có, quan sát thực nghiệm và tính năng chưa được kiểm chứng.

## Hai entry point và consumer

```mermaid
flowchart TD
    U[User message and conversation] --> S[AssistantService]
    S --> I[IntakeGraph.interpret]
    I --> M[RequestUnderstanding.analyze: model call]
    M --> P[Parse JSON and verify exact user quotes]
    P --> R[Reconcile durable brief]
    R --> V[Update versioned intake spec]
    V --> A[Select action and assess capability/readiness]
    A --> Q[Clarify / advise / design]
    A --> H[Confirmed handoff to generation]
    H --> E[Engine Workflow._intake]
    E --> C[Catalog facts and unsupported requirements]
    C --> G[Readiness questions or freeze Requirements]
    G --> D[Planner]
    D --> W[Writer bindings and deterministic Terraform renderer]
    W --> K[Configured validation and publication gate]
```

Luồng app bắt đầu tại
[`AssistantService`](../../app/backend/iac_studio/assistant/service.py), đi qua
[`IntakeGraph`](../../app/backend/iac_studio/assistant/intake.py) và
[`RequestUnderstanding.analyze`](../../app/backend/iac_studio/assistant/understanding.py).
Luồng engine riêng nằm tại [`Workflow._intake`](../iac_agent/workflow.py), dùng
[`catalog.INTAKE_PROMPT`](../iac_agent/catalog.py), hoặc các chế độ thử nghiệm
trong [`intake.py`](../iac_agent/intake.py).

Không nên dùng kết quả của engine intake để kết luận chất lượng intake hội thoại:
engine nhận request/answers đã gọn hơn; app phải xử lý lịch sử, câu trả lời ngắn,
chuyển mục tiêu, lời đề nghị của assistant và quyết định thực sự của user.

## Contract hiện tại

App trả JSON gồm `scope`, `intent`, `goal_change`, `goal_source_turn`,
`normalized_request`, `language`, `facts`, `missing_information`, `response` và
`assessment`. Mỗi fact có `name`, `value`, `source_turn`; parser buộc `value`
phải là trích dẫn nguyên văn từ user turn tương ứng. Trích dẫn tồn tại chưa chứng
minh field được diễn giải đúng nghĩa. Assessment gồm `workload`, `profile`,
`blocking_questions`, `capability_gaps`, `assumptions`.

`reconcile` lưu brief có nguồn. `IntakeGraph` tạo spec có revision và SHA-256,
kiểm tra profile/readiness rồi mới handoff. Các consumer chính là router,
readiness gate, requirement ledger và engine delegation. Assumptions chưa được
user xác nhận không phải facts. Contract này chưa có một schema bắt buộc bao phủ
đủ services/region/networking/compute/storage/security/HA/DR/scale/budget.

Engine intake trả `{"facts": {...}, "unsupported": [...]}`. Các facts hiện có:
region, VPC/EC2/S3, CIDRs/subnets, số lượng, instance type, AMI, tên bucket,
versioning và access. `catalog.readiness` đóng băng Requirements cho Planner và
Writer. HA, lifecycle, ngân sách cứng, dịch vụ chưa hỗ trợ phải được giữ như
capability gap/unsupported, không tự thay bằng template nhỏ hơn.

Website là profile riêng có renderer/consumer riêng. Phần catalog isolated
không đại diện đầy đủ cho toàn bộ khả năng website của app.

## Những việc đang dồn vào một model call

Prompt hội thoại yêu cầu cùng lúc: xác định scope/intent; phân giải tham chiếu
trong hội thoại; giữ hoặc thay mục tiêu; tạo normalized request; trích dẫn facts;
phát hiện missing/conflict; đánh giá capability/profile; viết câu trả lời đúng
ngôn ngữ và mức hiểu của người dùng. `RequestUnderstanding.analyze` có tối đa
một schema-repair retry; đây chưa phải extractor → critic → synthesizer.

Engine legacy gộp nhận diện workload, chuẩn hóa literal, hiểu phủ định, phân loại
access, giữ quyết định mới nhất và nhận diện yêu cầu ngoài catalog. Planner và
Writer dùng lại cùng model object trong một Workflow. App và engine có provider
composition root riêng; chưa có registry chọn model độc lập theo từng vai trò.

## Bằng chứng engine đã đo

Vòng GPU ngày 18/12 dùng cùng Qwen2.5-3B-Instruct revision, dữ liệu dev 54 ca,
schema, decoder budget và downstream pipeline. Raw results nằm ở
`.iac-agent/kaggle-prompt-ab-dev-20261218/results/`.

| Phương án | Tổng đạt | Generate đúng | False success |
| --- | ---: | ---: | ---: |
| Prompt legacy | 24/54 | 11/20 | 10 |
| Legacy + LMFE | 27/54 | 11/20 | 10 |
| Chỉ dẫn mới + LMFE | 19/54 | 0/20 | 1 |
| Chỉ dẫn mới + 8 few-shot + LMFE | 31/54 | 10/20 | 4 |

Few-shot cải thiện prompt mới, nhưng chưa đạt điều kiện chọn vì generation giảm
so với control. Không được chỉ dùng tổng pass để che mất regression này. Mỗi
cấu hình ở vòng pilot này mới chạy một lần; chưa đáp ứng yêu cầu ba lần/case
của benchmark mở rộng trong brief.

Các failure mode đã thấy trực tiếp trong completion/artifact:

- Thiếu literal: legacy bỏ instance type/CIDR rồi downstream điền default.
- Hiểu sai scope: chỉ dẫn mới đưa câu nói về mục đích kinh doanh/đào tạo vào
  `unsupported`, dù đó không phải yêu cầu triển khai thêm.
- Bịa giá trị: các đợt concise cũ tự bổ sung CIDR, instance type hoặc tên bucket.
- Bịa evidence: evidence/hybrid cũ tạo trích dẫn không có trong user text.
- Contract: baseline có key không hợp lệ; schema decoding khắc phục format
  nhưng không bảo đảm ngữ nghĩa, đủ facts hay đúng capability.

Vòng follow-up `magi-aws-legacy-fewshot-20261218` giữ nguyên prompt legacy và
chỉ thêm cùng tám ví dụ. Candidate/control được cố định trước khi đọc kết quả
holdout; hai partition 54/90 chạy chung một GPU session để tránh tải lại model,
nhưng được chấm riêng. Không chỉnh prompt sau khi xem holdout.

## Khảo sát 10 prompt hội thoại

Inputs và raw calls nằm trong
[`eval/results/2026-12-18-phase0/survey/`](../eval/results/2026-12-18-phase0/survey/).
Đây là mười prompt thực tế tự soạn, từ mơ hồ đến chi tiết, **không phải log
người dùng production**. Bao phủ workload mơ hồ, S3, VPC, EC2, static site,
dịch vụ/HA/budget ngoài catalog, mâu thuẫn access, phủ định, sửa region và
scale/RPO/RTO/security. Khảo sát dùng nguyên prompt app và cấu hình model
`deepseek-flash`, 4.096 output tokens, timeout 45 giây. Kết quả khảo sát không
được dùng như benchmark ba lần lặp.

Khảo sát đã hoàn tất: 10/10 ca có JSON cuối được parser chấp nhận, với 11 model
calls. Có một completion hết 4.096 token (`SURVEY-10`, finish_reason=`length`),
được schema retry sửa lại. Tổng usage: 21.615 input tokens và 18.845 completion
tokens (bao gồm thinking tokens theo usage của provider). Các số này truy được
về `survey/summary.json` và `survey/calls.jsonl`; không phải số ca đúng ngữ nghĩa.

| Ca | Quan sát cần đưa vào bộ đánh giá |
| --- | --- |
| SURVEY-01 | Nhận ra workload mơ hồ và hỏi một câu tập trung; không tự chọn tài nguyên. |
| SURVEY-02 | Quote hợp lệ nhưng gán tên bucket vào `application` và `private` vào `delivery`; đúng format chưa đủ đúng field. |
| SURVEY-03 | Giữ đúng VPC/subnet/region; đề xuất một AZ trong assumptions, chưa phải user fact. |
| SURVEY-04 | Giữ instance type, isolation và AMI input; có thông tin dẫn nguồn cho các literal chính. |
| SURVEY-05 | Nhận đúng static workload nhưng thêm assumptions về build output/kiến trúc và mức chi phí chấp nhận được. |
| SURVEY-06 | Giữ budget/scale/RDS Multi-AZ, nhưng capability gaps chưa liệt kê rõ hard budget. |
| SURVEY-07 | Chuyển mâu thuẫn public/no-public-IP thành phương án ALB/private subnet chưa được chọn; thiếu biểu diễn conflict rõ ràng. |
| SURVEY-08 | Giữ các phủ định; chuẩn hóa sang SSE-S3 trong normalized request dù user chỉ loại KMS. |
| SURVEY-09 | Sửa region sang Tokyo và giữ tên/versioning trong normalized request; fact list không phản ánh đủ mọi quyết định cũ. |
| SURVEY-10 | Giữ SLA/RPO/RTO/scale trong kết quả cuối, nhưng cần retry do token cap; đề xuất backup/KMS trong assumptions. |

Phân loại lỗi cần đo ở phase 1: field omission, semantic field mismatch,
unsupported assumptions promoted into normalized facts, unresolved contradiction,
and truncation/schema failure. Những assumptions đã được đánh dấu riêng không
được tự động tính là hallucination không đánh dấu; metric cần kiểm tra nơi chúng
được dùng và danh sách assumptions hợp lệ của từng gold case.

## Môi trường và khác biệt với context của brief

- Schema đang dùng là JSON; chưa tìm thấy ontology/XML envelope trong hai
  intake. Cần giữ consumer contract hiện tại khi bổ sung canonical evaluation spec.
- Có Gemini adapter và OpenAI-compatible adapter; chưa có Groq adapter riêng,
  registry vai trò hay vòng xoay key. HTTP transport gửi một lần; workflow sở hữu
  retry hữu hạn. Chưa có ghi nhận rate-limit/backoff theo key trong benchmark.
- DeepSeek key trong env đã được kiểm tra mà không in secret. API models trả
  `deepseek-flash` và `deepseek-v4-pro`; tài khoản báo khả dụng. User cho phép dùng
  DeepSeek khi cloud test. Chưa có Gemini/Groq key hoạt động trong env đã kiểm tra.
- Có source adapter và Compose cho AWS Knowledge/Terraform/AWS API MCP.
  Không được coi server là đang chạy chỉ dựa vào file Compose. Retrieval hiện
  chủ yếu thuộc planner/knowledge, chưa phải grounding bắt buộc cho mọi extraction.
- Terraform CLI hiện là 1.17.2; AWS provider validation trong repo pin 6.36.0.
  `checkov`, `trivy` và `ollama` chưa có binary trên PATH được kiểm tra.
- Docker CLI có, nhưng daemon ở WSL socket không tồn tại khi kiểm tra kể cả
  ngoài sandbox. Chưa thể chạy LocalStack. Đây là điều kiện môi trường, không
  phải bằng chứng Terraform fail hoặc pass.
- Các kết quả Kaggle hiện dùng catalog/HCL validation, không chạy Terraform
  validate, scanner, AWS apply hoặc LocalStack deploy. Các chỉ số ấy phải báo
  `NOT_RUN` với lý do riêng cho tới khi có bằng chứng thực thi.

## Quyết định trước phase đánh giá

Ưu tiên cải thiện hiểu yêu cầu hội thoại, đồng thời đo tác động lên engine.
Dataset mới cần giữ rõ explicit/unknown/conflicting/assumed và nguồn cho từng
field, kể cả khi renderer chưa hỗ trợ yêu cầu đó. Baseline, cache và raw records
phải hoàn thành trước thay đổi thuật toán. Các lần lặp độc lập phải gửi request
độc lập; cache không được tạo ra ba bản sao của cùng một completion.

Không có thay đổi hành vi production nào thuộc khảo sát phase 0. Thí nghiệm
prompt engine trước đó là công việc đã được user yêu cầu riêng và có source
snapshot riêng; không tự động trở thành cấu hình tích hợp được chọn.
