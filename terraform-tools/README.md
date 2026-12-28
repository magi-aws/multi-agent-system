# Terraform runtime files

`compose.yaml` mounts this directory read-only at `/opt/terraform` in the engine.
Keep the executable, provider mirror, and AWS provider lockfile here when enabling
Terraform validation or AWS deployment. These runtime files are deliberately not
checked into Git.

Set `IAC_TERRAFORM_BIN=/opt/terraform/terraform`,
`IAC_PROVIDER_MIRROR=/opt/terraform/provider-mirror`, and
`IAC_PROVIDER_LOCKFILE=/opt/terraform/.terraform.lock.hcl` in `.env.compose`.
The engine requires Terraform 1.10 or newer for S3 state lockfiles.
