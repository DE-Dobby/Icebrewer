# Releasing Icebrewer

## One-time setup for DE-Dobby

1. Make `DE-Dobby/Icebrewer` public. In Settings → Advanced Security,
   [enable private vulnerability reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository).
   Before announcing the project, check that Security → Advisories shows
   **Report a vulnerability**. SECURITY.md, the code of conduct and the issue
   chooser send readers there.
2. Allow GitHub Actions and the pinned actions in `.github/workflows/release.yml`.
   Restrict creation, updates and deletion of `v*` tags to the release owner
   with a tag ruleset. Under Settings → Environments, [create an environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
   named `pypi`. Select deployment tags matching `v*` only. Add a required
   reviewer. For a solo release, select yourself and allow self-review.
3. [Register on PyPI](https://pypi.org/account/register/), verify your email,
   enable two-factor authentication and store recovery codes safely. Under
   [account publishing](https://pypi.org/manage/account/publishing/), add a
   [pending GitHub publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/). Enter these exact values.

   | Field | Value |
   | --- | --- |
   | PyPI project name | `icebrewer` |
   | Owner | `DE-Dobby` |
   | Repository name | `Icebrewer` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   A pending publisher does not reserve the name. Check availability before
   tagging. If you already own the project, add the publisher in its settings.
   The workflow uses OIDC. No PyPI API token is needed.
4. After the first image push, open your GitHub profile → Packages →
   icebrewer → Package settings. Check the repository link and Actions
   access. [Change package visibility](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility) to public once you have checked
   the contents. Public visibility is permanent. Verify anonymous pulls.

## First publication

The public repository starts with one new commit that holds the content of the
final build. Do not push the development history, its branches or its tags.
From a checkout of the final build, create that commit on a branch without a
parent, check that `git log` lists only it, and push it as `main`.

```sh
git switch --orphan public
git checkout FINAL_COMMIT -- .
git commit -m "Icebrewer 0.1.0"
git log --oneline
git diff FINAL_COMMIT public --stat
git push PUBLIC_REMOTE public:main
```

Replace `FINAL_COMMIT` and `PUBLIC_REMOTE`. The diff must print nothing. Tag
the new commit, never one from the development history.

## Each release

The release workflow reuses the Dockerfile's pinned Python base and runtime
stage, replacing the source build stage with the checked wheel in a temporary
context. Review the stage names, wheel mount and LICENSE copy when changing
that file.

1. Update `project.version` in `pyproject.toml`. Give the matching CHANGELOG
   section a heading like `## 0.5.0 (YYYY-MM-DD)` with the actual release
   date. Remove `(unreleased)` and review the text through the next level-two
   heading. This becomes the GitHub release description.
2. Merge to main and wait for CI on that commit, including Docker checks.
   Nothing on macOS runs by itself. Start the macOS workflow by hand on the
   commit to be released, with `gh workflow run macOS --ref <branch>` or
   Actions → macOS → Run workflow. All its jobs, two halves for each Python, must have passed before the
   tag. A job which was cancelled because no Mac was free has not passed: run
   it again.
   From a clean checkout of that commit, run the following with Python 3.11+
   and the new version. Inspect the extracted text and remove the generated
   notes before tagging.

   ```sh
   version=0.5.0
   GITHUB_REF_NAME="v$version" python .github/release.py
   cat notes.md
   rm notes.md
   git tag -a "v$version" -m "Icebrewer $version"
   git push origin "refs/tags/v$version"
   ```

3. Release one version at a time, in ascending order. Only new stable
   `vX.Y.Z` tags trigger publication. Prereleases never update `latest`.
   Open Actions → Release. Verify the tag, commit and workflow before
   approving the `pypi` deployment. Tests, distribution checks, a wheel smoke
   test and the Linux amd64 and arm64 image build must all pass first.
4. Check both files on PyPI, install `icebrewer==X.Y.Z` in a clean environment
   and run `icebrewer --version`. Inspect `ghcr.io/de-dobby/icebrewer:X.Y.Z`
   and `:latest` with `docker buildx imagetools inspect`. Confirm both tags
   have the same digest and platforms. Read the published GitHub notes.

## If publication stops

The registries cannot commit together. The workflow publishes to PyPI,
then GHCR, then GitHub Releases. Pause newer tags until recovery is complete.

- Before any publication, retry transient failures. For a code fix, use
  a new version and tag. Never move a published tag.
- If PyPI accepted one or both files, compare their SHA-256 hashes with the
  original checked artifact. Fix permissions or service problems and use
  **Re-run failed jobs** on that run. Keep the successful build jobs intact.
  Existing files are skipped and both hashes must match before GHCR runs.
- If GHCR failed after PyPI succeeded, retry failed jobs to copy the same
  archived image to both tags. If an image exists but PyPI is missing,
  check the tag and digest first. This order indicates a manual or earlier
  publication. Restore only matching files from the original run.
- If only GitHub Releases failed, check whether the release already exists.
  Correct its notes from the saved artifact if necessary. Otherwise retry
  the failed job.
- Stop on mismatched files, expired artifacts or a newer `latest`. Never
  rebuild under the same published version or roll back `latest` on a retry.
  Document the incomplete release, yank a broken PyPI version if necessary
  and release a new patch.
