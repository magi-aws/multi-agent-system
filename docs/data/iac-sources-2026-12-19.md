# Nguồn dữ liệu IaC cho một model nền và các LoRA theo nhiệm vụ

Kiểm tra ngày **19/12/2026 UTC**. Đã tìm và đối chiếu metadata của **23
dataset/repository**: dataset card, revision/commit, license công bố và tài liệu
nguồn. Có **72 bản chụp metadata/card/license**, khoảng 1,48 MB, lưu trong
[`eval/data-sources/2026-12-19/`](../../eval/data-sources/2026-12-19/).
Mỗi artifact có URL và SHA-256 trong
[`manifest.json`](../../eval/data-sources/2026-12-19/manifest.json).

Đây là danh mục nguồn, **chưa phải tập train đã làm sạch**. Số lượng record dưới
đây lấy từ công bố của tác giả ở revision đã lưu; chưa tải toàn bộ row, kiểm đếm
lại hay chạy validation độc lập. Chưa huấn luyện model hoặc gọi teacher trả phí.

## Chọn dữ liệu theo nhiệm vụ

| Adapter / mục đích | Input → output cần có | Các nguồn tìm được giúp gì |
| --- | --- | --- |
| Intake | Hội thoại/yêu cầu → canonical spec có evidence, unknowns, conflict, câu hỏi | Ambig-IaC cho tình huống mơ hồ; các cặp NL–IaC là seed để gắn nhãn spec. Chưa có nguồn nào dưới đây cung cấp sẵn toàn bộ contract intake của repo. |
| Sinh IaC | Yêu cầu/spec → project Terraform hoặc CloudFormation | terraform-multicloud và module/examples có license, giữ sibling files/context. |
| Sửa IaC | Mã hiện tại + yêu cầu thay đổi → mã sau sửa | IaCEdit, Multi-IaC-Eval, nhưng giữ các benchmark làm evaluation ở lượt đầu. |
| Review | Mã + kết quả công cụ → findings có bằng chứng / bản sửa | terraform_sec sau khi lọc lỗi scan; Checkov fixtures, TerraGoat như ví dụ lỗi có nhãn. |
| RAG | Câu hỏi → tài liệu/schema theo version | AWS CloudFormation resource reference, AWS Well-Architected, Terraform AWS provider docs. Không tự biến nội dung docs thành gold yêu cầu user. |

## Dataset nghiên cứu và tập instruction

