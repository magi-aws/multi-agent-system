---
language:
  - en
license: other
license_name: source-specific-upstream-licenses
license_link: https://huggingface.co/datasets/xingw3456/IaCEdit/blob/main/LICENSES.md
pretty_name: IaCEdit
tags:
  - infrastructure-as-code
  - cloudformation
  - terraform
  - code-editing
  - preference-data
  - evaluation
size_categories:
  - 1K<n<10K
configs:
  - config_name: default
    default: true
    data_files:
      - split: test
        path:
          - data/cloudformation/test.parquet
          - data/terraform/test.parquet
  - config_name: cloudformation
    data_files:
      - split: test
        path: data/cloudformation/test.parquet
  - config_name: terraform
    data_files:
      - split: test
        path: data/terraform/test.parquet
---

# IaCEdit

An infrastructure-as-code editing evaluation set containing **1,000 tasks**, all
with an existing positive and negative response. The `cloudformation` and
`terraform` configurations each contain **500 test tasks**; `default` combines
both types. There are no training or validation splits in this repository.

| Configuration | Split | Tasks | Positive/negative pairs |
| --- | --- | ---: | ---: |
| cloudformation | test | 500 | 500 |
| terraform | test | 500 | 500 |
| default | test | 1,000 | 1,000 |

## Loading

```python
from datasets import load_dataset

cfn_test = load_dataset("xingw3456/IaCEdit", "cloudformation", split="test")
tf_test = load_dataset("xingw3456/IaCEdit", "terraform", split="test")
all_test = load_dataset("xingw3456/IaCEdit", split="test")
```

## Task columns

`source`, `type`, `initial`, `utterance`, `expected`, `rejected`, `checks`,
`metadata`, `split`. Configuration maps, checks and metadata are JSON-encoded
strings. `expected` contains the positive configuration and `rejected` contains
the existing negative response; neither is null. Some negatives are original raw
responses rather than decoded file maps. Read
`metadata.generation.rejected_representation` to distinguish these cases.

## Selection and evaluation

This is the local split revision of the 12,000-task IaCEdit source.

## Source licensing and attribution

Each row retains its pinned upstream repository, commit, effective source license,
license-document references and modification notice. See [LICENSES.md](LICENSES.md),
`sources.jsonl` and `licenses/`. Required source-specific grant texts, NOTICE
material and attribution are packaged with the data. There is no replacement
blanket license for the upstream sources; retain their applicable terms and files.

The existing release used automated pinned-source grant, file-scope, source-header,
notice and packaging checks. This release reuses the exact previously public task
content and required documents, verifies their hashes, and changes only the split
assignment. These checks do not claim legal certification or independent human
approval. Upstream configurations and generated edits may contain errors.

## Public metadata

Task values are preserved from the canonical table. Metadata is restricted to the
previous public provenance, response representation and source-specific licensing
fields. Internal historical records, training logs and local filesystem pointers
are omitted. Checks retain the previous portable public representation.
`sources.jsonl` binds each exported row and its license documents to its current
canonical task fingerprint; `release-manifest.json` records counts and file hashes.
