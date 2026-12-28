# MAGI SageMaker inference contract

Use an approved PyTorch inference image with CUDA, compatible Transformers, Torch and the SageMaker inference toolkit. The model archive must contain the reviewed tokenizer, chat template, configuration and safetensors weights at its root. Stage the entry point in the archive before registration.

```bash
# From multi-agent-system with MODEL_DIR set to a clean, approved model export
mkdir -p "${MODEL_DIR:?}/code"
cp serving/inference.py iac_agent/llm/choices.py "$MODEL_DIR/code/"
```

Select `inference.py` as the serving program in the image or registered model package. Preinstall dependencies in the image. The handler loads local files only, requires GPU and does not allow remote model code. Do not package the Kaggle evaluation model for commercial traffic without the appropriate rights.

Both app and engine use `IAC_LLM_PROVIDER=sagemaker`, `IAC_MODEL_ID` equal to the endpoint name, `AWS_REGION`, and a workload role scoped to `sagemaker:InvokeEndpoint` on this endpoint. The engine also accepts `IAC_INTAKE_LLM_PROVIDER`, `IAC_INTAKE_MODEL_ID` and `IAC_INTAKE_AWS_REGION`. Do not put AWS keys in images or application settings.

The request is JSON with `prompt`, `context` and `max_tokens` between 1 and 4096. The handler returns JSON containing `text` (a JSON object encoded as a string), `finish_reason` and token usage. A truncated response fails validation. For planning, only complete objects from the server's `allowed_responses` can be decoded. Other stages retain their existing schema checks. Enable `IAC_CLOUDWATCH_EMF=1` with JSON-preserving stdout collection for latency, calls and adapter errors. Metrics never include prompt or response text.

The CPU Kaggle run tested the shared token filter. The local tests use a mock endpoint. Before rollout, load a licensed model in the actual serving image and check token IDs, CUDA memory, latency under the [SageMaker invocation deadline](https://docs.aws.amazon.com/sagemaker/latest/APIReference/API_runtime_InvokeEndpoint.html), failure handling and JSON results at every stage.
