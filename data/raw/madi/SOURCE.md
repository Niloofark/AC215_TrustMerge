# data/raw/madi

The `use cases/companies/{base,easy,medium,hard}/input` folders of
[MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench), copied unchanged
from the team-pinned commit
[`062058d09c8abd97026e6d4e9908b433753f58d3`](https://github.com/wbsg-uni-mannheim/MaDI-Bench/tree/062058d09c8abd97026e6d4e9908b433753f58d3/use%20cases/companies).
Upstream folder names are preserved, so a full MaDI-Bench clone can replace this
subset later. Workflow notebooks, difficulty configuration, and generated upstream
outputs are not included.

- All input files were verified byte-for-byte against the pinned commit's Git blob
  hashes. Fusion and normalization gold files are copied only as benchmark inputs;
  test gold must remain held out from development and tuning.
- Read only: containers mount `data/raw` read-only at `/data/raw`.
- These CSVs and their supporting schemas, metadata, and gold files are intentionally
  tracked in Git so a checkout contains the inputs needed by the team and CI.
