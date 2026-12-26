<img src="yt_downloader/assets/logo-256.png" alt="YouTube Downloader" width="88" height="88">

# YouTube Downloader

**1.5.12 · Windows x64** · Free and ad-free

Save YouTube videos, individual audio tracks and subtitles. Paste several links into the desktop app, run one command or connect a local AI assistant. Public downloads work without signing in. Only save media you own or have permission to download.

[Windows releases](https://github.com/Xefande/YoutubeDownloader/releases) · [What's new and SHA-256](CHANGELOG.md) · [Website](https://youtubedownloader.xefande.com/) · [Report an issue](https://github.com/Xefande/YoutubeDownloader/issues)

## Install or update

1. Open **Releases**. Under **Assets** for version 1.5.12, choose **YouTube-Downloader-Setup.exe**. GitHub's automatic source archives are for developers. If only source archives are listed, the installer has not been published yet.
2. Check the [SHA-256 digest](CHANGELOG.md) against `Get-FileHash .\YouTube-Downloader-Setup.exe -Algorithm SHA256` in PowerShell. The installer uses a self-signed Xefande certificate, so Windows may display a publisher warning. Only run a file you trust.
3. Finish active downloads and close the app. Choose **Install** or **Update**, then **Open app**. You can update in place. The installer includes Python, yt-dlp, Deno and FFmpeg.
4. **Paste links** takes one video per line. Use **Browse…** to pick a destination, **Check download** to see available quality and files, then **Download video**. **Open folder** takes you to the results.

![YouTube Downloader 1.5.2 showing a download in progress and live Activity](docs/ui/v1.5.2.png)

**Watch the download in real time.** The bar starts moving while the app checks the link. It shows bytes and a percentage when the size is known. **Activity** updates in place while the video and audio download, then shows when the app processes and saves the file.

## Choose what to save

- **Video + audio** starts at up to 4K with the default audio track, no bitrate limit and English subtitles on a fresh install. If 4K is unavailable, the automatic setting tries 1440p, 1080p, 720p, 480p and 360p when available. Updates keep saved choices.
- **Audio only** saves a soundtrack. For a particular track, paste a single link, choose **Scan tracks**, select a row and click **Use track**. Use **Multiple tracks** for several audio streams.
- **Video only** exports a silent video. **Subtitles** saves caption files separately. The available tracks and languages depend on the source.
- **Profile → + Add profile…** lets you save preferences under a name. Add extra languages in **Settings → Languages**. The `default` profile always runs without a linked account. You can link your own channel to a named profile for private uploads. Viewer sessions are a separate option.
- **Jobs & files** shows individual results. If a link or setting changes, run **Check download** again. Use **Update tools** to review tool updates after active jobs finish.

Open **Guides** or press **F1** for offline help. [English user guide](docs/USER_GUIDE.md) · [Magyar útmutató](docs/USER_GUIDE_HU.md) · [Magyar kiadási jegyzet](docs/releases/v1.5.12_HU.md)

## Save public videos and your own private uploads together

1. Choose a personal profile and open **Settings → YouTube → Continue with Google**. Select the channel that uploaded the private video. Skip this step if your channel is already linked.
2. Paste the links, one per line. Choose **Video + audio** or **Video only**, a maximum resolution and a destination. Select **Download video**.
3. If prompted, select **Allow export with Google** and approve the request for the same account. The list starts automatically. Leave **Private originals** on to reuse that permission.

Google may prepare an archive of all your private uploads on its servers. The app reads the archive index and saves only matching originals, up to your selected resolution. It stops a transfer if it cannot identify the original safely. A video from another channel may require separate viewer access. Channel verification and private export do not override YouTube age restrictions.

Check **Activity** for each item. A missing optional subtitle can leave a perfectly usable video on disk.

## Connect an assistant or another program

Choose either interface. Both use the installed `YTDownloader.exe`. Attaching instructions to a chat gives it no access to your computer by itself.

| Interface | Getting started |
| --- | --- |
| Local terminal or CLI | **Guides → AI command → Copy AI instructions**. Paste into an assistant that can run commands on this PC and add your task. **Show AI file** locates the portable [AI_COMMAND.md](docs/AI_COMMAND.md). |
| Local MCP client | **Guides → MCP config**. Select Codex, VS Code or JSON, then **Copy MCP config**. Merge the entry into your client's configuration, check the permitted output folder and restart the client. The basic stdio server offers five tools. |

To automate a mixed list, allow CLI or MCP for the profile in **Settings → YouTube**. Use repeated `--url` flags or send `urls` to `ytd_download_batch`. Use `--require-account` or `require_account: true` to require the approved profile.

Try asking your connected assistant to list the available tracks for a video before saving it. Do not send passwords, cookies or session files to an assistant.

For an offline check in PowerShell, use the installed program.

```powershell
$exe = Join-Path $env:LOCALAPPDATA 'YTDownloader\YTDownloader.exe'
& $exe --version --json
& $exe capabilities --json
```

[CLI and MCP reference](docs/AGENT_INTEGRATION.md) · [Magyar parancslista](docs/AGENT_INTEGRATION_HU.md) · [Technical guide](docs/TECHNICAL_GUIDE.md) · [Python MCP client](scripts/client_example.py) · [C# CLI client](scripts/ClientExample.cs) · [MCP template](examples/agent-stdio.json)

## Repair and removal

Run Setup again and select **Repair**. To remove the app, close it and choose **Settings → Apps → Installed apps → YouTube Downloader → Uninstall** in Windows. Updates and repairs keep your profiles. Uninstall removes local profiles, account connections and job history. Downloaded files are kept.

## For developers

Use Python 3.12 x64 on Windows. From the repository root in PowerShell, run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe vod_downloader.py --version --json
.\.venv\Scripts\python.exe vod_downloader.py
```

Run `.\Build.cmd` for an unsigned developer build. Keep `dist\YTDownloader.exe` together with its `docs` and `examples` folders. Third-party tool binaries are excluded from Git. Use **Update tools** for a source run or development build. The official Windows installer includes a Google Desktop OAuth client. Developer builds do not include the publisher's configuration. To make your own signed installer, supply your own Desktop client from outside the repository, verified vendor files, the previous release archive and your own signing certificate. See the [technical guide](docs/TECHNICAL_GUIDE.md). Never commit credentials or personal data.

Run the test suite with `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_tests.ps1 -PythonExecutable .\.venv\Scripts\python.exe`. For release tooling tests install `requirements-build.txt`. Media integration tests use locally supplied FFmpeg and FFprobe in `buildcore/app`. Some tests require the .NET SDK.

A live desktop test of the 1.5.12 source saved one private original and one public video with an already authorized profile. A second Windows user with a new Google account still needs independent verification. Keep private links and account data out of issue reports.

## Support and contact

If the app helps with your work, you can [support development on the website](https://youtubedownloader.xefande.com/#support).

Have an idea for a custom app, website, Discord bot or game? [Get in touch](mailto:software@xefande.com), or explore more free tools from [Xefande Software Development](https://software.xefande.com/).
