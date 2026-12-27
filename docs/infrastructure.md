# Infrastructure on AWS

The Terraform in [`infra/terraform/`](../infra/terraform/) describes the deployed demo of design [§7.6](design/02-architecture.md), with the network rules of §14.6, the cost limits of §17.3 and the deploy role of Appendix F. It was written for #47; the workflows that plan, apply and deploy it came with #48.

**It has not been applied.** The project's budget is $0, and the demo costs about $55 a month while it runs. Everything on this page that runs offline has been run. The deploy steps are written down for whoever funds an account, and the workflows skip themselves until their repository variables are set.

## What it creates

| Area | Resources |
| --- | --- |
| State and CI (`bootstrap/`) | An S3 bucket for Terraform state, with versioning, a KMS key, no public access and TLS only. Locking uses S3's own lock file, so there's no DynamoDB table. Also the account's GitHub OIDC provider and the two CI roles that plan and apply `envs/demo` (see [CI and deploys](#ci-and-deploys)). |
| Network | A VPC with two public subnets (load balancer and Fargate tasks) and two private subnets with no route out (the database). No NAT gateway. Rejected traffic goes to flow logs. |
| Entry | An HTTPS load balancer with an ACM certificate validated through Route 53. Port 80 only redirects to HTTPS. Access logs go to S3. |
| App | An ECS cluster on Fargate with two services: the agent API behind the load balancer, and the MCP server, which only the API can reach, at `mcp.relay.internal` (Cloud Map). An ECR repository with immutable tags. |
| Data | PostgreSQL 16 on RDS (`db.t4g.micro`), in the private subnets, encrypted with KMS, TLS required, 7 days of automated backups, not publicly accessible. |
| Secrets | Secrets Manager entries under `relay/demo/`, given to the tasks as container secrets. Terraform generates the session key, the agent tokens' ES256 key pair and the database passwords. Only the API task gets the private token key; the MCP task gets the public key as a plain setting (#155). You set the model keys and staff accounts yourself (see below). |
| Jobs | One task definition for one-off and scheduled jobs. EventBridge runs `make retention`'s job daily at 03:30 UTC, and the alarm-metrics job every 5 minutes. |
| Monitoring | CloudWatch log groups, the four alarms of design §13, an SNS topic for alerts, AWS Budget alerts at $30 and $60 a month, and a multi-region CloudTrail. |
| Deploy access | The deploy role of Appendix F, which only `main` of this repository can assume through the bootstrap stack's OIDC provider. It may push to the ECR repository, update the two services, run the job task and pass only the app's roles. |

### Who can talk to whom

- The internet reaches only the load balancer, on 443 (and 80, which redirects).
- The load balancer reaches only the API, on 8000.
- The API reaches the MCP server on 8001; nothing else reaches the MCP server.
- The API, the MCP server and the jobs reach the database on 5432; nothing else does.
- The tasks' only other traffic is HTTPS out, for ECR, Secrets Manager, CloudWatch and the model providers.

The tasks run in public subnets with a public IP because there's no NAT gateway, which would add about $32 a month. Their security groups still accept traffic only from the load balancer or the API.

The task roles have no AWS permissions at all: the app talks only to PostgreSQL, the MCP server and the model providers. The execution roles can read only the app's own secrets.

## Checks that cost nothing

| Command | What it checks |
| --- | --- |
| `make tf-check` | `terraform fmt`, then `init` and `validate` for each stack, then the tests in `envs/demo/tests/` |
| `make scan-iac` | Checkov over the Terraform, the Dockerfile and the workflows |
| `make tf-lock` | Refreshes the provider lock files after a provider version change |

All three run Terraform and Checkov from pinned container images, so you need only Docker.

The test in [`envs/demo/tests/plan.tftest.hcl`](../infra/terraform/envs/demo/tests/plan.tftest.hcl) plans the whole demo stack with the AWS provider mocked. It catches type errors, broken references and failed conditions, and asserts the network rules above. A mocked plan can't catch what only AWS rejects, such as a name that's already taken, a quota, or a value the API refuses. That still needs a real `terraform plan`.

### Checkov exceptions

Each skipped check has its reason next to it, in the same file. To list them all:

```sh
grep -rn "checkov:skip" infra/terraform
```

The skips fall into four groups:

- **Cost:**
  - no WAF;
  - a single-AZ database;
  - no Performance Insights or Container Insights;
  - no cross-region replication.
