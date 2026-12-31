# Releasing VerdiClip

Releases are automatic. Versions follow [SemVer](https://semver.org/) and are computed from [Conventional Commits](https://www.conventionalcommits.org/) on `main` by [release-please](https://github.com/googleapis/release-please).

## How a release happens

1. Pull requests are squash-merged into `main`; the PR title (checked by CI) becomes the commit message.
2. On every push to `main`, the **Release** workflow opens or updates a release pull request titled `chore: release X.Y.Z`. It bumps the version in `pyproject.toml` and `uv.lock`, and updates `CHANGELOG.md`. It acts as the owner's release GitHub App (variable `RELEASE_APP_CLIENT_ID`, secret `RELEASE_APP_PRIVATE_KEY` in the `main` environment), so the release pull request's own events start the usual required checks. The App is required: without it the Release job fails with "release App not configured".
   With repository variable `RELEASE_AUTO_MERGE` set to `true`, the same run
   tries to arm squash auto-merge on the release pull request at the head it
   just checked, so GitHub merges it once the required checks pass. A run
   never arms a release pull request it cannot validate, and a failed arming
   does not fail the run, so check the run summary and that auto-merge shows
   as enabled on the pull request. The repository setting *Allow auto-merge*
   must be on for arming to work. To hold a release, ideally before pushing
   anything to `main` while evidence is outstanding:
   1. Set `RELEASE_AUTO_MERGE` to `false`, so later runs do not arm the pull
      request.
   2. Disable auto-merge on the pull request at once; the variable does not
      disarm a pull request that is already armed.
   3. Cancel every unfinished **Release** run on `main` (queued, waiting,
      pending, or in progress), then wait until each shows as completed. A run
      read the variable when it started and can arm the pull request again
      before its cancellation takes effect.
   4. Check the pull request again: it must be open with auto-merge disabled;
      if it was armed again, repeat steps 2 and 3. If it merged, the merge
      started its own **Release** run, which tags and releases. Disable the
      **Release** workflow first, cancel every unfinished **Release** run on
      `main` and on tags and wait for them to complete, then check what
      escaped: the `vX.Y.Z` tag, the GitHub release, and the PyPI version.
      Until the tag exists, merge nothing that changes `.github/workflows/`
      (Dependabot Actions bumps included): Release Please tags the older
      release commit, and GitHub refuses a release whose workflow files differ
      from `main` without Workflows write, which the App does not have.
      Once the evidence is done, re-enable the workflow and resume: with no
      tag, rerun the cancelled `main` run if its commit is still the tip of
      `main`, otherwise merge another pull request (as a person or the App;
      a `GITHUB_TOKEN` merge starts no run). With the tag but no GitHub
      release, rerun that `main` run if its commit is still the tip (Release
      Please keeps the tag and creates the draft), then run
      `gh workflow run release.yml --ref vX.Y.Z`, since no new tag push
      follows. With the draft release but the tag run unfinished (files on
      PyPI or not), rerun its failed or cancelled jobs, or run
      `gh workflow run release.yml --ref vX.Y.Z`: identical files are
      skipped. Files on PyPI cannot change; a wrong one needs a follow-up
      release.
3. Merging the release pull request tags `vX.Y.Z` (as the App) and creates the
   GitHub release as a draft. The App's tag push starts the **Release** workflow on the
   tag, which:
   - checks that the tag is a SemVer tag on `main` with a GitHub release,
   - waits until the full CI suite has passed on exactly the tagged commit (the
     run that the merge to `main` started) and stops if it did not,
   - builds the sdist and wheel once from exactly the tagged commit and checks
     the version matches the tag,
   - creates build-provenance attestations,
   - publishes to PyPI with trusted publishing (no API tokens; PEP 740 attestations included),
   - checks that PyPI serves exactly these files, then attaches them to the
     GitHub release (a rerun skips identical files and stops on different ones),
   - publishes the draft release last, so a public release always has its files.

Running copies pick the release up from PyPI by themselves: VerdiClip checks a minute after it starts and every 6 hours, and installs a newer release when no image is open, whether it runs from `uv tool`, pip, uvx, or a checkout on `main` (UX-TRY-11, UX-TRY-12). A checkout pulls `main`, so it also gets anything merged after the release.

From 1.0.0 on, breaking changes bump the major version.

| Commit | Example | Next version from 1.4.2 |
| --- | --- | --- |
| `fix:` / `perf:` / `revert:` | `fix: keep crop inside the image` | 1.4.3 |
| `feat:` | `feat: add blur obfuscation` | 1.5.0 |
| `feat!:` / `BREAKING CHANGE:` | `feat!: new settings schema` | 2.0.0 |
| others | `docs:`, `ci:`, `chore:`, `test:` … | no release |

To force a specific version, add a commit with a `Release-As: 1.0.0` footer.

## One-time setup

These need an account owner; the workflows cannot do them.

1. **PyPI trusted publisher.** On [pypi.org](https://pypi.org/manage/account/publishing/), add a *pending publisher*: project `verdiclip`, owner `mikejhill`, repository `verdiclip`, workflow `release.yml`, environment `pypi`.
2. **TestPyPI (optional dry run).** Do the same on [test.pypi.org](https://test.pypi.org/manage/account/publishing/) with environment `testpypi`. Then run **Actions → Release → Run workflow → testpypi** to publish the current `main` there.
3. **Release App.** Install the owner's release App on the repository, then store its client ID as the repository variable `RELEASE_APP_CLIENT_ID` and its private key as the secret `RELEASE_APP_PRIVATE_KEY` in the `main` environment, whose deployment branches are limited to `main`.
4. **Protect `main`.** Require the **CI passed** check (it aggregates every CI job) and the **security / pass** check (dependency review and the workflow scan) and allow squash merging only, using the PR title as the commit message.
5. **`pypi` environment.** Its deployment policy allows tags `v*`; every PyPI
   publish runs from a tag. To rerun a release, dispatch on its tag:
   `gh workflow run release.yml --ref vX.Y.Z`. This works only for tags whose
   `release.yml` has the `tags: ['v*']` trigger; a dispatch on an older tag runs
   that tag's legacy workflow, so ship a new patch release instead. The
   `testpypi` environment still serves the dry run from `main`.
6. **Release tags.** Rulesets keep `v*` tags immutable, and only the release App
   may create them: a tag run loads `release.yml` from the tagged commit, so a
   tag anyone else pushed could skip every check.
7. **Optional:** add a required reviewer to the `pypi` environment so publishing
   waits for an approval.
8. **No actor policies.** Do not limit who may start `release.yml` with an
   Actions policy (*Settings → Actions → Policies*). In another of the owner's
   repositories such a policy listed the release App and still refused every
   App-started Release run at startup ("Actor is not allowed to trigger Actions
   workflows"), so releases stalled. The tag rulesets and environment policies
   above already limit releases; remove any such policy once they are in place.

Before setting `RELEASE_AUTO_MERGE` to `true`, add a **Release branch writer**
ruleset that lets only the release App create and update
`release-please--branches--*`. Auto-merge checks the release pull request's head
only when it is armed; without the ruleset, a later push by any writer can
merge.

## Before merging a release pull request

With auto-merge on, the release pull request merges as soon as its required
checks pass, without waiting for the steps below. Green checks can include a
skipped capture test, so whenever review or capture evidence that
[CONTRIBUTING.md](../CONTRIBUTING.md) requires is still outstanding, hold the
release as described above before working through the steps.

Automated repository checks are the normal release gate. Physical-machine smoke
checks are ad hoc, required only for critical behavior that the relevant automated
evidence cannot reliably verify. A release does not routinely require a person's
laptop or completion of every item in the physical checklist.

1. Require the final release head's CI and security checks to pass. Inspect all PR
   review threads and code-scanning findings as described in
   [CONTRIBUTING.md](../CONTRIBUTING.md); do not weaken coverage, latency or
   security requirements. The tag run builds only after `main`'s full CI run
   on exactly the tagged commit has passed, and publishes nothing otherwise. If
   that run failed for a flaky reason, rerun its failed jobs, then the Release
   run's failed jobs. If the commit has no run, start one with
   `gh workflow run ci.yml --ref vX.Y.Z` first. Hosted CI
   runs Qt offscreen, so the native checks in steps 3 and 4 are not part of it.
2. Review the changed UX contracts and their automated evidence, including
   interrupted/repeated flows, focused editors and the applicable Qt profiles.
   Review light/dark snapshots for visible changes. Record the final commit, run
   links, relevant results and any verification limits in the release PR.
3. Retain the real desktop capture smoke required by CONTRIBUTING. A passing
   `TestMssScreenSource::test_freeze` result from the exact candidate's hosted
   Windows CI is valid evidence: this test captures the actual runner desktop.
   Check the test result itself, not just the aggregate check. A locked-desktop
   skip is not a pass; if needed, run the documented
   `--require-interactive-capture` command on an available Windows desktop.
   This automated native check does not require a physical-machine test by the
   user, and does not prove physical key delivery or mixed-monitor behavior.
4. For capture lifecycle changes, also retain the native popup/modal matrix and
   any change-specific native/baseline qualification required by
   [capture input ownership](design/capture-input.md). Simulated tab/hotkey tests
   do not replace these native contracts.
5. Assess whether a critical gap requires a physical smoke check using the
   [checklist](design/ux-contract.md#manual-checklist). Examples include changed
   physical hotkey registration, DPI/monitor integration not represented by the
   automated matrix, an unresolved real-device regression, or a specifically
   requested user acceptance check. Run the relevant cases, not the entire list
   by default; state the risk and expected result before requesting a session.
   Existing explicit user acceptance requirements and release holds still apply.

When the affected behavior is covered reliably by CI and no critical physical
integration gap is identified, record that assessment and proceed without a
manual session. Never label simulated evidence as physical/native validation or
claim an unperformed check passed. Expand reproducible automated coverage when
practical; keep remaining limits explicit.
