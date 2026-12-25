# YouTube Downloader user guide

[Magyar útmutató](USER_GUIDE_HU.md) · [AI, CLI and MCP reference](AGENT_INTEGRATION.md)

## Save your first video

1. Copy a link to a video you own or have permission to save. Click **Paste links**. Put one address on each line. Public videos usually work without signing in.
2. The first launch selects **Video + audio**, **2160p max (4K)**, **No limit**, the default audio track and English subtitles. Upgrades keep saved preferences. Choose the destination with **Browse…**.
3. Click **Check download** to see the available resolution, file types and any missing tracks. No media is saved. If you change the links or settings, **Previous download plan** marks the earlier result. Click **Check download** again to refresh it. Hover over a control for help.
4. Click **Download video**. **Open folder** takes you to the destination. **Jobs & files** lets you check each result. If you click **Cancel**, completed files stay in the destination folder.

The progress bar moves as soon as a download starts. When the source size is known, it shows the bytes transferred for the current output, including separate video and audio streams. During preparation, conversion or an unknown-length transfer the moving indicator shows activity without guessing a percentage. **Activity** updates the current line as the job runs. **Jobs & files** shows the final result.

## Choose what to keep

- **Audio only**. Choose an **Audio format** such as MP3. Choose a language under **Audio track** or use **Scan tracks** for one link. Select a single row and click **Use track**. Finish with **Download audio**.
- **Video only**. Save the picture without an audio track.
- **Subtitles**. Save captions separately. To request them alongside a video, select **Include subtitles** and **+ Languages**.

For multiple tracks from one source, choose **Multiple tracks** in the audio picker. For several links, open **More options → Advanced media settings…** and set languages in order of preference. Each video may offer different tracks. Turn off **Include subtitles** if you only want the media file. If you enabled **Check only**, turn it off under **Options active** before downloading.

## Reuse your choices

Open the **Profile** list and choose **+ Add profile…**. Enter a name, then click **Create profile**. Choose your format and languages and click **Save to profile**. You can link a YouTube account under **Settings → YouTube** on a personal profile. **Use YouTube account** only appears for a linked profile. The default profile always works without an account.

## Get help or connect an assistant

Open **Guides** or press **F1**. Choose **Command list** for all 30 operations. **AI & commands** covers the CLI and MCP setup. **Examples** shows the sample files.

- Choose **AI command → Show AI file** to attach `AI_COMMAND.md` to a chat or choose **Copy AI file** to paste its contents. An assistant needs access to a local terminal or MCP client to run commands. **Technical guide** explains how the application works.
- Use **Copy AI instructions** for a local assistant. Paste the machine-specific instructions into its chat. Try asking it to list available operations before starting a download.
- **MCP config**. Select Codex, VS Code or JSON, then **Copy MCP config**. Merge the entry into your local client settings. Check the permitted output folder before connecting.
- **Open guides folder**. Find the guide files to share. **Open app folder** opens the folder containing the installed program.