- **`terraform destroy` must remove everything:** no deletion protection on the load balancer or the database.
- **No NAT gateway:** public IPs on the tasks.
- **Logs and notifications:** no logging of the log buckets themselves, and no event notifications nobody would read.

## Cost

Design §17.3 estimates about $55 a month while the demo runs. The main parts are the two Fargate tasks, the load balancer, the database and its storage. Smaller costs are public IPv4 addresses (billed per hour), Secrets Manager entries, KMS keys, CloudWatch and CloudTrail. Model calls are separate, and capped by `DAILY_BUDGET_USD` in the app.

The AWS Budget sends an alert to the SNS topic at $30 and at $60 a month of actual spend. Destroy the demo when you aren't showing it.

## Deploying it

### Before you start

- An AWS account, with credentials in your shell for an administrator.
- A Route 53 hosted zone for the domain the API will use, such as `api.relay.example.com`.
- Terraform 1.11 or later, the AWS CLI, and Docker.

### 1. Create the state bucket

```sh
cd infra/terraform/bootstrap
terraform init
terraform apply
```

Note the outputs: `state_bucket`, `state_kms_key_arn`, `plan_role_arn` and `apply_role_arn`. This stack is applied once, and `terraform destroy` in `envs/demo` never touches it. It also creates the account's GitHub OIDC provider, which `envs/demo`'s deploy role reuses.

### 2. Point the demo at that state

```sh
cd ../envs/demo
cp backend.hcl.example backend.hcl            # fill in bucket and kms_key_id
cp terraform.tfvars.example terraform.tfvars  # fill in the domain, zone, web origins and alert email
terraform init -backend-config=backend.hcl
```

Both files are git-ignored. The app's settings come from `.env.example`'s values, and `app_settings` in `terraform.tfvars` overrides any of them. Settings that differ per environment, such as URLs, ports and secrets, are set by the Terraform itself.

### 3. Apply with no tasks running

The services can't start until an image exists in ECR, so the first apply starts them with no tasks:

```sh
terraform apply -var api_desired_count=0 -var mcp_desired_count=0
```

Confirm the SNS subscription email that AWS sends to `alert_email`; until you do, alarms and budget alerts reach no one.

### 4. Set the secrets Terraform doesn't generate

`terraform output secrets_to_set` lists them; each starts as a placeholder. Set each from a prompt, so the value stays out of your shell history:

```sh
read -rs VALUE && aws secretsmanager put-secret-value \
  --secret-id relay/demo/ANTHROPIC_API_KEY --secret-string "$VALUE"; unset VALUE
```

`STAFF_ACCOUNTS` takes the same JSON as in `.env.example`; `make staff-password` prints a hash for it.

### 5. Connect GitHub

The workflows read these repository settings (Settings → Secrets and variables → Actions). Most values are `terraform output` values:

| Name | Kind | Value |
| --- | --- | --- |
| `AWS_REGION` | variable | The region, such as `us-east-1` |
| `AWS_PLAN_ROLE_ARN` | variable | `terraform output plan_role_arn`, in `bootstrap/` |
| `AWS_APPLY_ROLE_ARN` | variable | `terraform output apply_role_arn`, in `bootstrap/` |
| `TF_BACKEND_HCL` | variable | The contents of `envs/demo/backend.hcl` |
| `TF_VARS_DEMO` | secret | The contents of `envs/demo/terraform.tfvars` (it holds the alert email) |
| `AWS_DEPLOY_ROLE_ARN` | variable | `terraform output -raw deploy_role_arn` |
| `ECR_REPOSITORY_URL` | variable | `terraform output -raw ecr_repository_url` |
| `ECS_CLUSTER` | variable | `terraform output -raw cluster_name` |
| `ECS_API_SERVICE`, `ECS_MCP_SERVICE` | variables | `terraform output -json services`: its `api` and `mcp` |
| `JOB_TASK_FAMILY` | variable | `terraform output -raw job_task_family` |
| `JOB_NETWORK` | variable | `terraform output -json job_network` |
| `DEMO_URL` | variable | `terraform output -raw api_url` |

The `demo` environment (Settings → Environments) already exists: it needs the maintainer's approval and accepts only `main`. The apply role trusts nothing else.

### 6. First deploy

Run the Deploy workflow by hand with **seed** ticked (Actions → Deploy → Run workflow). It builds and pushes the image, migrates, creates the database logins, loads the synthetic store and starts both services. Then raise the services to their usual size:

```sh
terraform apply   # api_desired_count and mcp_desired_count back to their defaults
```