| # | Nguồn | Nội dung / quy mô công bố | License công bố | Cách dùng đề xuất |
| --- | --- | --- | --- | --- |
| 1 | [SASVAAI/terraform-multicloud](https://huggingface.co/datasets/SASVAAI/terraform-multicloud) | 78.912 cặp NL → HCL, từ 25.264 repo; train 74.909, validation 4.003. Lane `aws`: 45.123 train và 2.337 validation. | Dataset CC-BY-4.0; code giữ license của từng repo/row. | **Ứng viên train generator ưu tiên** sau audit; chưa có gold intake. |
| 2 | [TerraDS v2](https://zenodo.org/records/20339474) | Metadata và HCL của 82.749 repo, 394.004 module. Snapshot v2, cutoff 01/2026. | Metadata CC-BY-4.0; code theo license nguồn. | Corpus mở rộng, chọn AWS và giữ nguyên module. Không có cặp user request/spec. |
| 3 | [IaC-Eval](https://huggingface.co/datasets/autoiac-project/iac-eval) | 458 bài AWS Terraform, prompt, intent, Rego và reference HCL. | Dataset CC-BY-4.0; framework có license riêng. | **Giữ đánh giá**, không đưa benchmark vào train. Không cộng các config/mirror thành số bài độc lập. |
| 4 | [Ambig-IaC](https://huggingface.co/datasets/znyang/ambig-iac) | 300 yêu cầu mơ hồ; có prompt gốc, detailed intent, HCL, Rego và plan JSON. **Dẫn xuất từ IaC-Eval**. | Card ghi MIT; đồng thời cần giữ provenance/terms upstream IaC-Eval. | **Ưu tiên nghiên cứu intake/clarification**, giữ evaluation. Không lấy hidden intent làm facts đã được user nói. |
| 5 | [IaCGen / DPIaC-Eval](https://github.com/Tianyi2/IaCGen) | 153 prompt CloudFormation ở bản CSV repo đã dùng; yêu cầu và template tham chiếu. | Repo Apache-2.0. | **Giữ đánh giá**; 30 ca hiện có đã được dùng screening/validation, không dùng làm train hoặc test mới. |
| 6 | [AmazonScience/Multi-IaC-Eval](https://huggingface.co/datasets/AmazonScience/Multi-IaC-Eval) | CSV gồm 263 CloudFormation + 446 Terraform = 709 bài sửa; có mã trước, utterance, mã sau. Card còn dẫn tới bộ CDK riêng. | **CC-BY-NC-4.0**. | Nhánh benchmark/research riêng; không trộn mặc định vào tập train dùng thương mại. |
| 7 | [xingw3456/IaCEdit](https://huggingface.co/datasets/xingw3456/IaCEdit) | Release hiện tại **1.000 task test**, 500 CFN + 500 Terraform; positive/negative responses, checks, provenance. | `other`: source-specific upstream licenses; có `LICENSES.md`, `sources.jsonl`, thư mục licenses. | Evaluation sửa mã/preference; **không nhầm release test với tập train 12.000 task được nhắc trong lịch sử**. |
| 8 | [galcan/terraform_sec](https://huggingface.co/datasets/galcan/terraform_sec) | Card công bố 62.406 project, code → báo cáo tfsec; 43.575 secure và 18.831 insecure. | Card ghi Apache-2.0; cần truy vết quyền của code gốc. | Ứng viên review **chỉ sau khi lọc nhãn lỗi, kiểm nguồn và scan lại**. |
| 9 | [PIPr](https://zenodo.org/records/10173400) | Metadata PL-IaC: CDK, CDKTF, Pulumi; paper công bố 37.712 program. Có bản sao 7.104 repo được phép phân phối lại. | Database ODC-By v1.0; code có license riêng. | Nguồn mở rộng CDK/Pulumi, ít sát Terraform HCL ở vòng đầu. |
| 10 | [CloudEval-YAML](https://github.com/alibaba/CloudEval-YAML) | 337 bài nền, ba cách diễn đạt thành 1.011 prompt; Kubernetes, Envoy, Istio, có reference và unit-test scripts. | Repo MIT; giữ attribution nguồn của từng bài khi tái sử dụng. | Benchmark phụ nếu mở rộng cloud-native; **1.011 không phải 1.011 kiến trúc độc lập**. |
| 11 | [DevOps & Cloud Instruction](https://huggingface.co/datasets/bernabepuente/devops-cloud-instruction-dataset) | Card công bố 99 cặp tổng quát DevOps/cloud, do model sinh; không có canonical spec intake. | Card MIT. | Ưu tiên thấp, chỉ xem thử; không dựa điểm do model tự chấm để coi là gold. |

Các điểm đáng chú ý khi đọc kỹ card:

- **terraform-multicloud:** mã do người viết, nhưng `instruction`/`input` được
  teacher model sinh từ đáp án. Một pair chỉ chứa một file `.tf`; validation
  được thực hiện ở **module directory** có sibling files, còn những sửa cú pháp
  cũ trong thư mục validation tạm không được đưa vào output phát hành. Vì vậy
  không nên coi mọi row là project độc lập chạy được. Card công bố đã loại
  signature trùng IaC-Eval; vẫn cần tự kiểm tra exact/near-duplicate theo các
  benchmark và nguồn mẫu của dự án. Dataset dẫn xuất từ **TerraDS**, nên không
  coi hai nguồn là hai corpus độc lập khi trộn.
- **terraform_sec:** phần limitations ghi khoảng **5.243 scan timeout được coi
  là secure**. Phải đổi thành unknown hoặc loại bỏ trước training; scan không ra
  finding không đồng nghĩa chứng minh an toàn. Card có cả file complete và hai
  file secure/insecure: không concatenate cả ba rồi báo gấp đôi số mẫu. Tránh
  chỉ random-split theo row khi cùng project/repo có thể xuất hiện nhiều nơi.
- **Ambig-IaC:** prompt ngắn cố tình giấu chi tiết của detailed intent. Huấn
  luyện `prompt ngắn → toàn bộ intent ẩn` sẽ khuyến khích điền yêu cầu chưa được
  xác nhận. Với intake, chỉ facts có evidence từ input mới vào spec; phần còn
  lại phải là unknown/question/proposal hoặc được user bổ sung ở lượt sau.
- **IaCGen / IaC-Eval / Ambig-IaC:** IaCGen có acknowledgment IaC-Eval;
  Ambig-IaC nói rõ được xây từ IaC-Eval. Chưa kiểm chứng toàn bộ quan hệ trùng
  của IaCGen, nên giữ chúng ở vùng evaluation và kiểm overlap trước mọi split.
- **IaCEdit / Multi-IaC-Eval / mã mẫu:** nhiều edit có thể cùng xuất phát từ một
  template. Giữ mọi biến thể cùng template/kiến trúc ở cùng split, kể cả template
  đó xuất hiện dưới URL khác trong một corpus GitHub.

## Repo mã mẫu và dữ liệu kiểm tra

Đây là **12 repo**, không phải 12 dataset độc lập đã gắn nhãn NL–spec.
Commit và license snapshot của từng repo đều có trong manifest.

| # | Nguồn | Giá trị cho pipeline | License repo công bố | Vai trò đề xuất |
| --- | --- | --- | --- | --- |
| 12 | [terraform-aws-vpc](https://github.com/terraform-aws-modules/terraform-aws-vpc) | VPC, subnet, routing/NAT và examples | Apache-2.0 | Seed yêu cầu/networking, giữ inputs và phụ thuộc module |
| 13 | [terraform-aws-eks](https://github.com/terraform-aws-modules/terraform-aws-eks) | EKS và cấu hình liên quan | Apache-2.0 | Seed Kubernetes-on-AWS, sau nhóm AWS cơ bản |
| 14 | [terraform-aws-s3-bucket](https://github.com/terraform-aws-modules/terraform-aws-s3-bucket) | S3, policy, versioning, lifecycle và examples | Apache-2.0 | Seed storage/security |
| 15 | [terraform-aws-rds](https://github.com/terraform-aws-modules/terraform-aws-rds) | RDS, subnet/parameter groups và examples | Apache-2.0 | Seed database/HA, phân biệt subnet group và Multi-AZ |
| 16 | [terraform-aws-ec2-instance](https://github.com/terraform-aws-modules/terraform-aws-ec2-instance) | EC2 và inputs/outputs/examples | Apache-2.0 | Seed compute/AMI/access |
| 17 | [AWS EKS Blueprints](https://github.com/aws-ia/terraform-aws-eks-blueprints) | Pattern triển khai EKS và thành phần phụ trợ | Apache-2.0 | Kiến trúc nhiều module, không xem như cặp SFT sẵn |
| 18 | [AWS CloudFormation templates](https://github.com/aws-cloudformation/aws-cloudformation-templates) | Templates nhiều dịch vụ AWS | Apache-2.0 | Seed CFN; đối chiếu với benchmark trước khi lấy train |
| 19 | [AWS CDK examples](https://github.com/aws-samples/aws-cdk-examples) | Ví dụ CDK bằng nhiều ngôn ngữ | Apache-2.0 | Nhánh CDK tương lai |
| 20 | [Pulumi examples](https://github.com/pulumi/examples) | Ví dụ AWS và nhiều cloud bằng ngôn ngữ lập trình | Apache-2.0 | Nhánh Pulumi tương lai; lọc AWS nếu mục tiêu là AWS |
| 21 | [TerraGoat](https://github.com/bridgecrewio/terragoat) | Terraform **cố ý có lỗi bảo mật** | Apache-2.0 | Negative examples cho reviewer; không coi là mã chuẩn generator |
| 22 | [Checkov](https://github.com/bridgecrewio/checkov) | Rules và test fixtures để kiểm cấu hình | Apache-2.0 | Tạo nhãn có rule ID + phiên bản công cụ; phân biệt passed/failed fixture |
| 23 | [Terraform AWS provider](https://github.com/hashicorp/terraform-provider-aws) | Docs, ví dụ resource/data source và provider implementation | MPL-2.0 | Grounding/reference theo version; không gán mọi ví dụ là yêu cầu user |

Với các repo module, nên dùng examples và đọc cả `variables.tf`, `outputs.tf`,
`versions.tf` cùng các dependency. Một module library có nhiều option không
tương đương một workload cần bật tất cả option. Những template tham chiếu có
VPC/KMS/IAM do triển khai bổ sung cũng không chứng minh user đã yêu cầu chúng.

## Tài liệu chính thức bổ sung cho RAG

Hai nguồn này được mở và kiểm tra nội dung, **không tính vào 23 snapshot repo/
dataset** và chưa thu thành corpus training:

- [AWS CloudFormation resource/property reference](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-template-resource-type-ref.html):
  schema resource và property để kiểm field, required values, kiểu dữ liệu.
- [AWS Well-Architected Framework](https://docs.aws.amazon.com/wellarchitected/latest/framework/framework.html):
  câu hỏi và trade-off cho reliability/security/cost. Best practice là gợi ý
  thiết kế, không phải evidence cho việc user đã chọn một kiến trúc.

## Tập dữ liệu nên làm trước

Đề xuất thiết kế pilot, **chưa phải số mẫu đã tạo**:

1. **Giữ vùng evaluation riêng trước.** IaCGen đã dùng, IaC-Eval và các dẫn xuất
   được đánh dấu không thu vào train mặc định. Tách theo repository/template/
   architecture family trước khi paraphrase hoặc dịch. Chọn một test mới sau
   khi đã đóng băng quy tắc chống overlap; không gọi các ca đã xem là unseen.
2. **Audit generator corpus trước khi lấy số lượng lớn.** Lấy một batch nhỏ
   AWS từ terraform-multicloud, giữ `repo`, `license`, `file_path`, signature,
   revision nguồn. Kiểm NL có thật sự mô tả output, output có thiếu file/context,
   provider version, deprecated syntax và nhãn chất lượng. Cần lấy lại sibling
   context nếu pair đơn file phụ thuộc vào chúng.
3. **Tạo nhãn intake riêng từ seed phù hợp.** Yêu cầu → spec theo schema repo,
   mỗi fact có quote từ yêu cầu. Bổ sung tiếng Việt/Anh, câu trả lời ngắn nhiều
   lượt, đổi region/count, phủ định, service có sẵn so với tạo mới, HA/DR/budget,
   conflicting requirements và workload ngoài capability. Dữ kiện còn thiếu
   giữ unknown, không sao chép mọi default từ reference code vào user facts.
4. **Review thủ công batch nhỏ trước khi sinh hàng loạt.** Nếu dùng teacher
   model, lưu rõ synthetic label và kiểm lại evidence/value. Từ cùng một seed,
   tất cả paraphrase/translation phải đi cùng split. Teacher không được nhìn
   gold validation/test để tạo train.
5. **Reviewer train ở vòng sau.** Chỉ nhận scan thành công; timeout/error là
   unknown, không phải secure. Dùng negative/positive có công cụ kiểm chứng,
   lưu rule ID/version và giữ tách biệt với generator examples chuẩn.

Ở lượt đầu nên ưu tiên **terraform-multicloud + examples VPC/S3/EC2/RDS** cho
candidate training, **Ambig-IaC** để thiết kế phép đo clarification, và giữ
**IaC-Eval/IaCGen** trong vùng benchmark. Chưa cần tải kho PIPr khoảng 30,5 GB
hoặc toàn bộ TerraDS khoảng 1,14 GB chỉ để xác minh nguồn.

## Ghi nhận quyền sử dụng và chất lượng

Các license trong bảng là thông tin nguồn công bố tại revision đã lưu, không
phải kết luận pháp lý hay chứng nhận mọi file phù hợp mọi mục đích. Với dataset
tổng hợp, license metadata không thay license code upstream; giữ attribution,
license/NOTICE cần thiết và kiểm per-source/per-file khi thu row thực tế.
Các nguồn license phi thương mại hoặc chưa rõ được giữ riêng khỏi train mặc định.

Chưa có dữ liệu nào được nhập vào train/validation/test của dự án từ danh mục
này; các kết quả benchmark cũ được giữ nguyên.
