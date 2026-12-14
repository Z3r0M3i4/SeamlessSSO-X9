# Seamless SSO X9

Azure AD / Microsoft Entra ID username enumeration utility for authorized security assessments.

[Leia em Português](README-pt.md)

## Overview

Seamless SSO X9 checks candidate User Principal Names (UPNs) against the Microsoft login `GetCredentialType` flow and classifies each attempt as `VALID`, `INVALID`, `UNKNOWN`, or `ERROR`.

The tool is intended for controlled Red Team and penetration-testing engagements where an operator needs to:

- Validate whether candidate usernames follow a real tenant naming pattern.
- Reduce noise before password spraying or other identity-focused tests.
- Process username or complete email lists with rate limiting and jitter.
- Rotate proxies and User-Agent values.
- Resume interrupted jobs from an incremental checkpoint.
- Detect unreliable enumeration behavior with a canary account.

This is not a supported Microsoft directory-enumeration API. Microsoft can change, normalize, throttle, or suppress the response behavior at any time. A canary improves confidence but does not guarantee accuracy.

## Why this approach matters

OneDrive-based enumeration is valuable, but it depends on artifacts that may not exist or may not match the data available at the start of an engagement. A nominal corporate email list can contain aliases, secondary SMTP addresses, or addresses that are not the users' primary UPNs. In addition, a valid Entra ID account may never have had OneDrive provisioned, so the absence of a personal OneDrive site is not proof that the identity does not exist.

Seamless SSO X9 validates candidate authentication identifiers through the Microsoft login flow instead of depending on OneDrive URL patterns or site provisioning. This makes it useful as a complementary path when OneDrive enumeration returns incomplete or negative results: operators can transform known naming data into candidate UPNs, test those candidates directly, and distinguish identity evidence from OneDrive provisioning evidence.

The two techniques answer different questions:

- OneDrive enumeration asks whether a predictable personal-site artifact is externally observable.
- Seamless SSO X9 asks whether the Microsoft authentication flow recognizes the candidate identifier.

Neither signal should be treated as absolute on its own. Correlating them provides stronger coverage and helps explain false negatives caused by aliases, non-primary addresses, naming differences, or unprovisioned OneDrive accounts.

## Authorization notice

Use this tool only against tenants and identities explicitly covered by a valid authorization. Username enumeration produces sensitive client data and may trigger identity-provider alerts, proxy logs, or Microsoft security controls.

## How it works

For every candidate UPN, the tool sends a request to:

```text
https://login.microsoftonline.com/common/GetCredentialType
```

The response is mapped to the following states:

| State | Meaning | Checkpoint behavior |
| --- | --- | --- |
| `VALID` | The current response indicates that the account exists. | Marked as processed. |
| `INVALID` | The current response indicates that the account does not exist. | Marked as processed. |
| `UNKNOWN` | HTTP succeeded, but the response was not conclusive. | Preserved in history and retried on a future run. |
| `ERROR` | Timeout, proxy failure, connection error, or non-200 HTTP response. | Preserved in history and retried on a future run. |

The current parser treats `IfExistsResult` values `0`, `5`, and `6` as valid, `1` as invalid, and any other value as unknown.

## Features

- Mutually exclusive username-list and full-email-list modes.
- Configurable delay, jitter, throttling pause, and retry behavior.
- Canary validation before the main enumeration begins.
- TXT, CSV, and JSON outputs.
- Incremental, atomic JSON checkpoint and statistics writes.
- Resume support without permanently classifying transport errors as invalid users.
- Proxy rotation after a configurable number of responses.
- Optional proxy validation through `https://ifconfig.me`.
- Fixed or randomly rotated User-Agent values.
- Debug logging for request and response troubleshooting.

## Requirements

- Python 3.10 or newer.
- Internet access to Microsoft login endpoints.
- Optional authorized HTTP proxies.

All runtime dependencies and their transitive dependencies are pinned in `requirements.txt`.

## Installation

```bash
git clone https://github.com/YOUR-USER/SeamlessSSO-X9.git
cd SeamlessSSO-X9

python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

mkdir -p users outputs logs
```

Display the built-in help:

```bash
python3 seamless_sso_x9.py --help
```

## Input formats

### Username list

Use `--user-list` with `--domain`. Each non-empty line must contain only the username portion:

```text
john.doe
jane.smith
svc.backup
```

The command below converts them to `john.doe@example.com`, `jane.smith@example.com`, and `svc.backup@example.com`:

```bash
python3 seamless_sso_x9.py \
  --user-list ./users/usernames.txt \
  --domain example.com
```

### Full email list

Use `--mail-list` when each non-empty line already contains a complete UPN:

