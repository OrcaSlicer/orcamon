# Getting a build to test

For telling a reporter how to try a build, in steps that fit their system and how they installed OrcaSlicer.
Give only the ones they need. Don't install these builds yourself: a run has its own nightly.

**The nightly** is at https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/nightly-builds, under Assets. Say which
file to take:

| They have | File | Then |
|---|---|---|
| Linux, Flatpak (Flathub, or an app store such as Bazaar, Discover or GNOME Software) | `OrcaSlicer-Linux-flatpak_nightly_x86_64.flatpak` (`aarch64` for ARM) | In a terminal, in the download folder: `flatpak install --user ./OrcaSlicer-Linux-flatpak_nightly_x86_64.flatpak`, then `flatpak run --branch=master com.orcaslicer.OrcaSlicer` |
| Linux, AppImage | `OrcaSlicer_Linux_AppImage_Ubuntu2404_nightly.AppImage` (`_aarch64_` for ARM) | Make it executable (`chmod +x <file>`), then double-click it |
| Windows | `OrcaSlicer_Windows_Installer_x64_nightly.exe`, or `OrcaSlicer_Windows_x64_nightly_portable.zip` to try it without installing (`arm64` for ARM) | Run the installer; or unzip and start OrcaSlicer from the folder |
| macOS | `OrcaSlicer_Mac_universal_nightly.dmg` | Open it and drag OrcaSlicer to Applications; this replaces the version there |

- **Flathub has only releases.** The nightly's Flatpak is a file to download, and app stores don't offer it. It
  installs next to the Flathub version and doesn't replace it. To remove it afterwards:
  `flatpak uninstall --user com.orcaslicer.OrcaSlicer//master`.
- **A pull request's test build** is under Artifacts on its Actions run. Downloading takes a GitHub login, it comes
  as a zip, and it expires. It seldom has a Flatpak: look at the run's artifacts, and give a Flatpak user the
  AppImage's steps when there is none. macOS blocks one the first time: System Settings > Privacy & Security >
  Open Anyway.
- **Settings are shared** with the version they have installed. Suggest a copy first: Help > Show Configuration
  Folder.
- **A fix that isn't merged isn't in the nightly.** Check that before you send someone there
  (`gh pr view <n> -R OrcaSlicer/OrcaSlicer --json state,mergedAt`).
