# Token baseline (TASK-383)

Static byte counts; tokens are approximated as `ceil(bytes / 4)`.

| Metric | before | after |
| --- | ---: | ---: |
| sessionStart.total | 23129 | 12029 |
| sessionStart.usingAxon | 12672 | 1533 |
| sessionStart.digest | 1773 | 1773 |
| sessionStart.hygieneFull | 0 | 0 |
| sessionStart.other | 8684 | 8723 |
| skillCatalog.total | 10227 | 10227 |
| taskLoad | 599317 | 599317 |
| stateOutputs.preflight | 2664 B | 2664 B |
| stateOutputs.policyPropose | unavailable (exit 2: ERROR: ship authorization proposal requires step=ship) | unavailable (exit 2: ERROR: ship authorization proposal requires step=ship) |
| stateOutputs.shipCreateMr | unavailable (exit 2: ERROR: ship create-mr requires step=ship) | unavailable (exit 2: ERROR: ship create-mr requires step=ship) |

Delta `sessionStart.total`: -11100 B (-47.99%).

## Re-run

```
python3 plugins/axon/scripts/token_baseline.py --out plugins/axon/tests/bench/token-baseline.json --label after
```

## Update `SESSION_START_BUDGET`

Re-measure with the command above, set `SESSION_START_BUDGET` in `plugins/axon/scripts/prose_budget.py` to `ceil(after.sessionStart.total * 1.03 / 500) * 500`, and name the task and the measured value on the ceiling's comment line.

## Limitations

- Bytes are static; tokens are approximate (`ceil(bytes / 4)`).
- No host runtime tokens are measured; cloud polling is unchanged.
- Hosts without a SessionStart hook (Codex, Gemini, Antigravity, Cursor rule) do not get the saving.
- `unavailable` state outputs could not run in the hermetic fixture; they are not guessed.
