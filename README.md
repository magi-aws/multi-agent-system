# Multi-Agent IaC API

[GitHub Actions của agent](.github/workflows/ci.yml) chạy test và 1.000 ca fixture độc lập, sau đó có thể xuất image `magi/engine` lên ECR. Dùng `bash ci/install.sh` với Python 3.12 trong `.venv` và chạy `make ci`. Xem [cấu hình staging](https://github.com/magi-aws/infra/blob/main/ci/README.md).

[Báo cáo thử prompt Requirements Understanding trên IaCGen](docs/reports/requirements_stage_report.md):
30 ca, ba lần lặp/cấu hình, screening ba model; có raw, CLI tái chạy và biểu đồ.
Đây là benchmark trích xuất yêu cầu, chưa bật cấu hình mới trong pipeline production.

[Danh mục 23 nguồn dữ liệu IaC cho LoRA](docs/data/iac-sources-2026-12-19.md):
dataset, mã mẫu và tài liệu tham chiếu, có revision/license và đề xuất train/eval.


## CloudFormation

Run thành công lưu thêm `template.yaml` và `cfn-lint.json`, tải chung qua `cloudformation.zip`.
Cài `pip install -r requirements-cloudformation.txt` trong môi trường Python riêng rồi thêm thư mục
`bin` đó vào PATH của engine. cfn-lint 1.39.1 (MIT-0, 46 MiB, khoảng 142 MiB cả môi trường)
dùng schema cục bộ theo vùng. Thiếu CLI hoặc hết thời gian sẽ ghi `not validated`.
PyYAML 6.0.5 (MIT, khoảng 3,3 MiB) ghi YAML từ cùng tài liệu đã kiểm tra với Terraform.

- Chọn vùng trong Description khi dùng mẫu. CloudFormation tự đặt tên vật lý cho bucket tự động,
  role và instance profile, không giữ tiền tố Terraform. S3 gộp mã hóa, chặn công khai và versioning.
- Với EC2 cô lập, nhập đúng tên thiết bị gốc của AMI vào RootDevice để mã hóa ổ gốc.
  Quy tắc chỉ tới loopback 127.0.0.1/32 ngăn CloudFormation tự mở toàn bộ chiều ra.
- Web server lấy AMI Amazon Linux 2023 qua tham số SSM, dùng /dev/xvda, gắn policy trực tiếp
  vào role và nối Internet Gateway bằng VPCGatewayAttachment. UserData dùng Base64.
  Khi đổi UserData, CloudFormation có thể khởi động lại máy thay vì tạo máy mới như Terraform.
  Kiểm tra tĩnh không xác nhận tài nguyên thật hoặc chạy bootstrap. Triển khai chỉ dùng Terraform.

## Compose standalone: engine, MCP và observability

Không cần checkout `app` để build/chạy hệ thống:

```bash
cp .env.compose.example .env.compose
make up                  # engine + Terraform MCP + AWS API MCP
make all                 # engine + MCP, bật LangSmith với key đã cấu hình
make engine              # chỉ engine, không kéo dependencies
make mcp                 # hai MCP server
make observability       # bật LangSmith cho engine, không cần DB observability
make langfuse            # tùy chọn legacy: đầy đủ Langfuse local
make terraform-mcp       # mỗi service cũng có target riêng
make aws-api-mcp
make langfuse-clickhouse
make ps
make logs SERVICE=engine
make down                # giữ tất cả volume
```

Engine: http://127.0.0.1:8001/docs. Tracing mặc định dùng LangSmith Cloud.
Các lệnh Make dùng `.env.compose`, hoặc template offline nếu chưa có file đó.
`ENGINE_LLM_PROVIDER=fixture` là mặc định; chỉ cấu hình model trả phí khi chủ động
đặt provider/key trong `.env.compose`. File `.env` chạy Python cũ không tự bật model
cho container. Chỉ engine được build; các MCP/Langfuse dùng image pin sẵn.

Đặt `LANGSMITH_API_KEY` và `LANGSMITH_ENDPOINT` đúng region trong `.env.compose`.
Chọn `LANGSMITH_PROJECT` hoặc cặp `LANGSMITH_AGENT_ID` /
`LANGSMITH_AGENT_ENVIRONMENT` đã đăng ký; không đặt cả hai cách. `make all` và
`make observability` bật `IAC_TRACE_PROVIDER=langsmith`, `IAC_TRACING=1`.
Để giữ tracing khi gọi `make up`, lưu hai giá trị đó trong `.env.compose`.
OTLP dùng các span tường minh của engine; `LANGSMITH_TRACING=false` trong container
ngăn LangGraph tự tạo trace trùng. Khóa chỉ nằm trong runtime env, không vào image.
`infra/.env` không tự được nạp; chỉ chép các biến LangSmith cần thiết.
App kết nối qua mạng `magi-system` và token khớp `IAC_API_TOKEN`.

Tùy chọn legacy `make langfuse` gồm web, worker, PostgreSQL, ClickHouse, Redis và MinIO. Đây là stack local,
không nên chạy thêm một bản đầy đủ nếu máy 4 GB đã có Langfuse. Nếu `infra/` cũ đang
chạy, đổi `LANGFUSE_PORT`, `MINIO_PORT`, `TERRAFORM_MCP_PORT`, `AWS_API_MCP_PORT` trong
file Compose env để tránh trùng cổng. Không tự lấy hoặc thay dữ liệu của stack cũ.
Cần đổi các mật khẩu mẫu trước khi mở dịch vụ ra ngoài. AWS API MCP vẫn chỉ đọc và
chưa có AWS credentials; Knowledge MCP dùng endpoint HTTPS công khai.

Profile mặc định là `catalog`: image chưa kèm Terraform CLI, provider mirror hoặc
lockfile để xác nhận `terraform validate`. Bật profile `terraform` cần cung cấp đủ
các thành phần đó; hệ thống từ chối khởi động nếu thiếu, không báo giả là đã validate.

### Deploy Terraform đã xác minh lên AWS

Deployment bị tắt mặc định. Engine chỉ bật được khi dùng profile `terraform` và có
Terraform 1.10+, provider mirror/lockfile đã mount ở `terraform-tools/`, bucket state
S3 riêng đã bật versioning và đủ bốn cờ Block Public Access, AWS workload identity,
và allowlist account trong `.env.compose`. Dùng tài liệu
[`deployment.md`](docs/deployment.md) để cấu hình IAM và state backend. Khi bật,
Terraform tab trong app tạo plan lưu trên S3; người dùng xem account/region và các
resource action rồi nhập `APPLY` để cho phép apply đúng saved plan. Không tự apply
hoặc tự retry sau lỗi apply; trạng thái chưa rõ yêu cầu đối soát AWS trước khi chạy lại.


API dùng FastAPI và Uvicorn cho pipeline `Planner → Write & Check → Reviewer → Draw`. Orchestrator lưu tiến trình, chờ câu trả lời khi cần và giới hạn hai lượt sửa. Planner chốt yêu cầu, DoD và thiết kế. Writer trả tham số có kiểu, renderer xuất `main.tf`. Reviewer đối chiếu cấu hình đã đọc từ chính file đó với DoD. Lỗi chọn subnet quay về Planner, lỗi tham số quay về Writer. Tool draw.io xuất sơ đồ từ cấu hình đã qua Review. Catalog cũ hỗ trợ VPC/subnet IPv4 cô lập, một EC2 cô lập và một S3 private. Profile web server mới tiếp nhận nhu cầu chạy website, hỏi thông tin thiếu và sinh EC2 public HTTP với SSM; xem [website assistance](docs/development.md#website-server-assistance).

Khi dùng model thật ở `IAC_LLM_CALL_MODE=full` và có cấu hình Terraform/AWS Documentation MCP,
Planner được tự chọn tối đa hai công cụ tra cứu tài liệu chỉ đọc rồi dùng kết quả để chốt thiết kế.
Engine cung cấp danh sách `allowed_responses`. Model chọn một mục, ví dụ `{"lookup":"search_aws_documentation"}`.
Engine tạo truy vấn từ dịch vụ trong yêu cầu đã xác nhận và bỏ công cụ đã gọi khỏi các lựa chọn tiếp theo.
Mỗi tool chỉ gọi một lần, không nhận truy vấn tùy ý từ model; AWS API, shell và thao tác hạ tầng
không nằm trong toolset Planner. Các lệnh vẫn qua giới hạn tool/time của run. Không có MCP thì
workflow cũ tiếp tục chạy; `catalog_fast` bỏ qua planner tool loop.

### Kiểm tra Planner và MCP

Chạy từ repo engine với Python 3.12. Lệnh kiểm tra gọi AWS Knowledge MCP công khai bằng một truy vấn S3 mẫu, dùng model theo kịch bản, không cần AWS key, không gọi model tính phí và không triển khai hạ tầng.

```bash
bash scripts/setup.sh
.venv/bin/python scripts/check-planner-mcp.py
```

Kết quả đạt cần có `reference_received` và `manifest_verified` cùng bằng `true`. Phép thử này dùng URL cố định để kiểm tra kết nối. Khi chạy dịch vụ, đặt `IAC_MCP_AWS_KNOWLEDGE_URL=https://knowledge-mcp.global.api.aws` trong môi trường **engine** và khởi động lại. Với Terraform MCP, dùng `IAC_MCP_TERRAFORM_URL=http://127.0.0.1:8765/mcp` trên host hoặc `http://terraform-mcp:8080/mcp` trong mạng Compose tương ứng. Không cần bật AWS API MCP cho Planner.

CLI `python -m iac_agent.cli` hiển thị trường `mcp` khi có báo cáo tra cứu. `mode=planner` cho biết model được quyền chọn tool, `mode=automatic` là tra cứu do workflow thực hiện. Xem [bài thử riêng cho Qwen trên Kaggle](experiments/kaggle-local-model/README.md#qwen-planner-and-public-aws-knowledge-mcp).

Mở `knowledge.json` trong ZIP của run. `tool_calls` ghi lựa chọn của Planner, `sources` ghi tài liệu và `errors` ghi lỗi theo nguồn. Danh sách lời gọi rỗng nghĩa là model có thể đã chốt ngay. Fixture có thể tra cứu tự động mà không có `tool_calls`. Profile web server đi theo luồng riêng. Một lần sinh mã thành công không chứng minh có tra cứu tài liệu.

[Đánh giá hiện trạng, đối chiếu các nền tảng và kiến trúc/roadmap v2](docs/architecture-v2.md).
Generation hiện vẫn theo catalog bên trên. Nền tảng v2 đã có import Terraform
nhiều file/ZIP, đọc topology, revisions, source/topology diff và xuất bản nháp
qua API/CLI. [Cấu trúc module, cách dùng và quy ước phát triển](docs/development.md).

```bash
# Sau setup, đọc một dự án Terraform có sẵn; không gọi model hoặc AWS.
.venv/bin/python -m iac_agent.projects /path/to/project --out .iac-agent/inspection

# Baseline nội bộ: tạo mới, hỏi lại, từ chối đúng và đọc topology.
.venv/bin/python -m iac_agent.evaluation --cases eval/smoke.json

# Bộ synthetic 1.000 ca, có thống kê theo easy/medium/hard.
.venv/bin/python -m iac_agent.evaluation --cases eval/system-1000.json \
  --out .iac-agent/evaluations/system-1000-fixture-NEW.json --summary-only
```

`eval/system-1000.json` là bộ synthetic regression, không phải benchmark live độc lập;
xem [hướng dẫn và giới hạn](eval/README.md).

Các endpoint mới nằm trong mục **Projects** của Swagger `/docs`. Import chỉ là
phân tích source, chưa phải kiểm chứng Terraform: metadata ghi `NOT_RUN`, ZIP ghi
rõ `DRAFT`. Vòng agent sửa code, MCP và verifier jobs sẽ được nối vào nền tảng này.

## Cài đặt

Sau khi cài `uv`, chạy từ root repo `multi-agent-system/`:

```bash
./scripts/setup.sh
source .venv/bin/activate
```

Script dùng `uv` tạo `.venv` với Python 3.12, cài `requirements.txt` và package của
repo. Chạy lại sẽ dùng môi trường hiện có. Sau đó chạy CLI hoặc API theo hướng dẫn
bên dưới. Các dependency tùy chọn cho Bedrock, LangGraph và Langfuse cài thêm theo
phần cấu hình tương ứng.

## Chạy pipeline độc lập

Từ `multi-agent-system/`, dùng Python 3.12. Chế độ `fixture` mặc định dùng catalog bài mẫu, không cần API key hay Terraform CLI. Lệnh chạy trực tiếp, không mở cổng HTTP hoặc dùng SQLite.

```bash
python3 -m iac_agent.cli 'Tạo S3 private, cần lấy lại file bị ghi đè.'
```

Kết quả là `WAITING_FOR_INPUT` với `topic: region`. Để thử tiếp, gửi lại prompt cùng câu trả lời:

```bash
python3 -m iac_agent.cli 'Tạo S3 private, cần lấy lại file bị ghi đè.' \
  --answer 'region=Singapore' --out .iac-agent/demo-s3
```

Khi `SUCCEEDED`, thư mục mới có `main.tf`, `requirements.json`, `check-report.json` và `architecture.drawio`. Có thể truyền nhiều `--answer TOPIC=VALUE` khi có nhiều câu hỏi. Bỏ `--out` để chỉ xem JSON kết quả. Lệnh dùng cùng cấu hình provider và validator như API. `FAILED` trả exit code `1`, lỗi tham số hoặc cấu hình trả `2`.

## Chạy API

Từ thư mục `multi-agent-system/`, chạy với Python 3.12:

```bash
python3 -m iac_agent
```

Server nghe ở `http://127.0.0.1:8000` và lưu run cùng nội dung artifact trong `.iac-agent/runs.sqlite`. Dùng `--out` của CLI để xuất artifact thành các file local. Chế độ mặc định `fixture` dùng bộ đọc câu mẫu offline. Để dùng từ app local tại origin khác, đặt `IAC_ALLOWED_ORIGIN=http://localhost:5173`. Nếu cấu hình `IAC_API_TOKEN`, các endpoint run và artifact cần header `Authorization: Bearer <token>`. API local dùng một tiến trình trên mỗi database.

Swagger UI: `http://127.0.0.1:8000/docs`. OpenAPI schema: `/openapi.json`.
Trang tài liệu mở được khi bật token; bấm **Authorize** và nhập giá trị
`IAC_API_TOKEN` để gọi các endpoint được bảo vệ.

```bash
curl -sS http://127.0.0.1:8000/api/v1/runs \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: sample-run-1' \
  -d '{"text":"Tạo S3 private, cần lấy lại file bị ghi đè."}'
```

| Endpoint | Dùng khi |
| --- | --- |
| `GET /healthz` | Kiểm tra API đang lắng nghe. |
| `POST /api/v1/runs` | Gửi `{"text":"..."}`. Nhận `202` cùng `run_id`. |
| `GET /api/v1/runs/{id}` | Poll tiến trình. `WAITING_FOR_INPUT` có `question_set`. `SUCCEEDED` có báo cáo và link artifact. `FAILED` có mã lỗi, và báo cáo nếu đã đến Reviewer. |
| `POST /api/v1/runs/{id}/answers` | Gửi `question_set_id`, `expected_run_version` và `answers`. Run tự chạy tiếp. |
| `GET /api/v1/runs/{id}/artifacts/{filename}` | Tải file có tên trong snapshot thành công, hoặc `terraform.zip`. |

Ví dụ gửi câu trả lời từ snapshot `WAITING_FOR_INPUT`:

```json
{
  "question_set_id": "<question_set.id>",
  "expected_run_version": 3,
  "answers": [{"question_id": "region", "value": "Singapore"}]
}
```

Đọc `run_version` từ snapshot mới nhất. Bản câu hỏi cũ trả `409`. App có thể gửi `Idempotency-Key` cho mỗi thao tác ghi để retry an toàn. Artifact gồm Terraform HCL (`main.tf`), yêu cầu và DoD, thiết kế, báo cáo, manifest và `architecture.drawio`. Các run đã hoàn thành trước khi đổi định dạng vẫn trả file đã lưu. [Cú pháp Terraform HCL](https://developer.hashicorp.com/terraform/language/syntax/configuration)

## Chọn provider và workflow

Từ root repo, tạo file cấu hình:

```bash
cp .env.example .env
```

Điền provider, model và API key trong `.env`, rồi khởi động lại API/CLI. Hai lệnh
`python -m iac_agent` và `python -m iac_agent.cli` tự nạp file này. Biến đã export
trong terminal được ưu tiên. `.env` đã nằm trong `.gitignore`.

Ví dụ DeepSeek:

```dotenv
IAC_LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=your-api-key
IAC_VALIDATION=catalog
```

Hoặc Gemini Developer API:

```dotenv
IAC_LLM_PROVIDER=gemini
GEMINI_API_KEY=your-api-key
IAC_MODEL_ID=your-gemini-model-id
IAC_VALIDATION=catalog
```

Thay `your-gemini-model-id` bằng model khả dụng với key của bạn và hỗ trợ JSON
output qua `generateContent`. Gemini yêu cầu chọn model rõ ràng. Key chỉ đặt ở
backend/core `.env`, không đặt trong frontend hoặc gửi trong request của trình duyệt.

`catalog` phù hợp để thử lời gọi model mà chưa cần Terraform CLI. Muốn kiểm tra
bằng Terraform, chọn `IAC_VALIDATION=terraform` và cấu hình mirror/lockfile bên dưới.
`DEEPSEEK_API_KEY`/`GEMINI_API_KEY`/`IAC_LLM_API_KEY` dùng gọi model; `IAC_API_TOKEN` là token bảo vệ
API local, nhập vào nút **Authorize** trong Swagger nếu bật.

| Provider | Cấu hình |
| --- | --- |
| `fixture` | Mặc định, chạy offline. |
| `openai-compatible` | Đặt `IAC_LLM_PROVIDER=openai-compatible`, `IAC_LLM_BASE_URL` là URL gốc của API (ví dụ `https://llm.example.com/v1`) và `IAC_MODEL_ID`. Adapter gọi `POST /chat/completions`. Đặt `IAC_LLM_API_KEY` nếu API dùng Bearer token. Nếu endpoint không hỗ trợ `response_format`, đặt `IAC_LLM_JSON_MODE=0`. Model vẫn cần trả JSON theo schema. |
| `deepseek` | Đặt `DEEPSEEK_API_KEY` và `IAC_LLM_PROVIDER=deepseek`. `IAC_MODEL_ID` mặc định `deepseek-flash`, có thể đổi sang model hỗ trợ JSON mode. [DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/) |
| `gemini` | Đặt `IAC_LLM_PROVIDER=gemini`, `GEMINI_API_KEY` và `IAC_MODEL_ID`. Adapter dùng Gemini Developer API, `generateContent` và `responseMimeType=application/json`. Không cần Google SDK hoặc AWS credentials. [Gemini API](https://ai.google.dev/api/generate-content) |
| `bedrock` | Cài `pip install -r requirements-bedrock.txt`. Đặt `IAC_LLM_PROVIDER=bedrock`, `AWS_REGION` và `IAC_MODEL_ID` là model ID hoặc inference profile hỗ trợ Converse. Dùng AWS credential chain với quyền gọi model. [Bedrock Converse](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-runtime/client/converse.html) |

Các vai dùng adapter chung do cấu hình chọn lúc khởi động. Các adapter nằm trong
`iac_agent/llm/` và tuân theo `Model.generate(prompt, context) -> dict`;
`iac_agent/providers.py` giữ các import cũ hoạt động. Đổi provider không cần sửa
workflow. Adapter xử lý giao thức và JSON; workflow vẫn kiểm tra schema nghiệp vụ.

`IAC_MODEL_TIMEOUT` giới hạn mỗi lời gọi (1–180 giây). Có thể đặt
`IAC_MODEL_MAX_TOKENS=8192` khi cần câu trả lời dài hơn; chọn giới hạn phù hợp với
model và ngân sách. Nếu không đặt, DeepSeek/Bedrock giữ mức 1800 token hiện có,
Gemini và API tương thích dùng mặc định của provider. Gemini có thể tính cả thinking
tokens vào giới hạn đầu ra. Câu trả lời bị cắt hoặc JSON sai không được xem là thành công.
HTTP 408/429/5xx và lỗi mạng được đánh dấu có thể retry; HTTP 401/403 không tự retry.
Workflow sở hữu giới hạn retry, adapter gửi đúng một request mỗi lần gọi.

For the fixed catalog workloads, `IAC_LLM_CALL_MODE=catalog_fast` is an optional
experiment that keeps model intake but derives the allowed design and typed
Terraform bindings deterministically. If a required validator fails, model-based
repair remains enabled. The website profile is unchanged. Compare it with `full`
on the same cases before using it as the default; reports and LangSmith spans record
the selected mode.

`IAC_EC2_ACCESS_POLICY=require_explicit` asks the user about EC2 ingress/outbound
access whenever the request does not specify an isolated or connected design. A
private subnet alone is not treated as an isolation decision. Set
`IAC_EC2_ACCESS_POLICY=assume_isolated` only when that default matches the target
environment. The effective policy is included in reports, traces and checkpoint
signatures.

To compare both modes on the same synthetic cases and create one parent LangSmith
trace per case, configure the engine's live model in `.env` and its LangSmith
destination in `.env.compose` or `infra/.env`, then run:

```bash
.venv/bin/python scripts/compare-llm-call-modes.py --live \
  --out .iac-agent/evaluations/llm-call-modes-NEW.json
```

The default limits are configurable through `IAC_EVAL_MAX_MODEL_CALLS_PER_CASE`,
`IAC_EVAL_MAX_TOOL_CALLS_PER_CASE` and `IAC_EVAL_MAX_SECONDS_PER_CASE`; command-line
options can override them. Set `IAC_MCP_TERRAFORM_URL` and
`IAC_MCP_AWS_KNOWLEDGE_URL` in the environment or engine `.env` when running the
script from the host. When configured, those endpoints are used only for read-only
documentation retrieval. The command disables pricing, never calls the AWS identity
tool, and rejects an existing report path. Live API use may incur charges.

Chọn workflow bằng `IAC_WORKFLOW`. `python` là mặc định. Sau khi cài `pip install -r requirements-langgraph.txt`, đặt `IAC_WORKFLOW=langgraph` để chạy thiết kế của Planner, Write & Check, Reviewer và Export bằng LangGraph. Hai engine dùng chung các node. API lưu checkpoint yêu cầu trong database đang dùng.

Để bật Bedrock Guardrails cho input, cài `requirements-bedrock.txt` và đặt cả `IAC_BEDROCK_GUARDRAIL_ID` lẫn `IAC_BEDROCK_GUARDRAIL_VERSION`, cùng AWS region và quyền `bedrock:ApplyGuardrail`. Có thể kết hợp guardrail với DeepSeek. LangSmith dùng `requirements-observability.txt` và cấu hình tracing ở trên. Langfuse legacy dùng `requirements-langfuse.txt`, key tương ứng và `IAC_TRACE_PROVIDER=langfuse`, `IAC_TRACING=1`. Trace agent/model/tool chứa input/output đã giới hạn và che thông tin nhạy cảm; không thu thập nội dung suy luận ẩn.

## Ước tính chi phí tháng

Mỗi run thành công xuất thêm `monthly-cost.json`: nguồn Terraform theo SHA-256,
giả định sử dụng theo tháng, từng dòng dịch vụ và các khoản chưa tính. Khi bật
AWS Pricing Calculator, workflow tự tính một kịch bản ban đầu. Web có tab
**Monthly cost** để chỉnh mức sử dụng, tính lại và tải báo cáo mới nhất. Các run
cũ có thể mở tab này và tính chi phí mà không cần sinh lại Terraform.

Cài SDK vào đúng môi trường backend, rồi đặt `IAC_COST_PROVIDER=aws-calculator`
và `AWS_PROFILE` trong `.env`. API key DeepSeek/Gemini không dùng để lấy giá AWS.
Hướng dẫn IAM, giới hạn và API: [Monthly cost integration](docs/monthly-cost.md).

## Profile kiểm tra

- `catalog` đọc lại `main.tf`, chạy preflight và các quy tắc DoD trên artifact. Đây là mặc định cho `fixture` và có thể chọn rõ bằng `IAC_VALIDATION=catalog` khi thử model thật.
- `terraform` là mặc định khi dùng model thật. Profile này chặn xuất artifact nếu `terraform init`/`validate` không đạt. Validator dùng AWS provider `6.36.0`, lockfile và filesystem mirror do người vận hành chuẩn bị.
- Báo cáo ghi các kiểm tra được chạy và các mục `SKIPPED`. TFLint, Checkov và smoke test AWS là các mốc tích hợp tiếp theo. Reviewer hiện dùng các quy tắc bắt buộc của catalog cho mạng cô lập, EC2, S3 và yêu cầu đã chốt. Terraform CLI chỉ chạy `init` và `validate`.

Tạo mirror một lần ở môi trường có kết nối mạng, từ thư mục dự án:

```bash
mkdir -p .iac-agent/validator .iac-agent/provider-mirror
cat > .iac-agent/validator/main.tf <<'TF'
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.36.0"
    }
  }
}
TF
terraform -chdir=.iac-agent/validator providers lock
terraform -chdir=.iac-agent/validator providers mirror "$PWD/.iac-agent/provider-mirror"

export IAC_PROVIDER_MIRROR="$PWD/.iac-agent/provider-mirror"
export IAC_PROVIDER_LOCKFILE="$PWD/.iac-agent/validator/.terraform.lock.hcl"
IAC_VALIDATION=terraform python3 -m iac_agent
```

Dùng `IAC_TERRAFORM_BIN` nếu Terraform nằm ngoài `PATH`. Run kiểm tra tĩnh lấy provider từ mirror, dùng thư mục tạm và môi trường subprocess đã lọc.

## Chạy trên máy chủ

Dùng PostgreSQL 17 cho dữ liệu bền vững. Cài `pip install -e '.[postgres]'`.
Chuẩn bị schema `magi_engine`, đặt search_path cho chủ schema và role runtime.
Chạy `python -m iac_agent.migrate` với `IAC_MIGRATION_DATABASE_URL` của chủ schema
trước khi khởi động. Chỉ đặt `IAC_ENVIRONMENT=local` khi chạy migration local
không TLS. Cấp cho engine đúng `IAC_ENGINE_DATABASE_URL` của role runtime.
Staging và production bắt buộc dùng DNS, CA và `sslmode=verify-full`.
Xem [quyền, cấu hình và chuyển SQLite](../app/docs/postgresql.md).
Mỗi tiến trình dùng pool tối đa 8 kết nối. Các worker tranh quyền nhận job
qua khóa giao dịch và lease dựa vào đồng hồ PostgreSQL. Worker mất lease
không thể ghi checkpoint hoặc công bố kết quả. Đặt `IAC_TEST_POSTGRES_URL`
trỏ tới PostgreSQL 17 dùng riêng cho test để chạy lại các ca repository trên cả hai hệ.

Khi thử nhanh không đặt URL, chạy một tiến trình API cho mỗi database SQLite. Đặt `IAC_DATABASE` trỏ đến tệp trên ổ đĩa persistent mà tài khoản chạy dịch vụ có quyền ghi. Đặt `IAC_API_TOKEN` trong cấu hình bí mật của service và cấu hình `IAC_ALLOWED_ORIGIN` nếu frontend gọi từ origin khác. API nghe ở `127.0.0.1`. Đặt reverse proxy HTTPS trên cùng máy trước API nếu cần truy cập từ bên ngoài.

Cài dependency và chuẩn bị mirror cùng lockfile cho đúng nền tảng của máy chủ. Trong service manager, đặt thư mục làm việc là `multi-agent-system/`, chạy `.venv/bin/python -m iac_agent --port 8000`, và cấu hình `IAC_VALIDATION=terraform`, `IAC_PROVIDER_MIRROR`, `IAC_PROVIDER_LOCKFILE` cùng các biến của model đã chọn. Nếu Terraform nằm ngoài `PATH` của service, dùng đường dẫn tuyệt đối trong `IAC_TERRAFORM_BIN`. Sau khi start, gọi `GET /healthz`, rồi thử endpoint run bằng ví dụ S3 ở trên với header `Authorization: Bearer <token>`.

Với gói tải về đã qua profile `terraform`, chạy `terraform init` và `terraform plan` từ thư mục giải nén với AWS credentials và các biến được khai báo trong `main.tf` (ví dụ `ami_id` nếu mẫu EC2 có biến đó). Người dùng xem plan và chạy `terraform apply` trong môi trường đích.

## Test

Chạy unit test của pipeline và adapter độc lập với HTTP server:

```bash
python3 -m unittest discover -s tests -k WorkflowTests -v
python3 -m unittest discover -s tests -k ProviderTests -v
```

Chạy thêm test HTTP local và CLI:

```bash
python3 -m unittest discover -s tests -v
```

Bộ test có luồng HTTP local, create/poll/resume, idempotency, tải artifact, adapter model dùng response giả lập và ca Reviewer chặn cấu hình không đạt DoD.

Thực nghiệm Qwen local trên Kaggle, trace LangSmith trực tiếp và đóng gói bộ 1.000 đề
được mô tả trong [hướng dẫn Kaggle](experiments/kaggle-local-model/README.md).
Phép so sánh bản gốc với LM Format Enforcer và checklist yêu cầu nằm trong
[tài liệu harness](experiments/kaggle-local-model/HARNESS.md), kèm nguồn clone,
commit, cách tái lập và giới hạn của phép đo. Để chạy test CPU cho phần thực nghiệm,
cài thêm `experiments/kaggle-local-model/requirements-test.txt`, rồi chạy
`python3 -m unittest tests.test_kaggle_experiment -v`.
