# FactGate source lineage

FactGate is the current product name for the integrated delivery-evidence subsystem in
`00bot-harness`. It was named DeliveryGuard upstream and ProofGate in `00bot-harness` 1.0.0. It contains the complete implementation in the repository root, with no nested
upstream checkout.

- Historical product source: DeliveryGuard `v0.5.0`
- Upstream repository: <https://github.com/wzf1997/delivery-harness>
- Integrated commit: `916dd6c52b3723aef8da6f7d12aa51929c3c9bd4`
- Upstream release line at integration time: `v0.5.0`
- Integration date: 2026-11-23

The source is tracked directly by `00bot-harness` alongside the Python runtime. The upstream
`.git` directory is intentionally omitted. No Git submodule, external FactGate package, remote
checkout, or runtime download is used. The source repository, commit, branch, package, and release
links below retain the names that existed when those historical facts were recorded.

Validate the integrated tree from the repository root:

```sh
pnpm install --frozen-lockfile
pnpm check:factgate
node bin/00bot.js gate -C examples/synthetic-shop check
```
