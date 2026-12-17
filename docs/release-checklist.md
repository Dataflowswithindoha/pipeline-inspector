# v0.1.0 release gate

This ZIP is a **release candidate**, not an already-published GitHub release or a production certification. The baseline was downloaded from the user's repository main branch (ZIP comment confirms commit 40504ad4df3a3c3f89c79ecf0d0959fb369543a6 at retrieval).

## Technical release gates

- [x] Retain original SQL files and preserve fixture behavior.
- [x] Installable wheel, package resources and command-line entry point.
- [x] Explicit versioned source batches, idempotent retry and replay correction path.
- [x] Regression test CI matrix workflow and benchmark CI.
- [x] 52/52 local tests per engine, installed wheel demo and primary SQL benchmark correctness.
- [ ] Verify hosted GitHub Actions on the exact release commit.
- [ ] Select license and document redistribution terms with maintainer.
- [ ] Run a representative volume and concurrency test in the intended deployment.
- [ ] Document real source control provenance, cutoff guarantees and operator authorization.
- [ ] Verify backup/restore procedure, retention/security rules and operational monitoring for real data.

Local test results are in [verification.md](verification.md); remaining boxes are intentionally not marked complete.

## Publish on GitHub

1. Create a release-candidate branch from current main. Extract this ZIP to a separate directory and review a diff against your repository; move/delete the previous root benchmark/test directories as shown in the repo map. Keep Git history (.git) intact. Do not commit the database or virtual environment.
2. Commit the reviewed changes and open a PR. Confirm CI matrix and both benchmark jobs pass.
3. After merging, choose an unused tag such as v0.1.0-rc.1. The repository already displayed one tag at retrieval; inspect existing tags rather than overwriting one.
4. Publish a GitHub **prerelease**, attach the wheel/ZIP and verification results, and state single-writer scope and limitations. Do not label production ready until the deployment-specific release gates pass.
5. Once all release gates pass, update package version to 0.1.0, rerun build/tests, then create a distinct v0.1.0 tag and publish final release notes.

No GitHub write or tag creation was performed while preparing this archive.
