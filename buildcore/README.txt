YouTube Downloader 1.5.1 - Windows x64
=====================================
Window title: Xefande's Vod Downloader
Displayed version: 1.5.1. Numeric Windows file/product version: 1.5.1.0.

Install or upgrade
For normal installation, open YouTube-Downloader-Setup.exe and select Install
or Update. The user-facing Setup ZIP contains this single file.
If you are working with the full internal developer package instead:
1. Extract the entire ZIP into a folder.
2. Close any running YouTube Downloader / Xefandez VOD Downloader / YTDownloader instance.
3. Double-click Install.cmd, then use the Desktop or Start Menu shortcut.

The per-user installation lives in %LOCALAPPDATA%\YTDownloader.
An upgrade preserves existing settings and downloads. Older/equal/unrecognized
_pydeps Python tool overrides are moved intact into _pydeps.before-upgrade-<id>
so they cannot mask the refreshed bundled engine. A newer folder is preserved but inactive.
No prior uninstall is needed. Use the new YouTube Downloader shortcut. The
installer supplies a dedicated logo ICO, refreshes changed Shell items and
updates matching taskbar shortcuts without changing unrelated shortcuts.
For a portable launch, run app\YTDownloader.exe from the extracted package.
The release includes yt-dlp, Deno and FFmpeg, with verified version pins
recorded in provenance/. No initial Update tools step is required.

Use
Paste one YouTube URL per line, select an output folder and options, then start.
Only download content you own or have permission to download.
Use Update tools when site compatibility or missing formats require an update.
It verifies publisher checksums before replacing third-party components.
Finish active downloads before updating or uninstalling this installation.

Profiles and automation
See docs/AGENT_INTEGRATION.md or docs/AGENT_INTEGRATION_HU.md and the
examples/agent-stdio.json template beside the installed program.
Use Settings > Profiles to save media preferences and languages. The default
profile is always a guest. Add --guest to use a named profile without its link.
Profiles are stored in profiles.json beside the installed executable. The first
save migrates the former settings. Keep the original file as a backup.
For optional account access, confirm each request in the local YouTube panel.
Protect the original session file. Keep its name and contents out of chats
and command lines. Grant CLI and MCP access separately. Disconnect in the app.
A copied profile starts as a guest. Repair keeps the installation identity.
Reinstalling after uninstall requires new approval.

Open PowerShell in the executable directory for these offline commands:
  .\YTDownloader.exe --help
  .\YTDownloader.exe profiles list --json
  .\YTDownloader.exe capabilities --json
For MCP, use the installed executable with mcp --stdio --allow-output DIR.
Replace DIR with a local absolute directory. Start with the five basic tools.
See README.md and RELEASE_NOTES_HU.md for details and release evidence limits.

Uninstall
Close the app. In Windows Settings, select Apps > Installed apps >
YouTube Downloader > Uninstall. The developer package also has Uninstall.cmd.
Application binaries and shortcuts are
removed. Settings, downloads and updated Python tools are preserved. Delete the
remaining installation folder manually only if you no longer need its contents.

Package verification
release.json records the source commit, build dependencies, tool versions,
payload sizes and SHA256 hashes. SHA256SUMS.txt also covers release.json.
The adjacent .zip.sha256 file identifies the complete downloadable ZIP.
These checksums detect corruption; they are not a publisher signature.

Digital signatures
app\YTDownloader.exe, install.ps1 and shortcuts.ps1 are signed as Xefande with a
self-signed code-signing certificate. It identifies a locally asserted publisher and detects
changes to the signed content. No certificate authority or Microsoft has verified
this publisher identity. Windows does not automatically trust the certificate;
SmartScreen and other security warnings can still appear.
The installer does not add certificates to Windows trust stores.
publisher.cer contains the public certificate; no private key is included.
release.json records the signing identity and per-file signature evidence.
The third-party Deno and FFmpeg binaries retain their original bytes.
The ZIP and CMD launchers are covered by checksums, not Authenticode signatures.

Developer instructions: PROJECT_README.md
Changes: CHANGELOG.md
Hungarian release notes: RELEASE_NOTES_HU.md
Runtime origins, hashes and vendor notices: provenance/
