# YouTube Downloader user guide

[Magyar útmutató](USER_GUIDE_HU.md) · [AI, CLI and MCP reference](AGENT_INTEGRATION.md)

## Save your first video

1. Copy a link to a video you own or have permission to save. Click **Paste links**. Put one address on each line. Public videos usually work without signing in.
2. The first launch selects **Video + audio**, **2160p max (4K)**, **No limit**, the default audio track and English subtitles. Upgrades keep saved preferences. Choose the destination with **Browse…**.
3. Click **Check download** to see the available resolution, file types and any missing tracks. No media is saved. If you change the links or settings, **Previous download plan** marks the earlier result. Click **Check download** again to refresh it. Hover over a control for help.
4. Click **Download video** to save the video in the selected folder.

### Save a private original from your channel

The Windows app works on its own. You can use it without Codex, an AI assistant or an AI subscription.

1. Select the personal profile linked to the uploading channel. Paste one link to your own private video. **Check download** uses the linked channel to check the original resolution when available. It starts no export and needs only the channel permission.
2. Choose **Video + audio** or **Video only**, MP4 or MKV, a resolution limit and the destination. Click **Download video**. If the app asks you to **Enable private originals**, approve the separate Google Data Portability request in Chrome with the same account as the channel. The download resumes automatically after approval.
3. You can also enable this permission in **Settings → YouTube**. Check the duration Google offers before approving. Renew expired access there when needed. If Google limits sign-in to invited accounts, use an invited account. Allow CLI and MCP individually in Settings before using them.

**Mixed lists.** With a linked channel, paste public links and your own private links together. Before starting a list, the app checks which private videos belong to that channel. If needed, approve private originals once and the submitted list starts automatically. While approval is valid, single links and mixed lists use matching originals when Google supplies them without another sign-in. A private video from another channel can fail independently. Private originals permission gives no viewer access to age-restricted public videos.

With the relevant permissions approved, repeat `--url` for CLI `download` or send `urls` to MCP `ytd_download_batch`.

Google may take time to prepare a server-side archive containing **all your private uploads**. The app reads the archive index and transfers only the video matching your link. If it cannot identify that file unambiguously or retrieve it separately, the transfer stops. Check the job status before assuming it finished.

The app keeps the highest available resolution within your maximum. It scales down only above that limit and never upscales. An exact request above the source resolution fails. **Video + audio** keeps the original audio when present. A verified silent original stays silent with a warning. A required missing audio track stops the download. Missing optional subtitles can leave a playable file with a partial result. Check the actual resolution and warnings.

A linked channel hides **Download my upload**. That manual Studio button remains available on personal Windows profiles without a linked channel.

## Save your own upload on Windows

Sign in to the uploading channel in Chrome. Select a personal profile without a linked channel in the app, paste one video link, choose a folder and click **Download my upload**.  **Download video** never starts a Studio transfer automatically.

