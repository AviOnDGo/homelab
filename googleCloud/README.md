# GCP VM Deployment (OIDC + GitHub Actions)

This directory provisions the free-tier GCP VM with Terraform and deploys through GitHub Actions.

## Security Model

- Authentication uses GitHub OIDC Workload Identity Federation only.
- Static service account key files are not used.
- High-risk bootstrap secrets are not interpolated into Terraform-managed startup metadata.
- Production apply runs are gated by GitHub Environment protection.

## Workflow

Workflow file:
- .github/workflows/gcp-vm-deploy.yml

Execution behavior:
- Push to main with changes under googleCloud runs format, init, validate, and plan.
- Manual dispatch supports plan or apply.
- Apply is restricted to:
	- refs/heads/main
	- workflow ref .github/workflows/gcp-vm-deploy.yml@refs/heads/main
	- prod environment
	- Exception: for temporary testing only, workflow_dispatch can set `enforce_main_guard=false`.
- VM replacement plans are blocked by default. A reviewed manual run can set
  `allow_vm_replacement=true` after data backup and recovery preparation.
- Before every apply, schedule NPM, FreshRSS, Kutt, Vaultwarden, Firefly, and Pi-hole downtime, back up
  their current data, and verify that their latest Dropbox backups are current
  and usable.
- After successful apply, the reusable NPM restore workflow runs in `prod` and
  forcibly replaces existing NPM data from the latest backup, even after a
  no-op apply. It can also be dispatched manually from a permitted branch;
  manual runs replace existing NPM data only with `force`. GitHub requires
  the workflow file on the default branch for manual
  dispatch; the `prod` environment and OIDC trust policy must allow the branch.
  The separate restore job may require another `prod` approval. See the
  [NPM restore guide](../securityServices/npm/RESTORE_GUIDE.md).
- After successful applies and NPM restores, the workflow also forces a
  FreshRSS restore, including after no-op applies. FreshRSS is skipped if the
  NPM restore fails or is skipped. Manual FreshRSS restores skip an existing
  volume unless `force` is enabled. The separate job may require another `prod`
  approval. Before deployment, allow its workflow ref in the WIF provider
  condition below. See the [FreshRSS restore guide](../knowledgeServices/freshrss/RESTORE_GUIDE.md).
