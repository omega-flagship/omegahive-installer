# omegahive-installer

This repository builds the three standalone installers: the Mac zip, the Windows zip, and `omegahive-linux.sh`. One run takes one [`omegahive-deploy`](https://github.com/omega-flagship/omegahive-deploy) tag `pr-<n>` whose commit is on that repository's `main`, and publishes the three files together. There is no `latest`, no `previous`, and no rollback. Nothing here is a live installer to return to.

Staging is not cut from here. A `pr-<n>` tag is minted by `omegahive-deploy`. How that tag is built is [that repository's README, section 2](https://github.com/omega-flagship/omegahive-deploy/blob/main/README.md#2-how-a-release-is-built). The staging press runs from `omega-flagship/.github-private`.

## 1. What a release is

The Actions button is **Create the omega hive installers** (`.github/workflows/desktop-release.yml`). The dialog asks for one tag. The UI in all three files is `/app/dist` copied from the image in that tag's `pins.json` `ui.image`. It is not a rebuild of `hive/ui`.

The run publishes one prerelease of this repository, tagged `desktop-pr-<n>`, titled `Omega Hive pr-<n>`, with these files:

- `mac-hive.zip`
- `win-hive.zip`
- `omegahive-linux.sh`
- `omegahive-linux.sh.sha256`

One run at a time (`desktop-release`). A running build is not cancelled.

Before any release exists, two installs must pass. If either fails, the workflow stops and publishes nothing.

1. Linux: `omegahive-linux.sh` installs on Ubuntu 22.04 as a new user, signs in once, and creates one mind.
2. Mac: the zip installs on macOS 15 and signs in once.

No hosted runner runs WSL2, so the Windows zip is not installed here. Its payload is the Linux x86_64 one.

The Mac and Windows zips also carry what the pinned hive's installer reads beside itself: the Omega core bundle, the prebuilt SWI-Prolog and janus from the runtime release in section 3, and Code and Tools. A missing file or a wrong sha256 stops the run before any zip is packed.

The release notes record that these builds do not receive a signed update. The update key is the desktop-build test stamp. Choosing a key someone signs with is an owner decision on [#27](https://github.com/omega-flagship/omegahive-installer/issues/27), not a step of this cut.

## 2. Before the first release

Two things apply only until the first `desktop-pr-<n>` exists. Later releases skip this section.

1. **Replace the scrub sentinel.** `release/deploy/linux/kit-inputs.json` still lists `forbidden_public_terms` as `xqv-not-in-tree-9f3a`. The first step of the build exits with `the scrub list is still the sentinel`, before any checkout or build, and the publish job checks again. No release is created. An owner replaces that list. The other boxes on [#27](https://github.com/omega-flagship/omegahive-installer/issues/27) (old branches, old test releases, a history rewrite, the update key) are not part of cutting the installers.
2. **Publish the runtime once for this pin.** The desktop run reads a release of this repository named `runtime-swipl-<version>-<key>`. None exists until someone runs **Build the prebuilt SWI-Prolog and janus** for the same `pr-<n>` (section 3, step 2).

The two Actions secrets in section 5 are already set.

After the first release is published, replace this section with one line that says both steps are done, and leave the pointer to #27.

## 3. Every release

Including the first, after section 2. Anyone who can run Actions on this repository can dispatch these workflows. There is no deployer list.

1. Confirm the `omegahive-deploy` tag `pr-<n>` exists and its commit is on that repository's `main`.
2. If this repository has no release `runtime-swipl-<version>-<key>` for that hive's SWI-Prolog pins, run **Build the prebuilt SWI-Prolog and janus** (`.github/workflows/runtime-artifacts.yml`) and pass the same tag. The key is a hash of the hive's bundle build inputs (`release/deploy/linux/desktop_inputs.py`). A release that already exists is not rebuilt. Only a dispatch publishes. A pull request builds the files and uploads them as an artifact.
3. Run **Create the omega hive installers** and pass that same tag. Wait for this run to finish before starting another.
4. The Linux install and the Mac install run before the publish job. Either failure publishes nothing. While the sentinel in section 2 is still in place, the first step of the build exits before those installs, and the publish job checks again.
5. Done when this repository has a prerelease `desktop-pr-<n>` with the three installer files and the Linux script's `.sha256`.

## 4. What is not this release

- `.github/workflows/kit-archives.yml` packs and checks the kit archives on pull requests and on a manual run, and does not upload them: they hold private sources. It does not publish `desktop-pr-<n>`.
- [`KIT_BUILD_CONTRACT.md`](release/deploy/linux/KIT_BUILD_CONTRACT.md) and [`RUNTIME_CONTRACT.md`](release/deploy/linux/RUNTIME_CONTRACT.md) say what the pack refuses. They are not the steps above.
- The staging deploy, rollback, and host data are in the `omegahive-deploy` README and in `.github-private`.

## 5. Tokens

This repository does not create these. An org owner sets them. No app reads or sets secrets.

| Secret | Where | What it is for |
|---|---|---|
| `OMEGAHIVE_INSTALLER_READ_TOKEN` | Actions secret of this repository | Fine-grained, Contents read-only on `omegahive`, `omegahive-deploy`, `omegahive-ui`, and `omegadesign-app` (Create). The desktop and runtime workflows check the deploy tag out with it. |
| `OMEGAHIVE_PACKAGES_TOKEN` | Actions secret of this repository | Classic token, `read:packages` only. The only credential sent to ghcr.io to pull `ghcr.io/omega-flagship/omegahive-ui`. ghcr.io takes no fine-grained token. |
| `OMEGAHIVE_READ_TOKEN` | org secret used by `omegahive-ui` | Not what these workflows read. |

---

*AI-assisted.*
