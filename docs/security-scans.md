# Security scans and the SBOM

Every pull request, every push to `main` and a weekly run (Mondays, 05:00 UTC) go through the scans below, in [`.github/workflows/security.yml`](../.github/workflows/security.yml). A scan fails its job when it finds something at or above the level in the table. Each job runs a `make` target, so any finding can be reproduced locally (Docker and uv needed):

```bash
make security        # all four scans below
make sbom            # the SBOMs, written to .cache/security/
```

| Job | Make target | Tool | What it checks | Fails on |
| --- | --- | --- | --- | --- |
| Dependency audit | `make audit-deps` | pip-audit 2.10.1, npm audit | Every locked Python package (`uv.lock`, all groups) and the web app's `package-lock.json` | pip-audit: any known vulnerability. npm: high or critical |
| Secret scan | `make scan-secrets` | gitleaks 8.30.1 | The whole git history | Any finding |
| Image scan | `make scan-image` | Trivy 0.77.0 | The app image's OS and Python packages, and secrets in its files | High or critical vulnerabilities that have a fix; any secret |
| Misconfiguration scan | `make scan-iac` | Checkov 3.4.17 | The Dockerfile, the GitHub Actions workflows and, once it exists, the Terraform (#47) | Any failed check |

CodeQL runs separately, through GitHub's default setup for Python, JavaScript/TypeScript and Actions. Its results are in the repository's Security tab.

Checkov rates checks by severity only with a paid platform key, so it fails on every failed check, not only high ones.

## The app image

The [`Dockerfile`](../Dockerfile) builds one image for both the agent API and the MCP server. Two ECS services run it with different commands (design §7.6):

| Service | Command | Port |
| --- | --- | --- |
| Agent API | the default (`python -m relay_support_agents.api`) | 8000 |
| MCP server | `python -m relay_support_agents.mcp_server`, with `HEALTH_PORT=8001` | 8001 |

The image runs as an unprivileged user (uid 10001) that can read the code but not change it. It holds only the runtime dependencies from `uv.lock`, the source, `policies/` and `config/`, and no `.env`. Its health check opens a TCP connection to `HEALTH_PORT`. `make image` builds it.

## Pinned versions

- **Python and web dependencies:** locked in `uv.lock` and `web/package-lock.json`. CI installs with `uv sync --locked` and `npm ci`.
- **Base images and scanner images:** pinned by tag and digest, in the `Dockerfile` and at the scan section of the `Makefile`. Update the tag and the digest together.
- **GitHub Actions:** pinned to a full commit SHA, with the version in a comment, such as `actions/checkout@3d3c42e… # v7.0.1`. To update one, find the new tag's commit with `gh api repos/OWNER/REPO/commits/TAG --jq .sha`.

## When a scan fails

Fix the finding: upgrade the package (`uv lock --upgrade-package NAME`, or `npm update NAME` in `web/`), rotate and remove a real secret, or change the configuration. Add an exception only for a false positive or a risk that is accepted on purpose, with the reason next to it:

| Tool | Where exceptions go |
| --- | --- |
| gitleaks | `.gitleaksignore`: one fingerprint per finding, from gitleaks' report |
| Trivy secrets | `trivy-secret.yaml`: an allow rule narrowed by path and text |
| Trivy vulnerabilities | a `.trivyignore` file with the CVE ID (none so far) |
| Checkov | a `# checkov:skip=CHECK_ID: reason` comment in the flagged file |
| pip-audit | `--ignore-vuln ID` in the `audit-deps` target (none so far) |

The current exceptions:

- **gitleaks:** two historical findings of a JWT-shaped string in a redaction test. It is synthetic (`{"sub":"C-101"}`, signature "signature-value"). The test now builds the string at runtime.
- **Trivy secrets:** `{"type": "service_account"}` in the Anthropic SDK's docstrings. That's a setting value, which Trivy's GCP service-account rule mistakes for a key.
- **Checkov `CKV_GHA_7`:** skipped in `nightly.yml` and `sbom.yml`. Their manual-run inputs choose which evals run or which release gets an SBOM; neither builds anything that ships.

The scan ignores high and critical vulnerabilities in the Debian base image that have no fix yet (`--ignore-unfixed`). On 2026-12-25 there were 53, all rated high. When a fix ships, the weekly run fails until the base image digest is updated.

## The SBOM

Each published release gets CycloneDX SBOMs, made with Syft 1.58.0 by [`.github/workflows/sbom.yml`](../.github/workflows/sbom.yml):

- `relay-support-agents-[tag]-source.cdx.json`: the locked Python and web dependencies and the GitHub Actions in use;
- `relay-support-agents-[tag]-image.cdx.json`: the app image's OS and Python packages. Releases from before the Dockerfile existed, such as v0.5.0, have no image SBOM.

The workflow runs when a release is published. To attach SBOMs to an earlier release, run it by hand with the tag:

```bash
gh workflow run sbom.yml -f tag=v0.5.0
```