- After successful apply and NPM restore, Kutt is forcibly restored from the
  latest `dropbox:/Apps/kutt` snapshot, even after a no-op apply. Changes since
  that backup are lost. Manual runs skip an existing volume unless `force` is
  enabled. Configure the Kutt secret and WIF trust and seed the production
  backup before the first apply; see the [Kutt guide](../knowledgeServices/kutt/SERVICE_DOCUMENTATION.md#gcp-deployment).
- After successful apply and NPM restore, Vaultwarden is forcibly restored from
  its latest backup, including after a no-op apply. It is skipped if NPM fails
  or is skipped. Manual runs skip an existing volume unless `force` is enabled.
  Configure its secret and allow its workflow ref in the WIF condition below
  before running it. See the [Vaultwarden restore guide](../securityServices/vaultwarden/RESTORE_GUIDE.md).
- After successful apply and NPM restore, Firefly is forcibly restored from its
  latest database backup, including after a no-op apply. It is skipped if NPM
  fails or is skipped. Manual runs skip an existing database volume unless
  `force` is enabled. Configure the Firefly secrets and allow its workflow ref
  in the WIF condition below. See the [Firefly restore guide](../financialServices/firefly/RESTORE_GUIDE.md).
- After successful apply and NPM restore, Pi-hole is forcibly restored from
  its latest backup, including after a no-op apply. It is skipped if NPM fails
  or is skipped. Manual runs skip an existing volume unless `force` is enabled.
  Configure `PIHOLE_WEB_PASSWORD` and allow its workflow ref in the WIF condition
  below before running it. Before restoring, the workflow copies the current
  host resolver configuration and stops and disables `systemd-resolved`.
  See the [Pi-hole restore guide](../securityServices/pihole/RESTORE_GUIDE.md)
  for prerequisites and recovery guidance.
- After successful apply and NPM restore, Watchtower is redeployed and verified
  along with FreshRSS and Vaultwarden, including after a no-op apply. No backup
  or volume restore is involved. It can also be dispatched manually; its separate `prod`
  job may require approval. Allow its workflow ref in the WIF condition below
  before running it. Manual restores also require the external
  `security_network` to exist on the VM. See the
  [Watchtower restore guide](../securityServices/watchtower/RESTORE_GUIDE.md).
- After apply and NPM restore succeed, the
  [service restore group](../.github/workflows/gcp-service-restores.yml) runs
  FreshRSS, Kutt, Vaultwarden, Firefly, and Pi-hole. Add future service restore jobs
  to this group so both backup schedulers wait for them too.
- After every grouped restore finishes, whether successful or failed, the
  filedata backup scheduler is rebuilt and started with the `prod` profile.
  It does not start if apply or NPM restore fails, or if the group or workflow
  is canceled. A failed restore can leave an existing volume incomplete; the
  scheduler can back up that incomplete data and apply remote retention cleanup.
  Check failed restores and recover affected data promptly. A manual run is
  also available. Missing production
  volumes are omitted with a workflow warning and a Discord alert when the
  webhook is configured; at least one source volume must exist. Restore missing
  volumes and rerun the workflow to add their mounts and schedules.
  The scheduler uses the production Dropbox destinations in
  `backupServices/filedata/path.prod` and registry schedules, including remote
  retention cleanup. Review source data before a manual run, especially after
  a failed service restore: an existing volume can contain incomplete data.
  This workflow does not restore application data.
- The database backup scheduler also starts after the grouped restores finish,
  even if a service restore failed, provided apply and NPM succeeded. It uses
  the `prod` registry profile and production Dropbox paths. Missing database
  volumes or networks are reported and skipped; at least one database must be
  available. A failed restore can leave an incomplete database that is backed
  up and subject to remote retention cleanup. Check restore results before
  relying on subsequent backups. This workflow does not restore databases.

The GCP restore jobs share a GitHub Actions concurrency group, including
manual dispatches, so they run one at a time. Up to 100 jobs can wait; further
jobs are canceled when the queue is full. Scheduling order is not guaranteed.
Direct transport helper, service script, and manual fallback runs are not
covered by this group; coordinate them and older workflow versions manually.

Rollback behavior:
- Re-run workflow against a prior known-good commit and choose action=apply.
- This reapplies the earlier Terraform state target declaratively.
- If trust-policy changes caused the failure, restore the prior WIF provider attribute condition and service-account IAM policy snapshot before rerun.
- If VM convergence changes need to be reverted, restore the prior instance configuration and re-run `terraform plan` before retrying apply.
- If a firewall import was incorrect, remove the imported state entry and re-check the live firewall instead of deleting the firewall rule blindly.

## Step-by-Step Setup Before Running Workflow

Complete these one-time steps before the first workflow run.

Detailed guide with console.google.com navigation paths:
- [googleCloud/SETUP_CONSOLE_GUIDE.md](googleCloud/SETUP_CONSOLE_GUIDE.md)

1. Confirm GCP project and billing
	- Create or select the target GCP project.
	- Link an active billing account.
	- Keep deployment region/zone aligned with free-tier eligibility if cost optimization is required.

2. Enable required APIs
	- Enable the following services in the project:
		- iam.googleapis.com
		- cloudresourcemanager.googleapis.com
		- compute.googleapis.com
		- cloudbilling.googleapis.com
		- billingbudgets.googleapis.com
		- sts.googleapis.com
		- iamcredentials.googleapis.com

3. Create the shared deploy service account
	- Create one service account for both plan and apply.
	- Example:
		- gcloud iam service-accounts create gcp-vm-deployer --project <project_id>

4. Grant least-privilege IAM to the shared service account
	- Grant only the permissions needed by resources in this module (compute instance, firewall, budget, and state backend access).
	- Keep unrelated project administration permissions out of this identity.
	- Exact roles to assign:
		- On project ${GCP_PROJECT_ID}:
			- roles/compute.instanceAdmin.v1
			- roles/compute.securityAdmin
		- On billing account ${GCP_BILLING_ACCOUNT_ID}:
			- roles/billing.costsManager
		- On Terraform state bucket (backend bucket only):
			- roles/storage.objectAdmin
			- roles/storage.legacyBucketReader

5. Create Terraform backend GCS bucket
	- Create a dedicated state bucket if not already present.
	- Grant backend access to the shared service account.
	- Set the existing bucket name privately through `GCP_TF_STATE_BUCKET` in CI
	  or an ignored `backend.hcl` locally; do not rename a deployed bucket.

6. Create Workload Identity Federation pool and provider
	- Create a workload identity pool in the same project.
	- Create an OIDC provider for token.actions.githubusercontent.com.
	- Configure claim mapping exactly as listed in the OIDC Trust Configuration section.

7. Add conditional impersonation binding
	- Allow GitHub identities from this repository to impersonate only the shared service account.
	- Use claim constraints for repository/ref/workflow_ref as documented below.
	- On the shared service account, grant:
		- roles/iam.workloadIdentityUser to your GitHub principalSet from the WIF provider.

8. Configure GitHub repository/environment variables
	- Set all variables listed in Required GitHub Variables.
	- Use the full provider resource in GCP_WIF_PROVIDER.

9. Configure GitHub Environment protection
	- Create prod environment with required reviewers.
	- Ensure apply is manually approved through prod environment gates.

10. Validate with a safe first run
	- Run workflow_dispatch with action=plan.
	- Review output and IAM validation checks.
	- Run workflow_dispatch with action=apply from main when ready.

## Required GitHub Variables


## Recommended Free Tier Region/Zone

- **GCP_REGION:** `us-central1` (recommended for free tier)
- **GCP_ZONE:** `us-central1-a` (recommended for free tier)

Configure these repository or environment variables:

- GCP_WIF_PROVIDER
	- Full resource name of workload identity provider.
	- Example: projects/123456789/locations/global/workloadIdentityPools/github-pool/providers/github-provider
- GCP_SERVICE_ACCOUNT
	- Service account email used for plan and apply jobs and attached to the VM.
	- The deployer must have `roles/iam.serviceAccountUser` on this service account.
	- The VM inherits the deployer's permissions; stronger privilege separation
	  requires updating the workflow to use a separate VM account.
- GCP_PROJECT_ID
	- Target GCP project.
- GCP_BUDGET_CURRENCY_CODE
	- Required three-letter uppercase ISO 4217 currency code matching the billing account. Sets Terraform's `budget_currency_code` for plan and destroy. Set it before merging changes that trigger the workflow; there is no default.
- GCP_TF_STATE_BUCKET
	- Existing GCS state bucket name. Required by plan, apply and destroy.
	- The state prefix remains `tfstate`; changing the input does not migrate state.
- GCP_REGION
	- Terraform region input.
- GCP_ZONE
	- Terraform zone input.

Optional variables:

- GCP_VM_NAME
	- Override target VM name for post-provision SSH onboarding.
	- Default: `gcp-debian-free-tier-vm`
- TAILSCALE_TAILNET
	- Tailnet name used when minting short-lived keys from OAuth credentials.
- DUCKDNS_DOMAIN
	- DuckDNS subdomain label without `.duckdns.org`, used by the DNS update workflow.

VM bootstrap does not clone the repository or retrieve a Git deploy key.
Service restore workflows transfer only the required service files to a
temporary directory on the VM. Existing `/opt/homelab` checkouts and deploy
keys from earlier bootstraps are not automatically removed; remove them
manually after confirming they are no longer needed. Changing the startup
script in Terraform requires an apply and a subsequent startup; review the
plan for VM replacement before applying.

The Watchtower restore additionally requires `WATCHTOWER_SCHEDULE` as a
repository or `prod` environment variable (for example `0 0 3 * * *`).
The value must be single-line and cannot contain single quotes or backslashes.
It is sent over SSH stdin and placed in a temporary Compose environment file
on the VM, which is removed after the restore.

## Required GitHub Secrets

- GCP_BILLING_ACCOUNT_ID
	- Billing account ID used for budget resources.

Tailscale credential options (required only when the VM needs to log in):

- Option A: `TAILSCALE_OAUTH_CLIENT_ID` + `TAILSCALE_OAUTH_CLIENT_SECRET` with `TAILSCALE_TAILNET`
	- Workflow mints a short-lived key at runtime.
- Option B: `TAILSCALE_EPHEMERAL_AUTH_KEY`
	- Workflow uses the pre-generated key; this takes precedence when both paths are configured.

The DuckDNS update workflow requires `DUCKDNS_TOKEN` in `prod` (or repository
secrets). It runs after a successful VM apply, independently of service restores,
and can also be started manually using `gcp-duckdns-update.yml`. The VM must
exist and be reachable over GCP SSH. The workflow installs Tailscale if missing,
starts its service, skips login when Tailscale is already running, and attempts
to reconnect a stopped session without credentials. It creates a login key only
when the backend requires login. If credentials are missing or login fails,
manually reconnect the VM in Tailscale and rerun the workflow; the DuckDNS update
requires Tailscale to be running. The workflow fails if its configuration, SSH,
Tailscale installation/login, or DuckDNS update fails.
Set the `DUCKDNS_DOMAIN` variable and token before applying. Add the workflow
to the OIDC provider condition below before its first run. Once the workflow is
available on the default branch, run it manually with:

```bash
gh workflow run gcp-duckdns-update.yml --ref main
```

Removing the install phase from the Terraform startup script changes
`metadata_startup_script`, which can force replacement of the VM and its boot
disk. Review the Terraform plan and back up data before explicitly allowing any
replacement; the deployment workflow blocks unapproved replacements.

Test first with a disposable DuckDNS domain: verify that its A record resolves
to the VM's Tailscale IPv4 address, then test HTTPS from an authorized tailnet
device. Confirm no other updater overwrites the record and review any existing
AAAA record. DNS caches can delay changes, and DNS rebinding protection can
block Tailscale addresses. The address is not publicly reachable; NPM HTTP-01
certificate validation will not work through it. Verify a working DNS-01
certificate issuance and renewal method before switching production DNS.
The update runs on apply or manual dispatch, not continuously or on destroy.

Optional Dropbox credentials for rclone on the VM:

- `DROPBOX_AUTH_TOKEN` + `DROPBOX_REFRESH_TOKEN`
	- After onboarding, the apply job runs `scripts/host/configure-rclone.sh` on the VM as root. It installs rclone and configures a verified `dropbox` remote in `/root/.config/rclone/rclone.conf`.
	- Tokens and the script are sent over SSH stdin, not command lines. If either secret is missing, the step warns and skips.

The NPM, FreshRSS, Kutt, Vaultwarden, Firefly, and Pi-hole restore workflows require `DROPBOX_AUTH_TOKEN`,
`DROPBOX_REFRESH_TOKEN`, and `GPG_PASSPHRASE` in `prod` (or repository secrets).
Each restore's `prod` job
receives environment secrets independently; repository secrets are explicitly
passed to the reusable workflow. Missing credentials fail the restore job.
OIDC trust restrictions must also allow the reusable workflow's
`job_workflow_ref`, as well as manual runs of that workflow.

Kutt also requires the original `KUTT_JWT_SECRET` as a single-line `prod`
environment or repository secret. It travels via SSH stdin and is mounted as
a Docker secret; supply it again for manual Compose recreation. The temporary
workflow files and downloaded backup are removed after the restore.

Firefly additionally requires `FIREFLY_APP_KEY`, `FIREFLY_DB_USERNAME`,
`FIREFLY_DB_PASSWORD`, and `FIREFLY_STATIC_CRON_TOKEN` as `prod` environment
secrets or repository secrets. Use the original application key and the
database role used by the dump; use a 32-character cron token. These values
are sent over SSH stdin and supplied to Compose through the remote process
environment, not saved in the temporary workflow directory. Supply the same
configuration again for later manual Compose operations or container
recreation. Container configuration still contains application and database
credentials and requires appropriate Docker host access controls.

Pi-hole additionally requires `PIHOLE_WEB_PASSWORD` in `prod` or repository
secrets. It is sent over SSH stdin and supplied to Compose as `WEB_PASSWORD`
in the remote process environment. Supply it again for later manual Compose
operations; Docker container configuration contains the password.

The filedata backup workflow uses `DROPBOX_AUTH_TOKEN`, `DROPBOX_REFRESH_TOKEN`,
and `GPG_PASSPHRASE`, plus optional `DISCORD_WEBHOOK_URL` for backup failure
and missing-volume notifications. Values must be single-line. If the webhook
is absent, missing volumes are reported in the workflow logs only. If sending
the alert fails, the scheduler still starts for available volumes, but the
workflow fails so the notification problem is visible.
Dropbox tokens cannot contain double quotes or backslashes because the
container's rclone configuration embeds them in JSON. The workflow currently
supports archive-mode production entries with a configured Dropbox path only.
Secrets travel over SSH stdin and
are written to a private temporary Compose input on the VM, removed when the
job exits. Docker retains them in the container configuration and rclone's
container configuration; restrict host and Docker access. The workflow uses
the `filedata-backup-gcp` Compose project and refuses to start if its
`gpg-secrets` volume contains a `gpg-passphrase` file, which would otherwise
override the supplied GitHub secret. Resolve that conflict without discarding
an existing key. After preflight checks, it stops and removes any existing
`filedata-backup` container before starting the replacement; Docker volumes are
preserved. An active backup in that container will be interrupted. It does not
modify existing host environment files.

Add the workflow ref to the WIF provider condition before running it. After
the workflow is on the default branch, a manual run is:

```bash
gh workflow run gcp-filedata-backup-restore.yml --ref main
```

Verify `docker logs filedata-backup` and
`docker exec filedata-backup crontab -l` on the VM, then verify the first
scheduled backups in Dropbox. A healthy cron process does not prove that
credentials work or that backups have succeeded. Re-run the workflow after
adding or replacing a production volume to refresh the mounts.

The database backup workflow uses the same Dropbox, GPG, and optional Discord
secrets. The current `prod` profile selects Firefly and additionally requires
`FIREFLY_DB_USERNAME` and `FIREFLY_DB_PASSWORD`, the same credentials as the
Firefly restore. Additional production databases require their corresponding
`<SERVICE>_DB_USER` and `<SERVICE>_DB_PASSWORD` secrets to be wired into the
workflow. Missing volumes or networks are skipped with a warning and an alert
when the webhook is configured. If no database is available, the existing
scheduler is left untouched. If alert delivery fails, available databases are
still scheduled but the workflow fails.

The workflow sends secrets over SSH stdin and uses a private temporary Compose
input, removed after execution. Docker retains credentials in the container
configuration; restrict host and Docker access. The workflow uses the
`db-backup-gcp` Compose project and refuses to replace the scheduler if its
`gpg-secrets` volume contains a `gpg-passphrase` file. After preflight checks,
it removes any existing `db-backup` container; this interrupts an active backup
and discards container-local backup files. It does not modify existing host
environment files. Allow the workflow ref in the WIF provider condition, then:

```bash
gh workflow run gcp-db-backup-restore.yml --ref main
```

Check `docker logs db-backup` and `docker exec db-backup crontab -l` on the VM.
Verify the first uploaded backup and test a restore separately; scheduler health
does not validate credentials or backup contents.

## OIDC Trust Configuration

Configure Workload Identity Provider claim mapping:

- google.subject=assertion.sub
- attribute.repository=assertion.repository
- attribute.repository_owner=assertion.repository_owner
- attribute.ref=assertion.ref
- attribute.workflow_ref=assertion.job_workflow_ref
- attribute.workflow=assertion.workflow
- attribute.actor=assertion.actor
- attribute.environment=assertion.environment

Provider condition baseline:

assertion.repository == "OWNER/REPO" &&
assertion.repository_owner == "OWNER" &&
assertion.environment == "prod" &&
assertion.ref == "refs/heads/main" &&
(assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-vm-deploy.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-npm-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-freshrss-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-kutt-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-duckdns-update.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-vaultwarden-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-firefly-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-pihole-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-watchtower-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-filedata-backup-restore.yml@refs/heads/main" ||
 assertion.job_workflow_ref == "OWNER/REPO/.github/workflows/gcp-db-backup-restore.yml@refs/heads/main")

The reusable restore workflows also use this service account. Retain the single
provider value and include all workflow refs in the explicit condition
above. Update an existing provider before running either backup workflow.
Do not rely on repository scope alone.

Binding condition baseline (single production service account):

principalSet://iam.googleapis.com/projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/WIF_POOL_ID/attribute.repository/OWNER/REPO

The IAM binding scopes impersonation to the repository principalSet. The WIF
provider attribute condition separately enforces repository, owner,
environment, ref, and workflow-ref claims. Workflow guard steps provide an
additional defense for `refs/heads/main` and workflow refs.

## Least-Privilege IAM Guidance

Shared identity:
- Includes required read/mutate permissions for instance, firewall, and budget resources managed by this module.
- Includes state bucket access scoped to backend path.
- Excludes unrelated administration permissions.

## Permission Validation in CI

The workflow validates IAM permissions at runtime using:

- Cloud Resource Manager `projects:testIamPermissions` API (via `curl` + OAuth token)
- `gcloud billing budgets list --billing-account=<id>` for billing budget access checks

Checks include:
- Shared identity has required read and mutate permissions.
- Shared identity does not have unrelated project admin permissions.
- Billing budget access checks fail with explicit messages when missing.

## Secret-Handling Rules

- Do not pass bootstrap secrets as Terraform variables consumed in metadata_startup_script.
- Do not print secrets in workflow logs.
- Keep Terraform debug logging disabled in production runs.
- Use workflow post-provision stages for secret-bearing Tailscale onboarding.
- If VM startup needs private clone credentials, store only secret *names* in Terraform and retrieve values at runtime via VM service account.

## First-Time Operator Checklist

- Confirm backend GCS bucket exists and is accessible by the shared service account.
- Configure workload identity provider and claim mappings.
- Configure a conditional binding for the shared service account identity.
- Set GitHub variables listed above.
- Ensure GitHub Environment prod has required reviewers/approvals.
- Run workflow_dispatch with action=plan.
- Review plan output for expected drift.
- Run workflow_dispatch with action=apply from main.
- Verify VM, firewall, and budget resources were reconciled correctly.

## Private Backend Configuration

Both Terraform modules use a partial GCS backend with the existing `tfstate`
prefix. Before running the updated workflows, set these GitHub environment
variables to the exact buckets already holding the corresponding state:

- `GCP_TF_STATE_BUCKET` for the VM module's `prod` environment.
- `TAILSCALE_TF_STATE_BUCKET` for every environment used by the Tailscale workflow.

Missing bucket inputs fail initialization before any plan/apply/destroy command.
Keep VM and Tailscale state in their respective existing buckets; swapping them
can select unrelated state. No bucket or state object is renamed by this change.

For local commands, copy each module's `backend.hcl.example` to an ignored
`backend.hcl`, enter its actual bucket, then initialize that module:

```bash
cd googleCloud
cp -n backend.hcl.example backend.hcl
# Edit backend.hcl privately before continuing.
terraform init -reconfigure -backend-config=backend.hcl
```

Repeat from `securityServices/tailscale` for its separate backend. Preserve any
existing workspace selection as well as bucket and prefix. Review a plan before
applying: unexpected resource creation is a reason to stop and check the backend.
Do not use `-migrate-state` merely to externalize the same backend settings.
For rollback, restore the previous workflow/configuration and reinitialize
against the same bucket and prefix; do not create an empty replacement backend.

VM bootstrap no longer sets a personal Git author identity. Cloning and fetching
do not require one. Configure an identity privately on hosts that create commits.
The Google provider recreates a VM when `metadata_startup_script` changes.
Removing the Netdata agent from the startup template therefore produces a
replacement plan for an existing VM. The workflow blocks that plan before
publishing it for apply unless a manual run explicitly enables
`allow_vm_replacement`. Back up application data and the boot disk and arrange a
maintenance window before approving a rebuild. The opt-in does not bypass the
existing main/ref or protected-environment checks. Local Terraform commands do
not execute this workflow guard; inspect their plan and do not apply an
unapproved replacement.

## State Drift Recovery

If `terraform apply` fails with `alreadyExists` for a resource that is supposed to be managed here, treat that as Terraform state drift first, not as a workflow or OIDC failure.

Example observed in this stack:

- `google_compute_firewall.allow_port_firefly`
- Remote object: `projects/<project>/global/firewalls/allow-port-9021`
- Recurring billing budget drift when using `projects/<project_id>` instead of the provider's canonical `projects/<project_number>` form

Recommended recovery sequence:

- Confirm the remote object really matches the Terraform intent.
- Import the existing object into the configured remote state.
- Use the canonical project number form for billing budget project references so repeated plans do not drift on identifier normalization.
- Re-run `terraform plan` and confirm the resource is no longer planned for creation.
- Re-run the GitHub Actions apply only after the plan is clean.

Example commands:

```bash
cd googleCloud
export TF_VAR_budget_currency_code="<billing-account-currency-code>"
terraform init -backend-config=backend.hcl
terraform import google_compute_firewall.allow_port_firefly \
	projects/<project>/global/firewalls/allow-port-9021
terraform plan \
	-var="project_id=<project>" \
	-var="billing_account_id=<billing-account-id>" \
	-var="region=<region>" \
	-var="zone=<zone>"
```

## Verification Checklist

- Confirm required variables are configured: `GCP_WIF_PROVIDER`, `GCP_SERVICE_ACCOUNT`, `GCP_PROJECT_ID`, `GCP_BUDGET_CURRENCY_CODE`, `GCP_TF_STATE_BUCKET`, `GCP_REGION`, `GCP_ZONE`.
- Confirm `prod` contains the `GCP_BILLING_ACCOUNT_ID` environment secret.
- Confirm `GCP_SERVICE_ACCOUNT` uses full email format (`<name>@<project>.iam.gserviceaccount.com`).
- Confirm Tailscale onboarding credentials are configured if a login is needed:
  either `TAILSCALE_EPHEMERAL_AUTH_KEY`, or `TAILSCALE_TAILNET` with both OAuth credentials.
- Confirm WIF provider condition matches repository and owner values.
- Confirm service-account policy contains `roles/iam.workloadIdentityUser` binding for repository principalSet.
- Confirm backend bucket exists and includes `roles/storage.objectAdmin` and `roles/storage.legacyBucketReader` for deploy service account.
- Run workflow_dispatch `action=plan` from branch and confirm completion through auth/validate/init/plan.
- Run workflow_dispatch `action=apply` and verify post-provision checks:
	- Docker service active on VM
	- Bootstrap completed without cloning the repository or retrieving a deploy key
- Verify the separate Tailscale and DuckDNS workflow succeeds and Tailscale
  backend state is `Running`.

## Onboarding Rollback

If post-provision onboarding fails after Terraform apply:

1. Rotate or correct failing onboarding secrets in the `prod` environment.
2. Re-run `gcp-duckdns-update.yml` independently; service restores do not depend on it.
3. Keep startup script secret-safe during rollback; do not move secrets into Terraform metadata.

## Troubleshooting Notes

- OIDC error: `unauthorized_client` / credential rejected by attribute condition
	- Verify WIF provider `attributeCondition` matches repository and owner.
	- Verify service account has `roles/iam.workloadIdentityUser` for the repository principalSet.
- Permission-validation step fails before Terraform
	- Confirm workflow is using API-based permission checks (not deprecated/unsupported gcloud subcommands).
	- Recheck project and billing IAM role assignments for deploy service account.
	- Confirm required GCP variables are configured in the `prod` GitHub environment.
- Terraform init fails with `bucket doesn't exist`
	- Check `GCP_TF_STATE_BUCKET` points to the existing state bucket.
	- For a genuinely new deployment only, create its configured backend bucket.
	- Reapply backend bucket IAM roles for deploy service account.
- Terraform apply fails with `alreadyExists` for firewall, VM, or budget resources
	- Check whether the object already exists in GCP but is missing from Terraform state.
	- Import the existing resource into state instead of deleting and recreating it blindly.
	- For the firewall in this module, import ID format can be `projects/<project>/global/firewalls/allow-port-9021`.
	- Re-run `terraform plan` locally and confirm the drift is resolved before retrying CI apply.
- Apply succeeds but onboarding fails at SSH readiness
	- Confirm VM has external SSH reachability and project firewall allows SSH.
	- Confirm target VM name (`GCP_VM_NAME`) and zone values are correct.
- Tailscale onboarding fails with OAuth errors
	- Verify `TAILSCALE_OAUTH_CLIENT_ID`, `TAILSCALE_OAUTH_CLIENT_SECRET`, and `TAILSCALE_TAILNET` values.
	- If OAuth cannot mint key, configure `TAILSCALE_EPHEMERAL_AUTH_KEY` fallback and retry.
	- If the backend state is `NeedsMachineAuth`, approve the VM in the Tailscale admin console and rerun the workflow.
- Terraform plan shows a billing budget update even though the target project did not change
	- Check whether the budget filter is using `projects/<project_id>` instead of `projects/<project_number>`.
	- Use the canonical project number form expected by the Google provider to eliminate repeated normalization drift.
- Terraform apply wants to modify a running VM and requires stop acknowledgement
	- Remove non-essential instance settings that were added after the initial create if they do not provide required behavior.
	- If the setting must remain, explicitly allow stop-for-update behavior and schedule the apply accordingly.

## Local Terraform Commands (Optional)

Use local CLI only for development diagnostics. CI remains the source of truth.

From repository root:

```bash
cd googleCloud
cp -n terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your project and billing values.
cp -n backend.hcl.example backend.hcl
# Edit backend.hcl with the existing state bucket.
terraform fmt -check -recursive
terraform init -reconfigure -backend-config=backend.hcl
terraform validate
export USER_PROJECT_OVERRIDE=true
export GOOGLE_BILLING_PROJECT="<gcp-project-id>"
terraform plan
```

Local plan requires Google Application Default Credentials with access to the
project, billing account, and state bucket. Set `GOOGLE_BILLING_PROJECT` to a
quota project ID, not a billing account ID, and use `USER_PROJECT_OVERRIDE` to
send it with provider API requests. These exports apply only to the current
shell and do not configure the GitHub workflow.

The copied variable and backend files are ignored by Git; do not put credentials
or private keys in them. A plan does not apply changes; review it carefully
before any apply.