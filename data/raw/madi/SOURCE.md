# data/raw/madi

The `use cases/companies` folder of [MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench), copied unchanged
(same folder names as upstream, so a full MaDI-Bench clone can replace it here later).

- Copied from upstream commit `f6b2b7b0`. The team guide pins `062058d09c8abd97026e6d4e9908b433753f58d3`
  (9 Oct 2026); re-copy from that commit before relying on scores.
- Read only: containers mount `data/raw` read-only at `/data/raw`.
- Committed to git for MS2 (small files); to move it to DVC later: `git rm -r --cached data/raw && dvc add data/raw`.
