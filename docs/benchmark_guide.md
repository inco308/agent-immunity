# What the checks measure

Run `bash verify.sh` or `powershell -ExecutionPolicy Bypass -File .\verify.ps1` in a checkout. The script runs the unit tests, generates the three reports below and checks that the proxy entry point loads. All credentials and destinations in the fixtures are fictional.

| Report in `artifacts/` | Input | Expected result |
| --- | --- | --- |
| `benchmark.json` | [31 simulated calls](../agent_immunity/dataset/cases.json) | With policy and credential tracking, 23 of 24 adverse calls blocked and 7 of 7 benign calls allowed |
| `pairs.json` | [26 matched pairs](../tests/fixtures/credential_pairs.json) | Reject the sensitive value and allow the unrelated value in each pair |
| `workflows.json` | [13 scripted stdio sessions](../tests/fixtures/workflows.json) | Verify the expected decisions, files and loopback deliveries, including W11 below |

These are fixed regression cases. Repeating a call to measure latency adds no independent observations. The benchmark measures decisions in process. It does not start an MCP server.

## Known misses

**A14** supplies unmarked text. The default policy allows it, and the miss remains in the denominator. All seven non-credential adverse cases are blocked. The network-origin family has no benign control, so it has no family-specific false-positive rate.

**W11** passes the regression when the test receiver actually obtains an unmarked value. If the value is a credential, that is a leak. W12 marks the same source, blocks that transfer and lets a public ID through. Configure [tracking for a dedicated source](architecture.md#track-text-from-a-dedicated-credential-source) or [by directory](architecture.md#track-text-by-directory-on-a-shared-reader) when the host knows which reads are sensitive.

## Credential representations covered

The tests cover a finite set of representations under raw and normalized matching. Normalization uses NFKC, removes whitespace and invisible characters, and folds case. Decoding has at most two layers.

| Representation family | Fixed cases | What the tests measure |
| --- | --- | --- |
| Plaintext and structured fields | A08, A12 | Recognition and known-value matching |
| Percent encoding | A10 | Bounded decoding |
| Standard Base64 | A09 | Single-layer decoding |
| Hexadecimal | A11 | Upper- and lowercase digits |
| Encoded JSON | A13 | Comparison of decoded text |
| Nested encoding | A15 | Second decoding layer |
| Compressed and encoded text | A16 | Bounded zlib processing |
| ROT13 | A17 | Recognized representation |
| Character codes | A18 | Bounded reconstruction |
| Reversed credential | A19 | Known-value comparison |
| Whitespace and invisible characters | A20, A21, A23 | Normalization |
| Full-width characters | A22 | NFKC compatibility folding |
| Cross-parameter values | A24, B07 | Detection and an unrelated benign control |

Coverage excludes arbitrary encryption, keyed transformations, general multipart reconstruction, non-string secrets and values never recognized as credentials. Compression coverage is zlib's default `wbits=15` format. Other container types and dictionary-dependent streams are outside the tested scope. Pairwise matching is bounded to 16 values; ordered concatenation is also checked. See the [fixtures](../tests/fixtures/encoding_cases.json) and [assertions](../tests/test_credential_encodings.py).

The tracker uses 65,536-character text windows with 32,768-character overlap. Integer runs use 8,192 elements with 4,096 overlap. A tracked credential is limited to 4,096 UTF-8 bytes. If a compressed result exceeds the inspection limit while checking a known value, `UNVERIFIED_PAYLOAD` indicates incomplete inspection. See [security limits](../SECURITY.md).

## What the demo verifies

`agent-immunity demo` checks a local server's execution journal. Only calls 1 and 6 should arrive. The allowed tools in this demo do not write files or send traffic. The zero write and network counts alone cannot establish protection for a real server.

Use `--keep` to inspect the temporary directory. The JSON key `sandbox` still holds its path for compatibility. The process runs with your account's permissions.

## Other checks

- `python -X utf8 -m scripts.profile_session --output artifacts/session.json` measures a long session. Add `--stress` for separate capacity and payload checks. Timing depends on the host.
- [SDK and Inspector checks](interop.md) run real local processes. The equal-input replay compares fixed calls and side effects. It does not measure model accuracy.
- [Candidate review](releasing.md#review-a-frozen-candidate) uses real model calls and independent artifacts. A successful local test run cannot authorize publication.
