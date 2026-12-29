# Solana Block Impact

[![Tests](https://github.com/shelbygrayman/solana-block-impact/actions/workflows/test.yml/badge.svg)](https://github.com/shelbygrayman/solana-block-impact/actions/workflows/test.yml)

A single v1 transaction can stop a v0 reader from fetching an entire block. In the three blocks below, that would hide 637 v1 transactions **plus 367 older transactions**. Block Impact measures both numbers from a saved capture.

The Python 3.10+ CLI works offline without dependencies, keys or telemetry. A separate [optional probe](#verify-the-model-on-public-mainnet) can compare the model with live RPC responses.

## One minute demo

Clone the repo and compare two request settings on the same mainnet sample.

```sh
git clone https://github.com/shelbygrayman/solana-block-impact.git
cd solana-block-impact
python3 block_impact.py mainnet.jsonl --max-version 0
python3 block_impact.py mainnet.jsonl --max-version 1 --json
```

The first command exits 1 intentionally. It models a full block reader capped at v0.

```text
getBlock full | version cap 0 | 1,004 transactions
3 of 3 blocks rejected by version
1,004 blocked | 637 above cap | 367 otherwise readable
First rejected slot 487294674
```

The second exits 0. It tests a request ceiling only. Verify that your decoder and downstream storage actually support the versions you request.

## Check outgoing requests before deployment

Run the check against the JSON bodies your app sends to its RPC transport. A version setting on one batch member says nothing about the other calls in that batch. This offline check identifies the exact line and item where the app requests too little or exceeds its decoder's capabilities.

Try these two synthetic lookups. Both share one HTTP body. The second omits the version setting, so the command exits 1.

```sh
python3 request_check.py - <<'JSONL'
[{"jsonrpc":"2.0","id":1,"method":"getBlock","params":[42,{"maxSupportedTransactionVersion":1}]},{"jsonrpc":"2.0","id":2,"method":"getTransaction","params":["redacted"]}]
JSONL
```

```text
Requests 2 | Checked 2 | Failed 1 | Required v1 | Decoder v1
Line 1, item 2 | getTransaction | omitted_cap
```

Save one compact JSON object or nonempty batch per line. Use a single policy per file. In CI, capture outgoing requests at a test transport before sending them, redact sensitive values, and keep captures out of git.

```sh
python3 request_check.py captures/requests.jsonl --json
python3 request_check.py captures/v0.jsonl --require-version 0 --decoder-max 0
```

The default policy requires v1 reads and assumes the application can decode through v1. Set both flags to match the actual reader. A v0-only decoder cannot satisfy a v1 requirement. Confirm decoder support before raising a request ceiling.

| Finding | What to check |
| --- | --- |
| `omitted_cap` | Without `maxSupportedTransactionVersion`, the RPC allows only legacy transactions. This includes shorthand encoding strings. |
| `below_required` | The reader needs v1 but the request allows only legacy and v0. |
| `above_decoder` | The request can return a version above the declared decoder ceiling. |
| `invalid_cap` | Use the JSON integer 0 or 1. The checker rejects strings, booleans, null and unmodeled values. |

The check covers [getTransaction](https://solana.com/developers/docs/rpc/http/gettransaction) and [getBlock](https://solana.com/developers/docs/rpc/http/getblock) with full or accounts details. Signatures and none are exempt from version checks, though malformed caps still count as findings. Other methods are counted as ignored. No transaction contents, signatures or IDs appear in reports.

* Exit 0 means all checked calls satisfy the policy.
* Exit 1 means at least one finding. `--limit` caps the examples shown, default 20. Totals always include every finding. Line and item numbers start at 1.
* Exit 2 means invalid input, an inconsistent policy, or no applicable evidence. A signatures-only sample cannot pass the gate.

This checks request settings only. It does not validate signatures, all RPC options, decoder behavior or the actual versions at a slot. For the latter, use the inventory check above.

### Batch benchmark

Run `python3 bench_requests.py`. Each of 2,500 synthetic batches contains eight calls. Every body contains the version key. Among 20,000 calls, the checker finds 5,000 omissions, 2,500 caps below v1 and 2,500 string caps. Another 5,000 meet the policy, 2,500 are exempt and 2,500 use another method.

Two local runs on Linux x86_64 with Python 3.12.16 had medians of **62.838 ms** and **126.516 ms**. Each used seven timed passes after one warmup. Timing varies with host load. This includes in-memory JSONL parsing and analysis, excluding fixture generation, network, disk and report serialization. Each run checks category totals.

## Why a count by version can mislead

Under the [getBlock rules](https://solana.com/developers/docs/rpc/http/getblock), a version above the requested ceiling causes error `-32015` for the entire full or accounts response. A successful signatures-only probe therefore tells you little about whether your production consumer can read a block. A provider returning a failed response cannot tell you how many transactions it contained. Collect your sample independently using a compatible reader.

[This provider report](https://x.com/BoltRPC/status/2136493435288686695) and [this SDK discussion](https://x.com/nykdotdev/status/2137000494690111999) motivated the test. The model uses the documented RPC rules, independent of either author's test results.

## Sample provenance

On 29 December 2026 I transcribed the version counts from three consecutive block pages on Solana Explorer. The totals match the [independent count from the backfill test](https://github.com/shelbygrayman/solana-replay-check/actions/runs/52464110264) over the same slots.

| Mainnet slot | Legacy | v0 | v1 | v2 | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| [487294674](https://explorer.solana.com/block/487294674) | 40 | 91 | 232 | 0 | 363 |
| [487294675](https://explorer.solana.com/block/487294675) | 43 | 119 | 275 | 0 | 437 |
| [487294676](https://explorer.solana.com/block/487294676) | 33 | 41 | 130 | 0 | 204 |
| Total | 116 | 251 | 637 | 0 | 1,004 |

This small sample is useful for reproduction. It cannot establish network-wide adoption. The example above is a model prediction. Run the optional probe to check current responses.

## Verify the model on public mainnet

The optional probe makes nine read-only requests to `https://api.mainnet.solana.com` before retries. The ordinary CLI and unit tests remain offline.

```sh
python3 live_compare.py
```

For each of the three sample slots, the probe sends the following finalized `getBlock` requests with JSON encoding and rewards disabled.

| Detail | Maximum version | Check |
| --- | ---: | --- |
| Full | 1 | Compare the blockhash and version counts with the pinned sample. Collect the first signatures. |
| Signatures | 0 | Compare the blockhash and the complete ordered ID list with the first response. |
| Full | 0 | Compare the actual version rejection or successful read with the offline prediction. |

The expected outcome is a successful full v1 read and a successful signatures-only v0 read alongside error `-32015` for the full v0 read. Only that specific RPC error counts as a version rejection. The probe compares observations from one public provider. It cannot establish SDK readiness or provider-wide behavior.

* Exit 0 means the sample matches the model and the control reads agree.
* Exit 1 means complete observations disagree with the predicted behavior.
* Exit 2 means insufficient evidence. Check endpoint availability, history, response size and sample consistency. The probe retries HTTP 429 twice and never treats a transport failure as a version rejection.

Manual runs of [Block Impact](.github/workflows/test.yml) run this probe after all three offline test jobs pass. Pushes and pull requests only run offline checks. The output contains aggregate counts and public slots, with no raw transaction payloads.

## Use your own blocks

Pass one object per line. Use one cluster and an explicit, unique numeric slot per object. Feed full or accounts responses that include each transaction's version. The checker reads only version fields and counts. It does not validate block ancestry, payloads, finality or whether a capture omitted entire slots.

```json
{"slot":42,"transactions":[{"version":"legacy"},{"version":0},{"version":1}]}
{"slot":43,"result":{"transactions":[{"version":0}]}}
```

An augmented getBlock result or a JSON-RPC response with the requested slot added at the top level both work. To avoid sharing payloads, supply local counts in the format used by mainnet.jsonl. Every version bucket and the total must be explicit.

```sh
python3 block_impact.py capture.jsonl --max-version omitted --details accounts --json
python3 block_impact.py - --max-version 0 --details signatures < capture.jsonl
```

| Option | Meaning |
| --- | --- |
| `--max-version omitted` | Model a request without maxSupportedTransactionVersion, which permits legacy only. |
| `--max-version 0` | Allow legacy and v0. This is the default for comparison. |
| `--max-version 1` | Also allow v1. |
| `--max-version 2` | Hypothetical ceiling only. All inputs containing v2 are marked as scenarios. |
| `--details` | Model full, accounts, signatures or none. The last two bypass this version check, but provide no full payloads. Input still requires version evidence. |
| `--json` | Include counts and every affected slot, sorted numerically. |

Exit 0 means no modeled version rejection. Exit 1 means one or more requests would be rejected. Exit 2 means the supplied evidence is incomplete, malformed or unsupported. No partial report is printed. Invalid versions, duplicate slots, RPC errors and conflicting totals fail closed. Using a newer ceiling alone does not verify SDK readiness. See [Solana's December 24 changelog](https://solana.com/news/solana-changelog-december-24-2026) for experimental v2 context.

## Check a saved RPC response

If you saved the full JSON-RPC response to `block.json`, pass the exact slot you requested. This example uses the first sample slot. The small Python command adds the slot to the envelope and writes one line. Run these commands in Bash.

```bash
set -o pipefail
python3 -c 'import json,sys; r=json.load(sys.stdin); print(json.dumps(dict(r,slot=int(sys.argv[1]))))' 487294674 < block.json |
  python3 block_impact.py - --max-version 0 --details full --json
```

For CI, use a representative capture from a reader that can fetch all sampled blocks. Keep the capture outside git if it contains private data. A green check only covers the supplied sample. The [workflow](.github/workflows/test.yml) shows how to assert the expected rejection and the compatible case separately.

If a reader already missed transactions, [Solana Replay Check](https://github.com/shelbygrayman/solana-replay-check) can compare its stored rows with finalized transaction IDs and stage missing payloads.

## Benchmark

```sh
python3 -m unittest -v
python3 bench.py
```

Both synthetic fixtures contain 1,000 v1 transactions and 99,000 v0 transactions. A v0 reader sees very different outcomes depending on how the v1 transactions are distributed.

| Distribution | Requests rejected | Transactions blocked | Median |
| --- | ---: | ---: | ---: |
| All v1 in ten blocks | 10 / 1,000 | 1,000 | 85.639 ms |
| One v1 in each block | 1,000 / 1,000 | 100,000 | 97.657 ms |

Seven runs after one warmup, including in-memory JSONL parsing and analysis. Network, disk, fixture generation and report serialization are excluded. See [results.json](results.json) for the raw runs. This benchmark measures a minimal input shape. Full RPC payloads will take more time to parse.