Keep the Studio tab active until the transfer starts. Chrome must save into the Windows Downloads folder or the folder you selected. Keep the filename Chrome suggests and avoid concurrent downloads. The app verifies the new MP4 and copies it into the selected folder if needed. The Chrome copy stays in place. Studio sets the quality and included audio. Format, subtitle and quality preferences for normal downloads do not apply. Check-only mode tests the control without requesting a file. See [YouTube's download limits](https://support.google.com/youtube/answer/56100?hl=en).

**YouTube offline** can appear after an age-check error for one link on Windows. It requests YouTube's own offline option in Chrome, where available. The feature requires an eligible account and video. YouTube handles age checks. Confirm any quality choice in Chrome. Offline videos stay inside YouTube and have no MP4 path. The app does not buy a subscription or confirm your age.

**Download access.** Linking a channel lets you see which channel you selected. Account downloads through the regular media engine require a separate approved session. Under **Advanced**, choose **Set up download access → Choose session file (.txt)**. Select your own existing, authorized local YouTube-only session file in Netscape format. Protect the original file. The session can belong to a different account from the displayed channel. Review permissions before approving. Use **Disconnect** to revoke the saved session and its permissions.

**Watch on YouTube** appears in the main window for one valid supported YouTube video. Under **Advanced → Open video links in**, choose **Automatic**, **Default browser** (Windows), **Chrome** or **Edge**. The initial **Automatic** setting uses the most recently active supported Chrome or Edge window when available, then falls back to the Windows default. With several Chrome profiles, Automatic targets a regular profile only when Windows identifies it reliably. Check the account on YouTube. This preference affects Watch links. Google sign-in always uses Chrome.

**Age-restricted video from another channel.** Choose a personal profile with approved download access and turn on **Use YouTube account**. Select **Download video**. When YouTube provides the requested tracks, the app continues without another age prompt. If the age check fails for every link in a guest download, **Use account & retry** uses the profile’s saved download session when available. **Download access** opens the settings. Playing the video in Chrome or verifying your channel with Google does not grant download access. Only save videos you have permission to download.

**Review access.** Check the profile, request source and ID before approval. Review CLI, MCP and disconnect permissions separately. Pending choices expire ten minutes after request creation. **Test connection** checks the saved session. Use **Reject** to decline a pending session request. Keep passwords, codes, session data and paths out of chat, commands and logs.

The `default` profile always uses guest access. On Windows 11 build 22000 or newer, **Settings → Profiles → Enable Windows Hello** optionally protects opening a personal profile on the desktop. CLI and MCP grants remain independent.

If YouTube asks you to verify your age, select **Verify age on Google**. Complete the check on [Google’s verification page](https://myaccount.google.com/age-verification) with the account you use for downloads. Google handles your age information. Opening the page grants no download permissions.

On Windows, if every link on a personal profile failed the age check as a guest, choose **Use account & retry** when a saved download session is available. If you have just approved access, **Retry with account** checks the profile again. It stops before sending another guest request if access is missing. For a mixed batch, submit just the failed links. YouTube decides whether to provide the requested tracks.

CLI and MCP report the verification link in `error.action` for an age-related `AUTH_REQUIRED`. After the user completes verification, retry with `--require-account` or `"require_account": true` to prevent a guest request.

Turn on **Use YouTube account** for linked downloads. To require a linked account, use `--profile editor --require-account` in the CLI or `{"profile":"editor","require_account":true}` in MCP.

## Get help or connect an assistant

Open **Guides** or press **F1**. Choose **Command list** for all 30 operations. **AI & commands** covers the CLI and MCP setup. **Examples** shows the sample files.

- Choose **AI command → Show AI file** to attach `AI_COMMAND.md` to a chat or choose **Copy AI file** to paste its contents. An assistant needs access to a local terminal or MCP client to run commands. **Technical guide** explains how the application works.
- Use **Copy AI instructions** for a local assistant. Paste the machine-specific instructions into its chat. Try asking it to list available operations before starting a download.
- **MCP config**. Select Codex, VS Code or JSON, then **Copy MCP config**. Merge the entry into your local client settings. Check the permitted output folder before connecting.
- **Open guides folder**. Find the guide files to share. **Open app folder** opens the folder containing the installed program.

## Privacy policy and terms of use

### YouTube Downloader privacy policy

YouTube Downloader runs on your Windows computer. Contact Xefande at software@xefande.com about privacy or deletion. The desktop interface works independently of any AI service.

### Google and YouTube access

This application uses YouTube API Services. See the Google Privacy Policy (https://policies.google.com/privacy) and YouTube Terms of Service (https://www.youtube.com/t/terms). By using the application's YouTube features you agree to be bound by the YouTube Terms of Service.

When you choose Continue with Google, Chrome opens Google's sign-in page. Google returns an authorization response to a temporary address on your computer. The app uses read-only YouTube access to identify and recheck your channel by ID and title. When you check a link, Google receives the video ID. The app checks visibility and ownership and can read the title, publication date, original filename, size, duration, dimensions and stream details of your own private upload. This helps display the resolution and match the file.

Saving a private original requires separate Google Data Portability permission. Review the access duration on Google's consent screen. Google may prepare an archive of all your private uploads on its servers. The app requests the archive status, reads the index and retrieves the selected video's media only if it can identify and retrieve the file separately. Archive preparation can continue at Google after you stop a local job. The app uses temporary local files for verification and conversion and saves the result in your selected folder. It attempts to remove the temporary files when processing ends.

### How Google data is used

The Windows application sends Google authorization requests directly to Google. The local callback is handled on your PC. The publisher's website does not handle the callback or receive your Google tokens, archive links or private videos. The app uses the information to provide the local features you select. It does not sell Google user data, use it for advertising or train AI models on it.

Use and transfer of information received from Google APIs are subject to the Google API Services User Data Policy (https://developers.google.com/terms/api-services-user-data-policy), including its Limited Use requirements.

### Other services and programs

Ordinary downloads and checks contact the media provider and its delivery services. These services can receive the requested link, network address, request headers and any applicable session information. If you supply a separate YouTube session file, the app uses the approved session for account downloads. The original file remains wherever you put it. Browser actions use the account active in your browser. Chrome may retain history, downloads and separate copies. Tool updates contact the relevant software publishers.

You decide whether to allow command-line or MCP clients to use a profile. An authorized client may submit links and receive results such as profile information, video IDs, resolution, track details, job status and local output paths. A client with file access may also read saved files. An assistant or host you select may transmit information to its own provider under its own policies. Review its settings before sharing private links, files or results. Keep credentials and session files out of prompts and logs.

### Local storage and retention

The app stores profile settings and installation information locally. It protects account records with Windows Data Protection API for your Windows account. Saved records may include channel details, Google tokens, authorization expiry information, an archive job identifier and client permissions. The app can refresh permitted access until it expires or is revoked. Local records can remain after permission expires. An update or repair keeps these records.

Local job history can include links, video identifiers, names, selected formats and saved paths. During job store initialization, the app removes expired result pages, events older than seven days and finished jobs older than 30 days. Export journals can retain paths, checksums and stream details for reuse and verification. Your exported files remain until you delete them.

### Remove data or revoke access

- In Settings → YouTube, use Unlink channel to remove the saved channel and associated private original permissions from that profile. Use Disconnect for a separately saved download session. Turn off CLI and MCP permissions you no longer want.

- To revoke the application's Google access, open Google account permissions (https://security.google.com/settings/security/permissions) and remove its access. Local unlinking and Google's permission controls are separate actions.

- Uninstalling removes this installation's profile store, account bindings and local job databases. Delete remaining downloads, settings, original session files, browser copies and backups separately if you no longer need them. Ask any external client you used to remove copies it retained.

For help, email software@xefande.com. Please leave out private video links, account tokens, session files and passwords.

### YouTube Downloader terms of use

YouTube Downloader is an independent Windows application by Xefande Software Development. It is not affiliated with or endorsed by YouTube or Google.

### Authorized use

By using YouTube Downloader you agree to be bound by the YouTube Terms of Service (https://www.youtube.com/t/terms). Use the application only where the service permits the action and you have the necessary rights and permissions. Do not use it to bypass access controls or obtain content without authorization.

### Your account and files

Review the privacy policy (https://youtubedownloader.xefande.com/privacy/) before connecting a Google account. Use only accounts you control. Keep your local profile and exported files secure. Allow only trusted applications and assistants to access your profile. Google controls the availability of its services and can limit or withdraw access.

### Third-party components

Third-party components are distributed under their respective licenses. See the license notice (https://youtubedownloader.xefande.com/license/) and the notices supplied with the software.

For questions, contact software@xefande.com.
