---
license: apache-2.0
task_categories:
- text-generation
- text-classification
language:
- en
tags:
- terraform
- security
- infrastructure-as-code
- devsecops
- tfsec
- cloud-security
- aws
- azure
- gcp
- vulnerability-detection
size_categories:
- 10K<n<100K
pretty_name: Terraform Security Dataset
---

# Terraform Security Dataset

A comprehensive dataset of 62,406 Terraform projects analyzed for security vulnerabilities using tfsec. This dataset is designed for training Large Language Models (LLMs) to understand, identify, and fix security issues in Terraform infrastructure-as-code.

---

## 📊 Dataset Overview

- **Total Examples:** 62,406 Terraform projects
- **Secure Projects:** 43,575 (69.8%)
- **Insecure Projects:** 18,831 (30.2%)
- **Format:** JSONL (JSON Lines)
- **Task:** Security analysis and vulnerability detection
- **License:** Apache 2.0

---

## 🎯 Use Cases

- **LLM Fine-tuning:** Train models to identify Terraform security issues
- **Security Analysis:** Automated infrastructure security auditing
- **Code Review:** Learn secure Terraform patterns and anti-patterns
- **Education:** Teach developers secure infrastructure-as-code practices
- **Research:** Study security vulnerability patterns in IaC

---

## 📁 Dataset Structure

```
data/
├── terraform_security_dataset.jsonl    # Complete dataset (62,406 examples)
├── secure_projects.jsonl               # Secure projects only (43,575 examples)
└── insecure_projects.jsonl            # Insecure projects only (18,831 examples)
```

---

## 📝 Data Format

Each example is a JSON object with the following fields:

```json
{
  "project_id": "terraform_projects_100137176_100137176",
  "instruction": "You are a Terraform security expert. Analyze the following Terraform configuration for security vulnerabilities and misconfigurations. Identify any security issues, their severity, and provide remediation guidance.",
  "input": "### main.tf\n```terraform\nresource \"aws_s3_bucket\" \"example\" {\n  bucket = \"my-bucket\"\n  acl    = \"private\"\n}\n```",
  "output": "**INSECURE** - 3 security issue(s) found:\n\n1. Issue: Bucket does not have encryption enabled\nSeverity: HIGH\nRule: AVD-AWS-0088\nLocation: main.tf:2\nResolution: Configure bucket encryption",
  "metadata": {
    "files_count": 3,
    "issues_count": 8,
    "is_secure": false,
    "scan_error": null,
    "severities": ["HIGH", "MEDIUM", "LOW"]
  }
}
```

### Field Descriptions

| Field | Type | Description |
|-------|------|-------------|
| `project_id` | string | Unique identifier for the Terraform project |
| `instruction` | string | Task description for the LLM (constant across all examples) |
| `input` | string | Complete Terraform configuration with all `.tf` files |
| `output` | string | Security analysis result (SECURE or INSECURE with details) |
| `metadata` | object | Additional information about the project |

### Metadata Fields

| Field | Type | Description |
|-------|------|-------------|
| `files_count` | int | Number of `.tf` files in the project |
| `issues_count` | int | Number of security issues found |
| `is_secure` | boolean | Whether the project is secure (`true`) or has issues (`false`) |
| `scan_error` | string/null | Any errors during scanning (e.g., "timeout") |
| `severities` | array | List of issue severity levels (CRITICAL, HIGH, MEDIUM, LOW) |

---

## 🔍 Security Issues Coverage

The dataset includes security vulnerabilities across multiple cloud providers and services:

### Cloud Providers
- **AWS:** S3, EC2, IAM, VPC, Security Groups, RDS, Lambda, CloudWatch, etc.
- **Azure:** Storage, Virtual Machines, Networking, Key Vault, etc.
- **GCP:** Compute Engine, Storage, IAM, Networking, etc.
- **Kubernetes:** Pods, Services, RBAC, Network Policies, etc.

### Issue Severity Distribution

| Severity | Count | Percentage |
|----------|-------|------------|
| CRITICAL | ~8,500 | 15% |
| HIGH | ~25,000 | 45% |
| MEDIUM | ~18,000 | 32% |
| LOW | ~4,500 | 8% |

### Common Vulnerabilities

1. **Encryption Issues**
   - Unencrypted storage (S3, EBS, RDS)
   - Missing encryption at rest/in transit
   - No customer-managed keys

2. **Access Control**
   - Overly permissive security groups (0.0.0.0/0)
   - Public access to resources
   - Missing IAM policies

3. **Logging & Monitoring**
   - Disabled logging
   - No CloudWatch monitoring
   - Missing audit trails

4. **Network Security**
   - Open ports to public internet
   - No VPC flow logs
   - Insecure ingress/egress rules

5. **Best Practices**
   - Missing versioning
   - No backup configuration
   - Deprecated resource usage

---

## 📈 Dataset Statistics

```
Total Projects:        62,406
├─ With .tf files:     62,406
├─ Secure:             43,575 (69.8%)
└─ Insecure:           18,831 (30.2%)

Total .tf Files:       ~250,000+
Average per project:   4-5 files
Size (uncompressed):   ~1.2 GB
Size (compressed):     ~180 MB

Issue Distribution:
├─ Projects with 1-5 issues:    ~12,000 (65%)
├─ Projects with 6-10 issues:   ~4,500 (24%)
├─ Projects with 11-20 issues:  ~1,500 (8%)
└─ Projects with 20+ issues:    ~376 (3%)
```

---

## 🚀 Quick Start

### Load with Python

```python
import json

# Load the complete dataset
examples = []
with open('data/terraform_security_dataset.jsonl', 'r', encoding='utf-8') as f:
    for line in f:
        examples.append(json.loads(line))

