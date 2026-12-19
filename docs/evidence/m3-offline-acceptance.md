# CensusETL technical acceptance

**Result:** passed  
**Scope:** offline  
**Application:** 1.0.0  
**Attempt:** 3fe6694881564feb82da0b0c2031738c  
**Started:** 2026-12-19T09:57:52.383821+00:00

This report records executed technical checks. It is not a client sign-off
or evidence of an external check marked `not_run` or `not_requested`.

## Check results

| Check | Status | Detail |
| --- | --- | --- |
| `runtime` | passed | Installed Python, DuckDB, and Polars checks completed. |
| `synthetic_etl` | passed | 24 synthetic observations; unchanged repeat, revisions, and failed-acquisition preservation. |
| `synthetic_audit` | passed | All current synthetic fields reconstructed from archived inputs. |
| `official_sample` | passed | Three authentic bundled population observations and six known source scalars. |
| `official_audit` | passed | All current official sample fields reconstructed from original archived bytes. |
| `recovery` | passed | Verified backup, restore to a new directory, and complete source reconstruction. |
| `configuration` | not_requested | No client configuration was supplied; the bundled examples define this offline scope. |
| `live_selection` | not_run | Live acquisition was not requested or no valid client configuration is available. |

## External acceptance gates

| Gate | Status | Detail |
| --- | --- | --- |
| `authenticated_api_data` | not_run | No fresh authenticated API statistical response has been checked in this attempt. |
| `windows_execution` | not_run | Acceptance has not completed on Windows in this attempt. |
| `client_sign_off` | not_run | Technical execution does not record a client's contractual sign-off. |
| `client_git_delivery` | not_run | Acceptance does not push code or verify a client-controlled Git remote. |

## Interpret this evidence

Offline synthetic checks validate workflow, revisions, and failure behavior.
The bundled sample contains original published Census values and is replayed
without networking. Source reconstruction compares the archived selection
with every analytical field using this application; it is not an independent
statistical estimator or a new request to the Census Bureau.

Live checks run only when explicitly selected. They use an isolated output
inside this acceptance attempt and force fresh source requests. The client's
configured production output is not used. API keys are never written to the
report. A successful public bulk check does not prove authenticated API access.

Review the JSON report for exact counts, platform information, generation
identifiers, paths, and the preserved source configuration.
