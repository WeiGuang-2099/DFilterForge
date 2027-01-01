# Score summary

Model: qwen3-1.7b-lcs-s2026. Split: seenfield. Run: seenfield-qwen3-1.7b-lcs-s2026-flip-2026-12-31. Cases: 128, items: 256.
Gold hash: 3508d2a4ec3e. Bootstrap: 1,000 case-level resamples, seed 17, nearest-rank 2.5 and 97.5 percentiles, index vectors shared by every metric, drawn from 128 cases.
List arm: flipped, an oracle. From each list of C4 the needed names it held are taken out and those it lacked are put in, by the reference answers, so no number here is a candidate system's.

## Conditions

| Condition | Items | Compile valid | Strong exact | Silent-wrong (all) | Silent-wrong (exec) | Over-abstention | Shortcut | Provider failed | Malformed | Gold-field recall | Cost USD/item | Latency p50 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C4 | 256 | 0.543 [0.480, 0.605] | 0.254 [0.195, 0.316] | 0.289 [0.230, 0.344] | 0.532 (74/139) [0.439, 0.622] | 0.000 [0.000, 0.000] | 0 | 0 | 2 | 0.280 full 0.035 at k<=16 | 0.000014 | 2891 |

Compile valid means C1 and C2 were accepted and run by pinned tshark only, so an accepted name outside the frozen catalog still counts as valid; C3 and C4 additionally bind the frozen catalog and check types, operators and values.

## Run settings

| Setting | Value |
| --- | --- |
| requested_model | qwen3-1.7b-lcs-s2026 |
| served_models | qwen3-1.7b-lcs-s2026 |
| served_models_distinct | 1 |
| served_model_changed | false |
| providers | - |
| providers_distinct | 0 |
| provider_changed | false |
| system_fingerprints | vllm-0.21.0-84f508c7 |
| system_fingerprints_distinct | 1 |
| reasoning_tokens_total | 0 |
| items_with_reasoning | 0 |
| thinking | uncontrolled |
| thinking_evidence_items | 256 |
| seed_requested | 17 |
| seed | uncontrolled |
| temperature | 0.0 |
| max_output_tokens | 2048 |
| json_mode | true |
| provider_order | - |
| allow_fallbacks | n/a |
| timeout_seconds | 120.0 |

## Spend

Price-derived USD: 0.0035. Provider reported USD: n/a. Charged upper bound: 0.0036.

## Notes

Not measured: C2-C1 (condition_not_run); C4-C2 (condition_not_run); C4-C3 (condition_not_run); false_ready (no_non_ready_gold); repair_at_1 (not_run); slot_match (no_non_ready_gold)

Files: summary.json, outcomes.jsonl, receipts/.
