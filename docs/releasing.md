# Releasing QDrainage

This document covers how to release a new version of QDrainage to GitHub and to the QGIS plugin repository.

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
