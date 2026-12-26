# Changelog

## YouTube Downloader 1.5.12 for Windows x64

### What’s new since 1.5.1

**Google sign-in is optional.** You can download public and unlisted videos without linking a Google or YouTube account whenever YouTube allows guest access. Linking your channel is useful when you want to download your own private videos without changing who can watch them.

### Two ways to download your own private videos

- **Without linking an account to the app.** In YouTube Studio, open **Content → Visibility**, change your video from **Private** to **Unlisted** and save. Paste its link into the Downloader using the **default** profile. [Anyone with the link can watch and reshare an unlisted video](https://support.google.com/youtube/answer/157177?hl=en). You can switch it back to **Private** after the download.
- **Keep the video private.** In a personal Downloader profile, choose **Settings → YouTube → Continue with Google**. In Chrome, sign in with the Google account that owns the uploading channel. Confirm the channel, paste the link and choose **Download video**. If Google asks for separate permission to export private originals, approve it to resume automatically. The app reuses that permission while it remains valid.

**Download in 4K.** Choose **2160p max (4K)** to save your private video in 4K when Google provides a compatible 4K original. **Check download** shows the original resolution when available. Choose MP4 or MKV, with the original audio or as video only. The app never upscales lower-resolution videos.

You can mix public links and your own private uploads in **one download list**. The app checks which videos belong to your channel and continues past inaccessible links.

### Where your data goes

The Downloader runs on your PC and communicates directly with Google and YouTube. **I don’t receive or store your Google sign-in details, video links, download history or videos on my servers.** The app saves profiles and job history locally. Windows protects saved account credentials for your Windows user account.

Google handles sign-in and may prepare an archive of all your private uploads on its servers. The app checks the video ID, channel and file size, then downloads only the requested originals it can identify and retrieve individually. If you connect a third-party AI assistant, its own privacy policy applies to information you share with it.

### Progress, quality and fixes

- The progress bar moves immediately. When the total size is known, it counts video and audio together. **Activity** shows the current item, stage, elapsed time and which files were saved.
- Automatic quality selection now reaches 360p. From 4K, it tries 2160p → 1440p → 1080p → 720p → 480p → 360p. Use `--fallback exact` in the CLI to require one resolution.
- The app can reuse matching audio from the selected video, avoiding a second full download. Automatic audio selection no longer prints internal track IDs.
- Missing optional subtitles are reported separately from a saved video. Private videos, age checks and unavailable formats have distinct messages.
- Approved download sessions can use compatible, unencrypted HLS tracks from completed videos when regular streams are unavailable.

### Profiles, browsers and automation

- **Watch on YouTube** can use the most recently active supported Chrome or Edge window, with the Windows default browser as a fallback.
- Windows 11 users can protect desktop profiles with **Windows Hello**. Deleting a profile now takes one confirmation.
- **CLI and MCP** support mixed lists. Allow each client separately in **Settings → YouTube**. Repeat `--url` with CLI `download` or pass `urls` to MCP `ytd_download_batch`. Each link gets its own result.

**Access limits.** Private export permission covers only your own uploads. Chrome sign-in alone does not grant download access to age-restricted videos or another channel’s private content.

### Install or update

Close the app and run **YouTube-Downloader-Setup.exe**. **Update** and **Repair** keep your profiles and connections. Uninstall removes local profiles, connections and job history while keeping downloaded media. The installer and English guide include the privacy policy and terms for offline reading.

Windows may show a publisher warning because the installer uses a self-signed Xefande certificate.

**Installer size** 191,130,720 bytes

**SHA-256** `b0ed2350d6ec0c5f7589e207ad2d9d5c1d4a4d9412f0e044ab1901d065fb2bd4`

[User guide](https://github.com/Xefande/YoutubeDownloader/blob/v1.5.12/docs/USER_GUIDE.md) · [AI, CLI and MCP](https://github.com/Xefande/YoutubeDownloader/blob/v1.5.12/docs/AI_COMMAND.md) · [Magyar útmutató](https://github.com/Xefande/YoutubeDownloader/blob/v1.5.12/docs/USER_GUIDE_HU.md)

## 1.5.2 - Windows x64

### Live download progress

- The progress bar starts moving as soon as you start a download. It stays active while the app checks links, processes files and verifies the result.
- When the size is known, the bar shows the percentage and bytes transferred for the current output. Video and audio count together, so starting the audio track no longer resets the percentage.
- **Activity** shows the current item, stage and elapsed time. It refreshes the active line in place and tells you when the file is saved.

### Install or update

Close the app and run **YouTube-Downloader-Setup.exe**. You can update directly from 1.5.1 and keep your profiles, settings and downloads. The installer uses a self-signed Xefande certificate. Windows may display a publisher warning.

**Windows x64** · 190,885,472 bytes

**Installer SHA-256** `486d8097457baa32e896b6eb06b7f2f315b0e80826bbea9b260d5012bff4baa1`

To verify the download, run `Get-FileHash .\YouTube-Downloader-Setup.exe -Algorithm SHA256` in PowerShell and compare the result with the digest above.

## 1.5.1 - Windows x64

This update combines the 1.5.0 download and tool management changes with the new 1.5.1 interface and automation features. It replaces the multi-file installation process with a single installer.

### Downloads, profiles and automation

- **Downloads without sign-in.** Paste one YouTube link per line. A new installation starts with video and audio, up to 4K, the default audio track, no bitrate limit and English subtitles. Updates keep your saved choices.
- **Check before saving.** Select **Check download** to see available quality, planned files and missing tracks. With 4K selected, the automatic fallback tries 1440p, then 1080p.
- **Pick the tracks you want.** Save video with sound, silent video, audio only or subtitles. For a specific language or mix, paste one link and choose **Audio only → Scan tracks → Use track**. You can also select multiple audio tracks.
- **Local profiles.** Use **Profile → + Add profile…** to save preferences and extra languages. You can optionally link a YouTube session to a named profile. The `default` profile always works without a linked account.
- **CLI and MCP.** Automate downloads, check jobs and manage tools from a local terminal or an MCP client. The CLI provides JSON results with file paths and actual resolution. The basic MCP configuration exposes five tools. Additional operations require the appropriate permissions.

### Fixes and bundled tools

- Changing subtitles keeps the selected audio track. Editing the link or options marks the previous download plan as outdated.
- The app verifies video dimensions and checks for incomplete downloads. Retrying a failed subtitle no longer creates a second copy of the finished video.
- Setup preserves unrelated files when names clash. Older tool updates no longer take precedence over newer bundled versions.
- Includes yt-dlp **2026.12.12**, EJS **0.9.0**, Deno **2.9.10** and FFmpeg **9.1**.

### Download verification

Installer **`YouTube-Downloader-Setup.exe`** (190,881,376 bytes). Check the SHA-256 digest before running it.

```text
d93c0b018cdcaea0809c7706e099d8e30fcc1f8155c95d7024f737db82e4950d
```

The installer uses a self-signed Xefande certificate. Windows may show a publisher warning. See the [installation guide](README.md) and [Hungarian release notes](docs/releases/v1.5.1_HU.md).

## 1.4.1b - 2026-10-22

- Add self-signed Authenticode signatures as **Xefande** to `YTDownloader.exe`, `install.ps1` and `shortcuts.ps1` in the official release ZIP.
- Include the public `publisher.cer` certificate and signature evidence in the package. No private key is distributed and no certificate is installed into Windows trust stores.
- A self-signed certificate does not establish automatic Windows trust or Microsoft certification; SmartScreen warnings can still appear.
- Keep the displayed version `1.4.1b` and numeric Windows file/product version `1.4.1.2` consistent. Support the revision letter in the public source build and set its company metadata to **Xefande**.
- Preserve the application behavior, artwork, settings and bundled tools from 1.4.1. Public source builds remain unsigned.

### Download verification

**Package:** `YouTube-Downloader-v1.4.1b-win64.zip`

**Size:** 183,777,271 bytes

**SHA256:**

```text
64836f17d313f18de692b88bf3e359d247bfc17347f40ec7b70656dc361cf668
```

The signed release passed 94 automated tests, package validation and cryptographic signature/content verification.

## 1.4.1

A refreshed Windows release with a clearer dark interface, updated download tools and improved installation and download feedback. This summary covers the changes since the previous public release, 1.1.0.

### Interface and usability

- Redesigned the dark interface with clearer sections, download controls, progress feedback and activity messages.
- Added the new turquoise logo throughout the application, executable and Windows shortcuts.
- Standardized the launcher, Desktop/Start Menu shortcuts and in-app heading as **YouTube Downloader**. The native window title is **Xefande's Vod Downloader**.
- Fixed checkbox and radio-button labels becoming unreadable on hover and other interaction states.
- Applied the dark Windows title bar before the window first appears.
- Fixed Windows icon handling with a dedicated shortcut icon and explicit window icons.
- Corrected the Czech subtitle checkbox and activity log to show **CZ**. The internal `cs` language code and saved settings remain compatible.

### Downloads and reliability

- Improved progress and result reporting, with separate completed, warning, partial-failure and cancelled outcomes.
- Improved cancellation handling and kept completed media and resumable partial files available.
- Preserved subtitle-language selections when subtitles are switched off and saved.
- Added clearer validation for download settings and safer configuration persistence.
- Improved tool-update recovery and reporting when only part of an update succeeds.
- Preserved existing video, audio, subtitle, batch-download and output-organization workflows.

### Installation and upgrades

- Preserved existing settings and downloads during upgrades.
- Added rollback for managed application files if replacement fails during installation.
- Preserved outdated or unrecognized local yt-dlp overrides in a backup so they do not hide the bundled version; known newer overrides remain active.
- Updated owned legacy shortcuts and refreshed their icons without changing unrelated shortcuts.
- Kept settings, downloaded media and updated Python tools when using the current uninstaller.

### Bundled components

The latest stable download tool versions were checked on **2026-10-22** and are included in the release ZIP. No first-use **Update tools** step is required.

| Component | Version |
| --- | --- |
| yt-dlp | 2026.10.21 |
| yt-dlp-ejs | 0.8.0 |
| Deno | 2.9.8 |
| FFmpeg, FFprobe and FFplay | 9.0.2 |
| Python runtime | 3.12.10 |

### Install or upgrade

1. Download and extract `YouTube-Downloader-v1.4.1-win64.zip`.
2. Close the running application and run the new `Install.cmd`.
3. Open **YouTube Downloader** from the Desktop or Start Menu.

No prior uninstall is required. Existing settings and downloads are preserved. For portable use, keep the extracted package together and run `app\YTDownloader.exe`.

### Download verification

**Package:** `YouTube-Downloader-v1.4.1-win64.zip`  
**Size:** 183,751,298 bytes

**SHA256:**

```text
fffefb58c9a27af54dbddd66201706da46ff5ce95b78078c98c46c601b5aff4f
```

### For developers

- Split the application into smaller components for interface, configuration, downloads, tool updates and platform integration.
- Added pinned runtime and build dependencies, executable version information, release metadata and SHA256 checksums.
- Added `Build.cmd` for Windows x64 source builds with Python 3.12. The output is `dist\YTDownloader.exe`.
- Included the installer source in `buildcore/`. Source builds produce a standalone EXE; the release ZIP includes the complete installer payload and external tools.
- Validated the release with 90 automated tests and an additional Czech-checkbox regression check using the UI code embedded in the built EXE.
