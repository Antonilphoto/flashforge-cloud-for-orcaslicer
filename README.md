# Flashforge Cloud for OrcaSlicer

Cloud printing and monitoring for Flashforge Creator 5 Pro in OrcaSlicer on Apple Silicon.

[Русский](docs/README.ru.md) · [Integration requests](docs/UPSTREAM.md) · [Build](docs/BUILD.md)

## Compatibility

- OrcaSlicer 2.5.3 with the experimental printer-agent API.
- Apple Silicon. The packaged libraries target macOS 26.0 or later.
- User-confirmed connections on M4 Pro and M1 Pro. The M1 Pro test used macOS 26.6.2.
- Creator 5 Pro firmware reported as 2.0.0-1.3.1.
- Flashforge cloud account with one bound printer. Multiple bound printers require a device selector.

Version 0.5.19 is the last user-confirmed working baseline. Version 0.5.20 adds an English language selector and release documentation. Its language changes require user verification.

## Install and update

1. Install OrcaSlicer 2.5.3 in Applications.
2. Quit OrcaSlicer with Command-Q on the Mac being updated.
3. Extract the installer ZIP and open the installer application.
4. Choose Install, then Open OrcaSlicer.
5. On first installation, open C5 Pro, select the settings gear and sign in to Flashforge.

First installation installs native libraries, creates the Cloud printer profile, selects it and enables developer mode and printer agents.

Updates replace the plugin and bundled native libraries. Existing machine presets, process and material presets, flow adjustments and Orca preferences are preserved. Files being replaced are backed up in ~/Library/Application Support/OrcaSlicer/FlashforgeCloud Backups.

The installer has an ad-hoc signature. It has no Developer ID signature or Apple notarization. macOS may require explicit user approval to open it.

## Features

- Cloud submission of sliced 3MF and its PNG preview.
- MQTT telemetry with HTTPS fallback, four toolheads, bed/chamber temperatures and print progress.
- Camera and light controls, material synchronization and print controls.
- Flashforge file and timelapse lists in C5 Pro.
- Local submission history and diagnostic ZIP export in Diagnostics.
- Five-second telemetry records without increasing printer polling.
- Three connection attempts for timeout 3002, with two- and five-second waits.
- Optional Remember sign-in on this Mac using local macOS Keychain.
- Russian and English UI selection in C5 Pro settings.

The installed plugin retains legacy DirectCloud v0.53 and FlashNetwork v0.25 interface labels. The installer release version identifies the complete package.

## Sign-in and two Macs

The cloud session is stored in Keychain. Remember sign-in additionally saves the account identifier and password in a separate local Keychain item after a successful login. No credentials are included in the installer.

A rejected session (2001) can trigger one saved-credential sign-in per worker session. Network timeouts reconnect with the saved session. They do not trigger credential sign-in.

The Keychain item is local to each Mac and does not request iCloud synchronization. Forget saved sign-in removes saved credentials. Sign out removes both the session and remembered credentials.

The user observed monitoring of an active print on the second Mac. Simultaneous sessions and account eviction behaviour have not been comprehensively tested.

## Limitations

The C5 Pro page is the plugin dashboard. Stock Status, Storage, Update and HMS panels remain Orca panels. The stock Storage warning about firmware support does not establish that the Flashforge firmware lacks cloud file access.

The localhost address is a logical compatibility bridge. It is not the printer's serial number. Some stock panels still display that address as device identity or show AMS graphics.

Separate firmware-upgrade commands and hardware calibration actions are not implemented. Print-dialog flags are forwarded where supported, but every firmware option needs physical verification. UI controls being present does not establish that all have been physically tested.

English localization translates interface text and common messages. Raw diagnostic records retain their original wording. Some less common native errors may remain untranslated.

## Diagnostics

Open C5 Pro → Diagnostics. Export journal ZIP or open submission history there. A timeout alone does not establish that the account session has expired.

Before reporting an issue, describe the operation, macOS version, Orca version and plugin version. Review diagnostic archives before publishing because they may contain filenames and print settings. Credentials and signed URLs are filtered from diagnostic messages.

## Uninstall

Quit OrcaSlicer. Remove ~/Library/Application Support/OrcaSlicer/orca_plugins/FlashforgeCloud.py. That directory also contains this Mac's local history, so copy it first if needed.

Use Sign out before uninstalling to remove Keychain entries. Presets and backups are left in place for recovery and can be removed separately through Orca or Finder. A graphical uninstaller is not included yet.

## Project status

Independent integration by Belarus_YTV. No affiliation or endorsement by Flashforge or OrcaSlicer is claimed.

The repository includes source code, a Swift installer, dependency notices and requests for upstream integration. A source patch for Orca's stock Status panel is experimental and has not been built or shipped.
