# Releasing QDrainage

This document covers how to release a new version of QDrainage to GitHub and to the QGIS plugin repository.

## Pre-release gate — read this before tagging

The mechanics below will happily build and publish a ZIP whether or not the
plugin is fit to publish. These are the checks that decide whether it is.
They are tracked in full, with file references, in
[`docs/pre-release-review.md`](pre-release-review.md).

**Blockers — do not publish a non-experimental release until each is cleared:**

1. **SCS 24-hour distribution ordinates are an unverified reconstruction.**
   `qdrainage/resources/scs_24hr_distributions.csv` holds a reconstruction of
   the Type I/IA/II/III mass curves, not a transcription of TR-55 Appendix B /
   NEH-630 Chapter 4 — every NRCS host was unreachable from the build
   environment. The file's own header and `docs/validation.md` say so. Clear
   it by transcribing the ordinates from the primary publication (a
   public-domain US-government data product) in an environment with network
   access, or from a print copy, and then re-running the storm-profile tests.
2. **Every unchecked item in
   [`docs/manual-verification.md`](manual-verification.md).** Currently that
   means flow-arrow marker orientation: the shipped style assumes QGIS's
   built-in arrow marker points north at `angle = 0`, and nobody has looked at
   a rendered map to confirm it. A wrong assumption there rotates every arrow
   in every project by a fixed offset and still looks plausible.
3. **The `integration` CI job must have passed at least once.** It runs
   `tests/integration/` inside `qgis/qgis:release-3_40` and is the only place
   any QGIS-facing code in this plugin is executed. Check the Actions tab for
   a green `integration` run on the commit being tagged — a skipped or
   never-run job is not a pass.

**Also confirm:**

- `qdrainage/metadata.txt` declares `icon=resources/icons/qdrainage.png`, but
  `qdrainage/resources/icons/` currently ships no such file. The plugin code
  falls back to a default icon, so this is cosmetic, but the plugin-manager
  listing will show a blank icon until the file is added.
- `experimental=True` in `qdrainage/metadata.txt`. Leave it set until
  blockers 1–3 are cleared; clearing it is the act of saying the numbers may
  be relied on.
- `python3 scripts/build_validation_doc.py` and
  `python3 scripts/build_example_dataset.py` both leave the tree clean (the
  `test` CI job enforces this).

## Automated GitHub Release

The `.github/workflows/release.yml` workflow automatically builds and publishes releases to GitHub when you push a version tag.

### Release workflow steps

1. **Update `metadata.txt` version**

   Edit `qdrainage/metadata.txt` and update the `version` field:

   ```ini
   [general]
   version=0.2.0
   ...
   ```

2. **Commit and create a tag**

   ```bash
   git add qdrainage/metadata.txt
   git commit -m "Release 0.2.0"
   git tag v0.2.0
   ```

   The tag **must** start with `v` followed by the version number (e.g., `v0.2.0`). The version in the tag must exactly match the `version` field in `metadata.txt` (without the `v` prefix).

3. **Push the tag to GitHub**

   ```bash
   git push origin main
   git push origin v0.2.0
   ```

4. **Automatic workflow execution**

   The release workflow will:
   - Verify that the tag version matches `metadata.txt`
   - Build a plugin ZIP with the single top-level directory `qdrainage/`
   - Exclude test directories, CI files, documentation, and Python cache
   - Attach the ZIP to a GitHub Release

   The ZIP will be named `qdrainage-0.2.0.zip` and published under GitHub Releases for the repository.

## Manual: First-time upload to plugins.qgis.org

The `.github/workflows/release.yml` workflow builds and publishes to **GitHub Releases only**. To make your plugin available in QGIS, you must manually upload the ZIP to the official QGIS plugin repository the first time.

### Steps

1. **Create an account on plugins.qgis.org**

   Visit https://plugins.qgis.org/ and create a free account if you do not already have one.

2. **Download the plugin ZIP**

   Download the `qdrainage-X.Y.Z.zip` file from the GitHub Release:
   - Visit https://github.com/7pka111223-jpg/Inflow.ai/releases
   - Find the release matching your version
   - Download the `qdrainage-X.Y.Z.zip` file

3. **Upload to plugins.qgis.org**

   - Log in to https://plugins.qgis.org/
   - Navigate to "My plugins" or the upload section
   - Upload the ZIP file
   - Fill in any required metadata (description, icon, tags, etc.)

4. **First upload requires moderator approval**

   The first time you upload a plugin, a moderator will review it before it appears in the plugin repository. This typically takes 1-3 days.

   - During review, the moderator may contact you with questions or feedback
   - Once approved, the plugin becomes available to download in QGIS under "Manage and Install Plugins"

5. **Plugin name must be unique**

   Your plugin name (in `metadata.txt` under `[general]` section) must be unique across all QGIS plugins. If the name is already taken, you will be asked to choose a different name before upload is approved.

### Subsequent releases

For future versions:

1. Update `metadata.txt` version and commit with a version tag
2. Push the tag to GitHub
3. The workflow automatically builds and publishes the ZIP to GitHub Releases
4. Download the new ZIP from GitHub Releases
5. Upload to plugins.qgis.org (no moderator approval needed for updates from approved publishers)

## Troubleshooting

**Version mismatch error**: If you see `ERROR: Version mismatch! Tag v0.2.0 does not match metadata.txt version 0.1.0`, make sure:
- The tag starts with `v` (e.g., `v0.2.0`)
- The version in `qdrainage/metadata.txt` matches the tag (without the `v` prefix)
- Example: tag `v0.2.0` ↔ metadata version `0.2.0`

**ZIP not uploaded to release**: Check that the workflow completed successfully by visiting the Actions tab in your repository.

**Plugin not appearing in QGIS after upload**: 
- Confirm it was approved by the moderator
- Wait 24 hours for the repository to sync
- Clear the QGIS plugin cache and restart QGIS
- In QGIS, go to Plugins → Manage and Install Plugins, then search for "QDrainage"