```text
john.doe@example.org
jane.smith@example.org
svc.backup@example.org
```

```bash
python3 seamless_sso_x9.py \
  --mail-list ./users/emails-to-check.txt
```

`--mail-list` and `--user-list` are mutually exclusive. Exactly one is required.

## Complete examples

All domains, filenames, and canary accounts below are fictitious. Replace them only with data covered by the engagement authorization.

### Username list with a domain

```bash
python3 seamless_sso_x9.py \
  --user-list /opt/SeamlessSSO-X9/users/usernames.txt \
  --domain example.com \
  --sleep-time 20.0 \
  --jitter-percent 25 \
  --throttling-time 350 \
  --max-retries 3 \
  --retry-delay 15 \
  --canary-test "definitely-not-a-user-7f3c2a@example.com" \
  --output-file ./outputs/out.usernames_example.com.csv \
  --output-format csv \
  --checkpoint-file ./outputs/usernames_example.com.checkpoint \
  --stats-file ./logs/stats.usernames_example.com.json \
  --user-agent-file ./configs/user-agents.txt \
  --proxy-list ./configs/proxies/proxy-list.txt \
  --number-requests-per-ip 1 \
  --test-proxies
```

### Complete email list

```bash
python3 seamless_sso_x9.py \
  --mail-list /opt/SeamlessSSO-X9/users/emails-to-check.txt \
  --sleep-time 15.0 \
  --jitter-percent 25 \
  --throttling-time 350 \
  --max-retries 3 \
  --retry-delay 10 \
  --canary-test "definitely-not-a-user-91bd4e@example.org" \
  --output-file ./outputs/out.emails_example.org.csv \
  --output-format csv \
  --checkpoint-file ./outputs/emails_example.org.checkpoint \
  --stats-file ./logs/stats.emails_example.org.json \
  --user-agent-file ./configs/user-agents.txt \
  --proxy-list ./configs/proxies/proxy-list.txt \
  --number-requests-per-ip 1 \
  --test-proxies
```

The repository proxy file contains RFC 5737 documentation addresses. They are placeholders and are not expected to pass `--test-proxies`. Replace them with authorized proxy endpoints before enabling proxy validation.

## Command-line reference

### Input selection

#### `--mail-list PATH`

Reads complete email addresses or UPNs, one per non-empty line.

- Mutually exclusive with `--user-list`.
- Does not use `--domain`.
- Required when `--user-list` is not provided.

#### `--user-list PATH`

Reads username fragments, one per non-empty line, and appends the value supplied through `--domain`.

- Mutually exclusive with `--mail-list`.
- Requires `--domain`.
- Required when `--mail-list` is not provided.

#### `--domain DOMAIN`

Domain appended to every value loaded through `--user-list`.

- Required with `--user-list`.
- Accepts `example.com` or `@example.com`.
- Ignored by `--mail-list` mode.

### Timing and throttling

#### `--sleep-time SECONDS`

Base delay between candidates.

- Type: floating-point number.
- Default: `2.0` seconds.
- Jitter is calculated from this value.
- Use a non-negative value.

#### `--jitter-percent PERCENT`

Applies a random positive or negative variation to `--sleep-time`.

- Type: integer.
- Default: `0`.
- Expected range: `0` to `100`.
- Example: `--sleep-time 20 --jitter-percent 25` produces delays between approximately 15 and 25 seconds.
- Values outside the expected range are not rejected by the CLI and should not be used.

#### `--throttling-time SECONDS`

Pause applied when the response contains a non-zero `ThrottleStatus`.

- Type: integer.
- Default: `300` seconds.
- The tool resumes automatically after the pause.

### Retry behavior

#### `--max-retries COUNT`

Maximum total attempts for a candidate when requests fail or remain inconclusive.

- Type: integer.
- Default: `3` attempts.
- This value represents total attempts, not three retries after an initial request.
- A final `ERROR` or `UNKNOWN` result is not marked as processed and can be attempted again on a future execution.

#### `--retry-delay SECONDS`

Fixed delay between attempts for the same candidate.

- Type: integer.
- Default: `8` seconds.
- Applied to transport errors, non-200 responses, and inconclusive HTTP 200 responses.

### Canary validation

#### `--canary-test EMAIL`

Tests a known-nonexistent account before processing the main list.

- The canary should use the same authorized tenant domain as the target list.
- It should be a username that is confidently known not to exist.
- The expected response is `IfExistsResult=1`.
- If the canary appears valid or returns an inconclusive response, the tool prompts the operator before continuing.
- Omitting this option disables the preflight reliability check.

### Output and resume files

#### `--output-file PATH`