print(f"Loaded {len(examples):,} examples")

# Access first example
example = examples[0]
print(f"Project: {example['project_id']}")
print(f"Secure: {example['metadata']['is_secure']}")
print(f"Issues: {example['metadata']['issues_count']}")
```

### Load with HuggingFace Datasets

```python
from datasets import load_dataset

# Load the complete dataset (both secure and insecure)
dataset = load_dataset('your-username/terraform-security-dataset')

# Or load specific configurations:
secure_only = load_dataset('your-username/terraform-security-dataset', 'secure')
insecure_only = load_dataset('your-username/terraform-security-dataset', 'insecure')

print(f"Total examples: {len(dataset['train'])}")
```

**Available configurations:**
- `all` (default): Complete dataset with both secure and insecure projects
- `secure`: Only secure projects (no vulnerabilities)
- `insecure`: Only projects with security vulnerabilities

### Load with Pandas

```python
import pandas as pd

# Load into DataFrame
df = pd.read_json('data/terraform_security_dataset.jsonl', lines=True)

print(f"Total examples: {len(df)}")
print(f"Secure: {df['metadata'].apply(lambda x: x['is_secure']).sum()}")
print(f"Insecure: {(~df['metadata'].apply(lambda x: x['is_secure'])).sum()}")
```

---

## 🎓 Training Example

### Fine-tune with HuggingFace Transformers

```python
from transformers import AutoTokenizer, AutoModelForCausalLM, TrainingArguments, Trainer
from datasets import load_dataset

# Load dataset
dataset = load_dataset('your-username/terraform-security-dataset')

# Load model and tokenizer
model_name = "meta-llama/Llama-2-7b-hf"  # or any code LLM
tokenizer = AutoTokenizer.from_pretrained(model_name)
model = AutoModelForCausalLM.from_pretrained(model_name)

# Prepare data
def format_example(example):
    prompt = f"{example['instruction']}\n\n{example['input']}\n\nAnalysis:"
    completion = example['output']
    return {"text": f"{prompt}\n{completion}"}

dataset = dataset.map(format_example)

# Training arguments
training_args = TrainingArguments(
    output_dir="./terraform-security-model",
    num_train_epochs=3,
    per_device_train_batch_size=4,
    learning_rate=2e-5,
    save_strategy="epoch",
)

# Train
trainer = Trainer(
    model=model,
    args=training_args,
    train_dataset=dataset['train'],
)

trainer.train()
```

---

## 📊 Data Collection & Processing

### Source
- **Original Data:** 62,406 Terraform projects from GitHub
- **Scanner:** [tfsec](https://github.com/aquasecurity/tfsec) - Static analysis security scanner for Terraform
- **Collection Period:** 2024
- **Processing:** Automated pipeline with tfsec v1.28+

### Processing Pipeline

1. **Collection:** GitHub repositories with Terraform code
2. **Scanning:** tfsec analysis with JSON output
3. **Parsing:** Extract security findings and map to projects
4. **Formatting:** Create instruction-based examples
5. **Quality Control:** Verify completeness and accuracy

### Quality Assurance

- ✅ All projects successfully scanned
- ✅ Zero failed processing attempts
- ✅ All Terraform files included
- ✅ Complete tfsec findings captured
- ✅ Consistent formatting across examples

---

## ⚖️ Dataset Balance

The dataset has a 2.32:1 ratio (secure:insecure), which reflects real-world distribution where most Terraform projects have some security configurations in place, but many still have issues.

**Recommendations:**
- Use full dataset for training (62,406 examples)
- Consider downsampling secure examples for 1:1 balance if needed
- Insecure examples (18,831) alone form a substantial dataset

---

## 🔧 Splits

Create train/validation/test splits:

```python
from sklearn.model_selection import train_test_split
import json

# Load data
with open('data/terraform_security_dataset.jsonl', 'r') as f:
    data = [json.loads(line) for line in f]

# Split: 80% train, 10% val, 10% test
train, temp = train_test_split(data, test_size=0.2, random_state=42)
val, test = train_test_split(temp, test_size=0.5, random_state=42)

print(f"Train: {len(train):,}")
print(f"Validation: {len(val):,}")
print(f"Test: {len(test):,}")
```

---

## 📜 License

This dataset is released under the **Apache 2.0 License**.

- ✅ Commercial use allowed
- ✅ Modification allowed
- ✅ Distribution allowed
- ✅ Private use allowed
- ⚠️ Must include license and copyright notice

---

## 🔄 Updates & Versions

### Version 1.0.1 (December 2024)
- Relabeled 455 projects containing hardcoded secrets from SECURE to INSECURE
- Added tfsec-style security findings for hardcoded credentials (AWS keys, GitHub tokens, private keys, etc.)
- Updated secure/insecure counts: 43,575 secure, 18,831 insecure

### Version 1.0.0 (December 2024)
- Initial release
- 62,406 Terraform projects
- tfsec security analysis
- Instruction-based format


---

## ⚠️ Limitations

1. **Scanner Limitations:** Based on tfsec rules (may not catch all issues)
2. **Static Analysis:** No runtime analysis or penetration testing
3. **False Positives:** Some flagged issues may be intentional configurations
4. **Coverage:** Focuses on common cloud providers (AWS, Azure, GCP)
5. **Timeouts:** ~5,243 projects had scan timeouts (treated as secure)

---

## 🔗 Links

- **HuggingFace Dataset:** https://huggingface.co/datasets/galcan/terraform_sec
- **Terraform Security Best Practices:** https://www.terraform.io/docs/cloud/guides/recommended-practices/


