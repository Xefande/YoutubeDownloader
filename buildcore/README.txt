YouTube Downloader 1.5.12 - Windows x64
=====================================
Google Cloud controls sign-in eligibility. Testing requires an invitation.
Update in place to keep profiles. Uninstalling deletes them.
Window title: Xefande's Vod Downloader
Displayed version: 1.5.12. Numeric Windows file/product version: 1.5.12.0.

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

With 2160p automatic fallback the app tries 2160p, 1440p, 1080p, 720p and
480p in order. Video saved with a missing English subtitle notice means
the video is ready and the optional captions were unavailable.

Profiles and automation
See docs/AGENT_INTEGRATION.md or docs/AGENT_INTEGRATION_HU.md and the
examples/agent-stdio.json template beside the installed program.
Use Settings > Profiles to save media preferences and languages. The default
profile is always a guest. Add --guest to use a named profile without its link.
Profiles are stored in profiles.json beside the installed executable. The first
save migrates the former settings. Keep the original file as a backup.
Public videos work as a guest. To verify a channel, select a personal
profile, open Settings > YouTube and choose Continue with Google. Select
your account in Chrome. Testing requires an invited Google account.
Chrome returns to a temporary address on your PC (127.0.0.1).
Wait for Verified channel in Settings. No JSON or session file is required.
Windows protects the saved read-only grant. Check channel verifies it again.
Unlink channel removes this local grant. You stay signed in to Chrome.

Under Advanced, Open video links in controls Watch on YouTube. Use Save
choices or Save. Google sign-in always opens in Chrome. Automatic selects
a recently active supported Chrome or Edge window when possible, then
falls back to your Windows default browser.

Channel verification does not grant download access. Advanced offers a
separate optional import for users who already have an authorized local
YouTube-only Netscape session file. Choose Set up download access, then
Choose session file (.txt). Review the requested access before approval.

Watch on YouTube appears in the main window for one valid supported YouTube
video. It follows the saved browser choice, initially Automatic. Opening a page
grants no download access.

Review access. Check the profile, request source and ID before approval.
Review CLI, MCP and disconnect permissions separately. Pending choices expire
ten minutes after request creation.
Use Test connection to check the saved session.
Cancel, X or Esc returns immediately and prevents a background grant.
Windows Hello optionally protects desktop profile entry on Windows 11 build
22000 or newer. CLI and MCP grants remain independent. Only adults with age
verified by YouTube and permission to save the video may use restricted media.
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
Removal deletes the app, shortcuts, local profiles, account connections and job
history. Your downloads, legacy global settings and updated tools are kept.
To keep profiles, update or repair in place without uninstalling first.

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