Destination for enumeration results.

- Default: `valid_users.txt`.
- The file contains all states, not only valid users.
- Existing compatible content is preserved and missing checkpoint history is synchronized.
- The output path cannot collide with inputs, the checkpoint, stats, the script, or `requirements.txt`.

#### `--output-format {txt,csv,json}`

Selects the serialization format used by `--output-file`.

- Default: `txt`.
- `txt`: one human-readable result per line.
- `csv`: columns for email, state, `IfExistsResult`, HTTP status, proxy, message, and timestamp.
- `json`: summary counters plus the complete result history.
- The format is controlled by this option, not by the filename extension.

#### `--checkpoint-file PATH`

JSON state file used to resume interrupted executions.

- Default: `enumeration.checkpoint`.
- Written atomically after every recorded result.
- Definitive valid and invalid users are skipped on resume.
- Error and unknown entries remain eligible for later attempts.
- Legacy checkpoints are normalized when loaded.

#### `--stats-file PATH`

Continuously updated execution statistics.

- Default: `enumeration.stats`.
- The content is JSON regardless of the filename extension.
- Includes counters, processing rate, ETA, throttle count, and consecutive errors.
- Written atomically after every candidate.

### User-Agent selection

#### `--user-agent STRING`

Uses the supplied User-Agent for every request.

- If neither User-Agent option is provided, the tool uses its built-in Windows/Chrome-like value.
- If both `--user-agent` and `--user-agent-file` are supplied, the fixed `--user-agent` value takes precedence for requests.

#### `--user-agent-file PATH`

Loads one User-Agent per non-empty line and randomly selects one for each request.

- The repository includes `configs/user-agents.txt` as a sample list.
- A fixed `--user-agent` takes precedence if both options are supplied.

### Proxy handling

#### `--proxy-list PATH`

Loads one proxy URL per non-empty line.

Expected format:

```text
http://IP:PORT
```

- The same proxy is passed to the HTTP and HTTPS settings in `requests`.
- Without this option, the tool makes requests through the default `requests` networking behavior.
- The bundled proxy list is a non-functional documentation template.

#### `--number-requests-per-ip COUNT`

Number of completed HTTP responses before rotating to the next proxy.

- Type: integer.
- Default: `10`.
- Effective only when `--proxy-list` is supplied.
- A value of `1` rotates after every completed response.

#### `--test-proxies`

Validates every configured proxy before enumeration.

- Disabled by default.
- Requires `--proxy-list` to have an effect.
- Sends a request through each proxy to `https://ifconfig.me`.
- Exits if none of the configured proxies pass validation.

### Diagnostics

#### `--debug`

Enables debug-level logging.

Debug output can include full candidate UPNs, request payloads, response headers, response bodies, User-Agent values, proxy URLs, and exception details. Treat captured terminal output as sensitive engagement evidence.

#### `-h`, `--help`

Prints the built-in command reference and exits.

## Output examples

### TXT

```text
john.doe@example.com | [VALID] | IfExistsResult=0 | HTTP=200 | Proxy=Direct
jane.smith@example.com | [INVALID] | IfExistsResult=1 | HTTP=200 | Proxy=Direct
svc.backup@example.com | [ERROR] | IfExistsResult=-1 | HTTP=503 | Proxy=Direct
```

### CSV

The `valid` column carries the result state: `VALID`, `INVALID`, `UNKNOWN`, or `ERROR`.

```csv
email,valid,if_exists_result,http_status,proxy_used,message,timestamp
john.doe@example.com,VALID,0,200,Direct,USUARIO VALIDO,2026-01-01T12:00:00
```

### JSON

JSON output includes summary counters and a `results` array. It is rewritten atomically after every result to keep it valid during interrupted runs.

## Resume behavior

Use the same input, output, checkpoint, and output format to continue an interrupted job:

```bash
python3 seamless_sso_x9.py \
  --mail-list ./users/emails-to-check.txt \
  --output-file ./outputs/results.json \
  --output-format json \
  --checkpoint-file ./outputs/results.checkpoint
```

The tool loads the checkpoint, removes definitively processed UPNs from the pending list, synchronizes missing results into the output, and retries previous `ERROR` and `UNKNOWN` entries.

## Operational notes

- Use a canary from the same tenant domain to measure behavior relevant to that tenant.
- Public proxies can log destination, timing, and connection metadata. Use only authorized infrastructure.
- `--test-proxies` contacts a third-party service before enumeration.
- Keep username lists, outputs, checkpoints, stats, and debug logs out of public repositories.
- Use separate output and checkpoint files for each tenant and input batch.
- The default Microsoft response behavior is not guaranteed to remain stable.

