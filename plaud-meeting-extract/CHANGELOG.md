# Changelog

## 1.0.0

First release.

| Component | Version | Contents |
|---|---|---|
| `core_instructions` | 1.0.0 | Workflow, reconciliation guide, Plaud notes |
| `prompts` | 1.0.0 | Inventory pass, draft pass, record model |
| `domain_profiles` | 1.0.0 | `general`, `fuzzys-toast` |
| `schema` | 1.0.0 | Records, inventory, dispositions, context pack |
| `validators` | 1.0.0 | `mx.py` and `mxlib` |
| `source_adapter` | 1.0.0 | Plaud adapter, guard hook, capture hook |
| `benchmark` | 1.0.0 | Scorer, rubric, 24 locked regression cases |

Measured at release:

- Unit tests pass.
- The scorer selftest passes on every case.
- No model has been scored on the regression set. The release targets in
  `benchmark/targets.json` are proposed targets.
