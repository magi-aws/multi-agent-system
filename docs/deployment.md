# Deploying validated Terraform to AWS

This path is opt-in. It does not run from the Kaggle evaluation. Kaggle tests model
quality only; AWS planning and apply run in the engine with its workload identity.

## Requirements

- Terraform 1.10 or newer, available as `/opt/terraform/terraform`.
- An AWS provider filesystem mirror and the exact `.terraform.lock.hcl` used by
  Terraform validation under `terraform-tools/`.
- A private S3 state bucket in the target account and configured state region. Turn
  on bucket versioning and all four S3 Block Public Access settings before enabling
  the service. The bucket must be in the same AWS account as the allowed deployment
  identity.
- A workload identity for the engine with `sts:GetCallerIdentity`, the S3 bucket
  inspection permissions used at startup of a plan, S3 state read/write access for
  the configured prefix, and permission to create/update the AWS resources present
  in generated Terraform. S3 lockfile use also needs read, write, and delete access
  to the `.tflock` object. Scope these permissions to the deployment bucket prefix
  and the resource types/accounts used by the service.
- A strong `IAC_API_TOKEN` shared only with the connected app backend. Do not put
  AWS access keys or model keys in a Kaggle notebook or uploaded dataset.

The runner checks the live AWS account against
`IAC_DEPLOYMENT_ALLOWED_ACCOUNT_IDS`, checks the state bucket owner, region,
versioning and public access block settings, then uses S3 lockfiles. The generated
artifact must be a successful Terraform-profile run whose manifest hashes and
required checks still match the stored source and provider lockfile.

## Configure Compose

Put the Terraform executable, provider mirror, and lockfile under
`multi-agent-system/terraform-tools/`. The directory is mounted read-only in the
engine container. Files are intentionally not committed to Git.

Set these values in `multi-agent-system/.env.compose`:

```dotenv
IAC_VALIDATION=terraform
IAC_TERRAFORM_BIN=/opt/terraform/terraform
IAC_PROVIDER_MIRROR=/opt/terraform/provider-mirror
IAC_PROVIDER_LOCKFILE=/opt/terraform/.terraform.lock.hcl
IAC_DEPLOYMENT_ENABLED=1
IAC_DEPLOYMENT_ROOT=/data/deployments
IAC_DEPLOYMENT_BACKEND_BUCKET=your-private-state-bucket
IAC_DEPLOYMENT_BACKEND_REGION=us-east-1
IAC_DEPLOYMENT_BACKEND_PREFIX=magi/deployments
IAC_DEPLOYMENT_ALLOWED_ACCOUNT_IDS=123456789012
```

Use a separate state bucket/key prefix for each environment. Configure the AWS
workload identity on the host or container platform; the engine does not read keys
from the frontend or deployment request. Set `IAC_ENGINE_TOKEN` in the app's
`.env.compose` to the same token as `IAC_API_TOKEN` in the engine's file.

Start the engine, then connect the app backend:

```bash
# In multi-agent-system/
make up

# In app/
make connected
```

The app reports deployment as disabled if the engine is not configured. It should
be enabled only after the engine starts with the required Terraform and AWS settings.

## Plan and approve

On a successful run, open **Terraform** and enter the expected 12-digit AWS account
ID and any declared Terraform variables. The engine rejects variables not declared
by the generated Terraform. It creates a plan against remote S3 state and shows the
account, region, and summarized resource actions without exposing resource values.

Review the plan and type `APPLY` to run that exact saved plan. The plan has a bounded
expiry. No changes result in `NO_CHANGES`; plan and apply errors are not retried
automatically. If the engine restarts during apply, it records
`RECONCILIATION_REQUIRED`; inspect AWS and the remote state before making another
plan.

Terraform plan checks are not a substitute for reviewing the displayed actions.
Destroy/replacement actions are included in the summary and require the same explicit
approval.
