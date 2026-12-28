---
license: cc-by-4.0
task_categories:
- text-generation
tags:
- code-generation
- IaC
- Cloud
size_categories:
- n<1K
configs:
- config_name: default
  data_files:
  - split: test
    path: "data.csv"
- config_name: quick_test
  data_files:
  - split: test
    path: "data-quick-test.csv"
---


# IaC-Eval dataset (v1.1)

IaC-Eval dataset is the first human-curated and challenging Cloud Infrastructure-as-Code (IaC) dataset tailored to more rigorously benchmark large language models' IaC code generation capabilities. 
This dataset contains 458 questions ranging from simple to difficult across various cloud services (targeting AWS for now).

| <u>[Github](https://github.com/autoiac-project/iac-eval)</u> | 🏆 <u>[Leaderboard TBD](https://huggingface.co/datasets/autoiac-project/iac-eval)</u> | 📖 <u>[NeurIPS 2024 Paper](https://proceedings.neurips.cc/paper_files/paper/2024/file/f26b29298ae8acd94bd7e839688e329b-Paper-Datasets_and_Benchmarks_Track.pdf)</u> |

## 2. Usage instructions

### Option 1: Running the evaluation benchmark directly
We have an evaluation benchmark pipeline that automates the process of loading this dataset and performing LLM evaluation. 
Please refer to our [Github](https://github.com/autoiac-project/iac-eval) page for instructions. 

### Option 2: Loading the dataset via HuggingFace
This will download this HuggingFace dataset for direct use. Please refer to `./README-dataset-instructions.md` for details. 

## 3. Dataset Construction
Please refer to the paper link above!

## 4. Leaderboard

To be released soon..

## 7. Dataset Maintenance

Thanks to the dedicated efforts of Yicun Duan, the quality of IaC programs in our dataset has been significantly enhanced. Bugs in cases with difficulty levels 4, 5, and 6 have been resolved, ensuring the programs can be deployed to AWS without any errors or warnings. These cases have also been carefully rewritten and expanded to include essential resources and configurations, accurately mirroring practical AWS scenarios. Additionally, supplementary programs are now provided for services such as AWS Lambda, AWS Elastic Beanstalk, AWS CloudFront, and others, further enriching the dataset.

If you encounter any errors in the dataset, please report the row number on our issue page, and we will address it accordingly. 
Our team is dedicated to maintaining this dataset over the long term to ensure its quality.