Every later push to `main` that changes the app deploys by itself, without the seed.

## CI and deploys

| Workflow | When | What it does |
| --- | --- | --- |
| `terraform.yml`, check | Every change to the Terraform | `make tf-check`: format, validate and the mocked plan. Needs no AWS. |
| `terraform.yml`, plan | Pull requests from this repository | A real plan with the plan role, without taking the lock. A sticky comment lists the resources that change and the totals; the full diff stays on the runner. |
| `terraform.yml`, apply | Pushes to `main` that change the Terraform | Plans, then applies that plan, in the `demo` environment after the maintainer approves. |
| `deploy.yml` | Pushes to `main` that change the app, or by hand | Builds and scans the image, pushes it, registers new task definition revisions, migrates, rolls both services out, then runs the smoke test. |
| `uptime.yml` | Every 15 minutes, while enabled | Asks `/healthz` from GitHub's runners, outside AWS; a failed run emails the maintainer. |

**The CI roles.** The plan role can read everything in the account, including the state and the app's secrets, because a refresh reads them. Only this repository's pull requests can assume it; forks get no OIDC token. The apply role is an administrator, since the stack creates IAM roles, and only approved jobs in the `demo` environment can assume it. Neither role has stored keys.

**Rollback.** ECS's circuit breaker rolls back a deployment whose tasks don't become healthy, and the workflow then fails. If the tasks are healthy but the smoke test fails, the workflow puts both services back on the revisions they ran before. Migrations aren't rolled back, so they must keep working with the previous release: add first, remove later.

**The smoke test** (`tests/smoke/run.py`) checks the health endpoint, then three conversations:

- **C-101 asks for a refund under the limit**, and **C-104 reports a damaged lamp:** each turn must reach `done` with at least one agent, send text or a card, and send no error.
- **C-101 asks for a person:** this must open a ticket.

It checks structure, not wording, so it passes with the configured models and with the free scripted demo alike. With live models, each run makes a few model calls.

**After a Terraform change to a task definition,** run the Deploy workflow by hand. Terraform registers its revision with the `image_tag` image, which the deploy replaces with the commit's image. The scheduled jobs always run the latest revision.

## Web app on Vercel

The web app (`web/`) runs on Vercel's free plan, pointed at the load balancer:

1. Import the repository in Vercel, with `web` as the root directory.
2. Set `NEXT_PUBLIC_API_URL` and `API_URL` to the API's address (`terraform output -raw api_url`).
3. Add the web app's address to `web_origins` in `terraform.tfvars`, and apply, so the API accepts it.

Staff sign in with the accounts in the `STAFF_ACCOUNTS` secret.

## Uptime check

`uptime.yml` is disabled while no demo runs, so it doesn't add a skipped run every 15 minutes. Turn it on once `DEMO_URL` is set, and off again before destroying:

```sh
gh workflow enable uptime.yml
gh workflow disable uptime.yml
```

## Alarms

All four alarms notify the SNS topic.

| Alarm (design §13) | Fires when | Source |
| --- | --- | --- |
| Security event | Any refused MCP request, rejected handoff or suspected injection in a 5-minute window | A log metric filter on the MCP server's "mcp request refused" log line, plus the alarm-metrics job's security-event count |
| Approval queue | The oldest pending approval is 30 minutes old or more | The alarm-metrics job |
| Tool errors | More than 5% of tool calls fail, for two 5-minute windows in a row | The alarm-metrics job |
| Daily cost | Today's model spend reaches 80% of `DAILY_BUDGET_USD` | The alarm-metrics job |

The alarm-metrics job (`make alarm-metrics` locally) reads these numbers from the database every 5 minutes. It writes them to its log in CloudWatch's embedded metric format, under the `RelaySupportAgents` namespace, so no task needs CloudWatch permissions.

## Destroying it

Disable the uptime check first (`gh workflow disable uptime.yml`), then:

```sh
cd infra/terraform/envs/demo
terraform destroy
```

This removes everything except the bootstrap stack's state bucket and its KMS key:

- **Database:** deleted without a final snapshot.
- **Images and buckets:** the ECR images go with their repository, and the log buckets are emptied first.
- **Secrets:** deleted at once, with no recovery window.
- **The demo's KMS key:** scheduled for deletion; AWS removes it after 7 days, the shortest wait it allows.

To remove the state and the CI roles too, run `terraform destroy` in `bootstrap/` afterwards; the bucket must be empty first, versions included. Delete the repository variables, or the workflows will try to reach an account that's gone.
