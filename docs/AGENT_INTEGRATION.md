# YouTube Downloader 1.5.2 for agents and Windows programs

Use the **CLI** when your program can launch a process per request. Use **MCP** when the host can keep a local subprocess alive and call its advertised tools. Both reach the same local application. The GUI is where the owner can review a link request. Public sources work as a guest.

[Magyar útmutató](AGENT_INTEGRATION_HU.md) · [Client template](../examples/agent-stdio.json) · [All operations](#operations) · [Troubleshooting](#errors)

**Giving a task to an assistant?** In **Guides → AI command**, use **Show AI file** to select [AI_COMMAND.md](AI_COMMAND.md) for attachment or **Copy AI file** to paste its complete text. Add the task in your own words. **Copy AI instructions** includes this computer's launcher and guide paths. Only share those paths with a trusted local assistant. A chat with no access to the target PC can prepare steps for you.

Open **Guides → AI & commands** for this reference. Section 8 pairs each CLI command with its MCP tool. Choose **Examples** for sample files or **Copy MCP config** for your client. For job handling, storage and implementation details, see the [technical guide](TECHNICAL_GUIDE.md). For desktop tasks, see the [user guide](USER_GUIDE.md).

## 1. Check the installed executable

Run **YouTube-Downloader-Setup.exe** as the Windows user who will run the integration. Finish setup and open a **local** PowerShell session under the same user. The example uses a dedicated folder in Videos. Change it before continuing if your chosen drive or folder differs.

```powershell
$ErrorActionPreference = 'Stop'
$app = Join-Path $env:LOCALAPPDATA 'YTDownloader'
$exe = Join-Path $app 'YTDownloader.exe'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Missing $exe" }
$out = Join-Path $env:USERPROFILE 'Videos\Agent Media'
New-Item -ItemType Directory -Force -Path $out | Out-Null
& $exe --version --json
& $exe capabilities --json
& $exe profiles list --json
```


The default installed program is `%LOCALAPPDATA%\YTDownloader\YTDownloader.exe`. Use the resulting full executable path as the host's command. Setup is a one-time installer. Point clients to the installed EXE. Starting the EXE without arguments opens the desktop app. A successful version check identifies `1.5.2`. The last two commands read capabilities and local profiles without contacting a media provider.

**Before authorizing an agent**, decide where files can go, whether the agent may use a particular local profile, and whether it may change settings. Start with one output folder and guest access. Review host requests to run commands separately. An agent permitted to run arbitrary local commands can also invoke the CLI directly under your Windows identity.

## 2. First CLI job

In the same PowerShell session, set `$url` to one video you own or have permission to save. Replace the illustrative ID before execution. The next steps contact the source. `probe` lists tracks, then the example queues a video with no audio stream. Save the returned job ID and request key if your automation can restart.

```powershell
$url = 'https://youtu.be/YE7VzlLtp-4'
& $exe probe --url $url --guest --json
$key = [guid]::NewGuid().ToString('N')
$reply = & $exe download --url $url --guest --quality 2160p --video-only --output $out --wait-seconds 0 --idempotency-key $key --json | ConvertFrom-Json
$reply | Select-Object job_id,status,exit_code,access_mode
while ($reply.next) {
    $id = $reply.job_id
    $reply = & $exe jobs status $id --wait-seconds 5 --json | ConvertFrom-Json
}
$reply.items | Select-Object index,status,selected_quality,file_path
```


A request accepted into the queue can exit with process code 0 while JSON `exit_code` is still `null`. Check `next`, then inspect the final `exit_code`, `status`, `summary`, `warnings` and each item. For production, handle empty output or a client timeout before parsing. The Python example below bounds the wait. The short loop assumes valid JSON and the default profile.

- For 2160p, `auto` tries 2160p, 1440p and 1080p. Use `--fallback exact` to require the requested tier or `--fallback lower` if smaller sizes are acceptable. Report the measured output size and streams when available.
- Use `--dry-run` to plan outputs without writing media. The extractor may still contact YouTube. Provide both `--url` arguments for a two-item batch. A v1 batch has at most 100 URLs. A playlist requires explicit `--scope playlist` and a bounded `--playlist-limit`. A video URL carrying a list hint stays a single request by default.
- In one request, use either one language, an ordered language list, all audio, or concrete track IDs. The request selector replaces the corresponding profile selector. `--no-subtitles` clears a previous subtitle choice for this run.

### Language and audio examples

```powershell
& $exe download --url $url --guest --audio-lang hu --strict-language --subtitles hu,en --strict-subtitles --output $out --json
& $exe download --url $url --guest --audio-only mp3 --output $out --json
& $exe download --url $url --guest --subs-only --subtitles hu --output $out --json
```


If Hungarian audio is unavailable, check the probe result for its actual languages and roles. A strict language request fails when a matching track is absent. For two tracks in the same language, select the exact track ID returned by a new probe for this source and profile. After changing access, discard old track IDs and cursors. Use `cs` for Czech, `pt-BR` for Brazilian Portuguese. Adding a language shortcut does not add a track to a video.

## 3. Python and external processes

Pass an argument array. Use `--json` for exactly one UTF-8 response on stdout. For structured input use `--request -` and send one UTF-8 JSON object containing the operation arguments on stdin. The operation stays in the command. A file path can replace `-`. Keep normal option switches separate from request-file mode. Repeated URLs use an array named `urls` in this object. Never concatenate a title, URL or model response into a shell command.

The script below only lists profiles when started directly. Call `download(approved_url, absolute_output, durable_key)` from your own code after confirming intent. Reuse the same key for the same unchanged request after losing a response. A different request with the old key can return 17. Keep the original account choices together with the job identifier.

```python
import json
import os
from pathlib import Path
import subprocess
import time

exe = Path(os.environ["LOCALAPPDATA"]) / "YTDownloader" / "YTDownloader.exe"

def call(verb, arguments, timeout=90):
    p = subprocess.run(
        [str(exe), *verb, "--request", "-", "--json"],
        input=json.dumps(arguments, ensure_ascii=False).encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, shell=False,
    )
    if len(p.stdout.splitlines()) != 1:
        raise RuntimeError(f"No single JSON response (process {p.returncode})")
    result = json.loads(p.stdout.decode("utf-8"))
    if p.returncode != (result["exit_code"] or 0):
        raise RuntimeError("Unexpected process status")
    return result

def download(url, output, key):
    args = dict(url=url, output=str(output), guest=True, wait_seconds=0,
                quality="2160p", mode="video_only", idempotency_key=key)
    result = call(["download"], args)
    until = time.monotonic() + 300
    while result.get("next"):
        follow = result["next"]
        if follow["tool"] != "ytd_job_status":
            raise RuntimeError("Unexpected continuation")
        q = follow["arguments"]
        if q["job_id"] != result["job_id"]:
            raise RuntimeError("Job identity changed")
        if time.monotonic() >= until:
            return result
        result = call(["jobs", "status"], q)
        if result.get("next"):
            time.sleep(1)
    return result

if __name__ == "__main__":
    print(call(["profiles", "list"], {})["exit_code"])
```


If `next` remains after the local deadline, persist it and resume later. A timeout of your process or closed client does not cancel the underlying work. A lost JSON response is ambiguous. Look up the job or replay the unchanged keyed request before starting another job. Allow startup time for the packaged application.

## 4. Connect an MCP client

The server speaks newline-delimited UTF-8 JSON-RPC on **stdio**. The host launches one executable, keeps stdin open and reads stdout. Run the server on the Windows machine where the program and selected paths exist. A remote extension host, container or WSL process needs its own compatible launch arrangement. Do not enter the command as an HTTP URL.

### Resolve both path tokens first

Start with the PowerShell variables from section 1. `__EXE__` and `__OUTPUT__` are literal template tokens. The downloader does not interpolate these names. PowerShell resolves the installed EXE and output directory, then serializes two complete JSON examples to the console. It leaves client settings untouched.

```powershell
$template = Join-Path $app 'examples\agent-stdio.json'
$entry = (Get-Content -LiteralPath $template -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers.yt_downloader
$entry.command = (Resolve-Path -LiteralPath $exe).Path
$entry.args[-1] = (Resolve-Path -LiteralPath $out).Path
@{ mcpServers = @{ yt_downloader = $entry } } | ConvertTo-Json -Depth 8
@{ servers = @{ yt_downloader = @{ type = 'stdio'; command = $entry.command; args = $entry.args } } } |
    ConvertTo-Json -Depth 8
```


Copy only the relevant server entry into the existing map. Keep each argument as one string, including a path with spaces. In JSON, type `C:\\Users\\Example\\Videos\\Agent Media` to represent a Windows path with single backslashes. In TOML single-quoted strings use one backslash. Do not put an extra pair of quotes inside a path value. Use literal absolute paths in stored configuration. Expansion of `%LOCALAPPDATA%`, `$env:USERPROFILE` and shell expressions depends on the launcher.

### Codex CLI and IDE

Open your user-level `%USERPROFILE%\.codex\config.toml` with the standard Codex home. Add one table, substituting the two real paths. The executable goes in `command` and the individual arguments in `args`. Reload the host, run `codex mcp list` and check the connection in `/mcp`. [Codex MCP settings](https://developers.openai.com/codex/mcp/) · [Configuration locations](https://developers.openai.com/codex/config-basic/)

```toml
[mcp_servers.yt_downloader]
command = '__EXE__'
args = ['mcp', '--stdio', '--toolset', 'basic', '--allow-output', '__OUTPUT__']
```


### Claude Desktop

Open **Settings → Developer → Edit Config**. On Windows the usual file is `%APPDATA%\Claude\claude_desktop_config.json`. Merge this entry under `mcpServers`, using the first generated JSON. Quit the desktop client completely and start it again. Look for `yt_downloader` in its available connectors. [Local server configuration for Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers)

```json
{
  "mcpServers": {
    "yt_downloader": {
      "command": "__EXE__",
      "args": ["mcp", "--stdio", "--toolset", "basic", "--allow-output", "__OUTPUT__"]
    }
  }
}
```


### Visual Studio Code

For the editor-managed connection, run **MCP: Open User Configuration** from the Command Palette, or use `.vscode/mcp.json` for a trusted local workspace. Merge the second generated JSON under `servers`. Keep machine-specific paths in the user profile. Check **MCP: List Servers**, start the local entry, review the trust prompt and inspect its tools. If using the portable Copilot configuration in a different session, use its `mcpServers` layout. [VS Code configuration formats and commands](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)

```json
{
  "servers": {
    "yt_downloader": {
      "type": "stdio",
      "command": "__EXE__",
      "args": ["mcp", "--stdio", "--toolset", "basic", "--allow-output", "__OUTPUT__"]
    }
  }
}
```


These examples follow the documented client schemas. The offline checks exercise the executable adapter, server policies and JSON exchanges. They do not establish that a particular client build, managed policy or remote runtime accepts a local process. After changing permissions, stop the old server, start a new one and refresh tool discovery.

## 5. Permissions and output

The flags below belong in the host's **startup arguments**. A model's tool call can only supply fields in the listed input schema. Use the default `basic` toolset for routine downloads, including asynchronous work. Its five tools already allow writing media into an approved folder. A discovery call is a safe first check. Ask before running a download.

| Startup choice | What it grants |
| --- | --- |
| `--toolset basic` | Five operations: probe, single download, batch download, status and cancellation. |
| `--toolset standard` | Basic plus retry, diagnostics, component status and capabilities. |
| `--toolset extended` | Standard plus job lists, history, logs, verification and read-only settings, profiles and languages. |
| `--allow-output DIR` | Repeat per approved absolute local folder. Omitting all roots uses the app's downloads folder. With several roots, pass an explicit output for predictable placement. |
| `--allow-settings-write` | Extended only. Creates, changes or removes profiles and language shortcuts and changes global settings. |
| `--allow-tool-updates` | Standard or extended. Allows explicit component updates. |
| `--allow-desktop` | Extended only. Allows opening the local folder for an authorized result. |
| `--allow-account-profile editor` | Binds this process to the current instance of the named custom profile. Enables locally approved use, including basic. Standard and extended also expose status. Repeat for each allowed name. |
| `--allow-account-management` | Extended plus at least one approved profile name. Allows starting, renewing and cancelling local requests. |
| `--allow-account-disconnect` | Extended plus an allowed profile and the owner's separate disconnect permission. Existing jobs can lose access. |

**Two launch policies.** Each line below starts a foreground server. Use the corresponding argument array in a host, or pipe protocol messages from a test program. An idle process waits for input. Closing stdin ends the server.

```powershell
& $exe mcp --stdio --toolset basic --allow-output $out
& $exe mcp --stdio --toolset extended --allow-output $out --allow-account-profile editor --allow-account-management
```

The second policy presumes an existing `editor` profile. It grants the ability to initiate requests. The operator must still approve use on that channel. Restart the server after recreating a named profile. An explicit output outside policy fails with code 13. When a saved output is outside the configured roots, an omitted output uses an allowed root. Prefer a separate, local folder. Avoid UNC paths, links, junctions, traversal components, runtime folders and the protected vault.

## 6. Implement a stdio host

Use `CreateProcess` or an equivalent process API to start `[EXE, "mcp", "--stdio", "--allow-output", OUTPUT]`. Capture stdin, stdout and stderr separately. Each frame below is one line, ending with LF. Flush each write. Use a unique request ID and match replies by ID. Tool calls can finish out of order. Reserve stdout for protocol messages and drain stderr independently.

**Stateful handshake.** Wait for the initialization reply and check its version before sending the initialized notification. List the tools and check their input schemas. The sample status lookup uses a fabricated job ID, so a clean test profile should receive application code 16. This checks the client error path offline.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"local-review","version":"1.0"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"ytd_job_status","arguments":{"job_id":"job_01JK2VZ9","wait_seconds":0}}}
```


**Stateless discovery.** On a separate process, include the two metadata keys in each request, including subsequent `tools/call` requests. Check that the requested version appears in the discovery result.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}
```


For an actual call, send `params.name` equal to one of the returned tool names and `params.arguments` equal to the validated input object. Handle a JSON-RPC `error` before inspecting `result`. Use `result.structuredContent` as the application response and check `result.isError` as well as `status` and `exit_code`. A denied or hidden method can fail at the protocol layer. Do not turn a response's text into a shell command.

`tools/list` describes the tool set. A client can request a smaller page of *application data* using `limit`. When `next_cursor` is present, repeat the original operation with the same profile, access, filters and cursor. Download items use `page.next_cursor`. Preserve the client instance and restart pagination on conflict. A completed job can still have another page of items. A `next` value indicates continued execution. For an outstanding request use `notifications/cancelled` with the matching `requestId`. To cancel a durable job call `ytd_cancel` with its own `job_id`. Close stdin and wait for process exit when the client finishes.

### Tool argument examples

```jsonl
{"name":"ytd_probe","arguments":{"url":"https://youtu.be/YE7VzlLtp-4","guest":true,"limit":10}}
{"name":"ytd_download","arguments":{"url":"https://youtu.be/YE7VzlLtp-4","mode":"video_only","quality":"2160p","guest":true,"wait_seconds":0,"idempotency_key":"cut-151-001"}}
{"name":"ytd_job_status","arguments":{"job_id":"job_01JK2VZ9","wait_seconds":5}}
```

Each line above is a separate `tools/call` parameter object. Replace the sample job ID with the real ID. If the result has `next`, keep access parameters exactly as returned. A safe agent instruction is:

> Ask for the authorized video and destination. Use guest access unless I explicitly authorize a linked account. Preview available tracks. If my requested audio or subtitles are missing, list the alternatives and ask before substituting. Resume the returned job. Report actual tracks, verified file paths, and missing items. Ask before changing settings, linking an account or updating tools.

## 7. Named profiles and optional local approval

Read the current `data.revision` before each profile write. The following example creates `editor` and adds Japanese. Run it once if the ID is unused. If creation fails, stop and check the error. A copy starts with its own identity and guest access. It retains media settings, extra languages and remembered subtitle selections.

```powershell
$rev = (& $exe profiles list --json | ConvertFrom-Json).data.revision
& $exe profiles create editor --display-name 'Editor' --revision $rev --json
$rev = (& $exe profiles show editor --json | ConvertFrom-Json).data.revision
& $exe languages add ja --profile editor --revision $rev --json
& $exe languages list --profile editor --json
```


`profiles save` replaces the complete set of overrides. Read the current settings first when editing one field. On code 17, reload and reconcile rather than overwriting a concurrent change. The stable lowercase ID `default` is protected and always a guest. One-time command arguments take precedence over profile values. Other profiles are independent of `default` overrides.

| Caller intent | CLI | MCP arguments |
| --- | --- | --- |
| Public download | Omit profile | Omit profile |
| Saved preferences and any approved link | `--profile editor` | `{"profile":"editor"}` |
| Preferences, once as guest | `--profile editor --guest` | `{"profile":"editor","guest":true}` |
| Stop if a link is unavailable | `--profile editor --require-account` | `{"profile":"editor","require_account":true}` |
| Pin one grant | Add `--account-revision c17` to the preceding request | Also add `"account_revision":"c17"` |

Use the returned revision in place of `c17`. The public status result shows local eligibility. Media access to a particular source is checked separately. For a strict task specify the account requirement on the **first** request. Forced guest and a required account are mutually exclusive. If a normal, named profile lacks a usable local grant, it can start as guest. Inspect `access_mode`. Once a linked job starts it cannot silently change to another account or guest.

**Operator flow.** In Settings → Profiles → YouTube choose a custom profile, confirm the origin and request ID, and review the local request. Only the operator can select an existing compatible YouTube-only session in the local dialog and approve the link. Identity may be unverified. Only grant the necessary CLI or MCP channels, and review disconnect rights separately. Keep the original file protected. The chosen file remains on disk and sessions can expire. Never supply its contents, name or path, a password, or a verification code in chat, arguments, logs or client configuration.

When the owner explicitly requests a new link, start with status, use its **account revision** and keep the request ID. For an existing link use `account renew`. The example assumes `editor` is currently unlinked.

```powershell
$status = (& $exe account status --profile editor --json | ConvertFrom-Json).data
$attempt = [guid]::NewGuid().ToString('N')
$request = (& $exe account connect --profile editor --account-revision $status.account_revision --idempotency-key $attempt --json | ConvertFrom-Json).data
& $exe account status --profile editor --request-id $request.request_id --json
```


A human in an interactive terminal can open the same review window with `account approve --profile editor --request-id ID`. This command is local and interactive. A machine cannot approve. Poll after 2 seconds, then 5 seconds, then at most once per 10 seconds, or return to the operator. A pending request expires after 10 minutes. Query the request from the original client. Stop polling on a terminal request state. Check `can_use` and the latest account revision before resuming the requested action. Reuse the same idempotency key only for an identical pending operation. Never initiate linking as an automatic response to an authentication failure.

After a renewal, permission change or disconnect, use a fresh probe and new request. Status, history, cursors, track IDs, replay keys and export verification are bound to the original scope. A denied or revoked job can return 16. Preserve the original output and let the owner decide what to do next.

### Test the connection without a media URL

On first startup choose **List tools** in the client. A basic server should offer five tools. Call `ytd_job_status` with `{"job_id":"job_01JK2VZ9","wait_seconds":0}` on an empty test installation. The expected application error is 16. The host reached the local service and understood its response. Switch back to a real job ID for regular use.

If the host shows no tools, check the following in order:

1. Run `& $exe --version --json` in the same Windows account. Check that the host invokes this exact executable. Reopen the generated configuration and look for unresolved tokens or double quoting.
2. Check the client log for an early process exit. Use `& $exe mcp --help` to confirm the installed switches. Each launcher argument occupies its own element. Keep `--stdio` after `mcp`.
3. Check that the specified output folder exists, is writable and is visible in this host session. An owner-approved output folder may contain spaces. A startup policy error can occur before any tools appear.
4. If `tools/list` works but a tool is absent, review the discovery result and the startup grants. Reconnect after changing the command. Approve only the required tools in the host.
5. For a job that reports 16, restore the original client scope, profile and access fields. A cursor can expire or become invalid after a restart. Start with a new first page. Leave other people's jobs alone.

### Resume and verify a local result

Keep the original `$id`. For the default guest job in section 2, the following commands read its status, events and the files for item 0. An item index identifies one submitted source and can cover several exported files. Choose a completed item for verification. A cancelled or failed item may have no output. Use the exact returned item index.

```powershell
$id = $reply.job_id
& $exe jobs status $id --wait-seconds 0 --json
& $exe jobs log $id --limit 10 --json
& $exe verify --job $id --index 0 --json
```


To repeat only index 0 with explicit approval, use `jobs retry ID --indices 0 --wait-seconds 0 --json` with a **new** operation key. Record the new job ID. A request to reuse a result can still perform content and stream checks. A historical record alone cannot prove a file is usable today.

### Change or remove the connection

Stop the server from the client, remove only its named entry, and restart the client. This stops further calls over that process. Use the local profile panel to revoke account access separately. Submitted jobs can keep running. Review them before disconnecting. Existing exported media stays on disk.


<a id="operations"></a>
## 8. All 30 paired operations

The CLI column shows the verb. Add `--json` for automation. On MCP, pass the tool's input properties directly to `arguments`. The right-hand column is a concise use case. Always check `tools/list` for the actual exposed subset. Local interactive approval is outside the table.

| CLI | MCP | Access group | Purpose |
| --- | --- | --- | --- |
| `download` | `ytd_download` | `basic` | Save a single source |
| `download --url A --url B` | `ytd_download_batch` | `basic` | Submit multiple URLs with shared choices |
| `probe` | `ytd_probe` | `basic` | List tracks |
| `jobs status` | `ytd_job_status` | `basic` | Read or wait for job progress |
| `jobs cancel` | `ytd_cancel` | `basic` | Request cancellation |
| `jobs retry` | `ytd_retry` | `standard` | Retry missing or selected indices |
| `doctor` | `ytd_doctor` | `standard` | Diagnose local setup |
| `tools check` | `ytd_tools_status` | `standard` | Inspect component versions |
| `tools update` | `ytd_update_tools` | `maintenance` | Update selected components |
| `capabilities` | `ytd_capabilities` | `standard` | Read supported operations |
| `jobs list` | `ytd_jobs` | `extended` | List jobs in scope |
| `history list` | `ytd_history` | `extended` | List prior outputs |
| `verify` | `ytd_verify` | `extended` | Recheck exported files |
| `settings show` | `ytd_settings` | `extended` | Read global settings |
| `settings set` | `ytd_save_settings` | `settings-write` | Patch global settings |
| `profiles list` | `ytd_profiles` | `extended` | List profiles and revision |
| `profiles save` | `ytd_save_profile` | `settings-write` | Replace all profile overrides |
| `jobs log` | `ytd_job_log` | `extended` | Read job events |
| `reveal` | `ytd_reveal` | `desktop` | Open the output folder |
| `profiles create` | `ytd_create_profile` | `settings-write` | Create or copy a profile |
| `profiles show` | `ytd_profile` | `extended` | Inspect a profile |
| `profiles delete` | `ytd_delete_profile` | `settings-write` | Delete a custom profile |
| `languages list` | `ytd_languages` | `extended` | List pinned and added languages |
| `languages add` | `ytd_add_language` | `settings-write` | Add a language shortcut |
| `languages remove` | `ytd_remove_language` | `settings-write` | Remove a language shortcut |
| `account status` | `ytd_account_status` | `account` | Check access or poll a request |
| `account connect` | `ytd_account_connect` | `account-management` | Request a new link |
| `account renew` | `ytd_account_renew` | `account-management` | Request renewal |
| `account cancel` | `ytd_account_cancel` | `account-management` | Cancel a pending request |
| `account disconnect` | `ytd_account_disconnect` | `account-disconnect` | Revoke a local link |

<a id="errors"></a>
## 9. Interpreting failures and maintaining the installation

A normal query puts its result under `data`. Download and update results have top-level job fields. An active snapshot carries a null `exit_code` and a continuation. A terminal result can contain several items. Check each item's status and artifacts before handing a file to another program. A top-level success after `--dry-run` describes a plan.

| Exit | Agent response |
| --- | --- |
| 0 | Read the terminal status or continue `next`. Check whether a file was created, reused, skipped or only planned. |
| 1, 2 | For 1 retain sanitized diagnostics. For 2 fix the malformed request. Check the negotiated schema and mutually exclusive flags. |
| 3, 4 | Inspect partial outputs and missing items. For 4 check filters and scope. Retry only authorized missing indices. |
| 5, 6, 7 | For 5 ask the owner to check the selected link. For 6 confirm the source is available to that user. For 7 inspect the tracks and the exact quality or language constraints. |
| 8, 9 | Check installed components or transient connectivity. Retry only after resolving the cause. |
| 10, 11, 12 | Check output permissions, file verification or an exclusive tools lock. Keep existing media during repair. |
| 13, 14, 15 | Review host grants, component update results or local configuration. Resolve the profile ID and check its JSON before another write. |
| 16, 17 | Check job identity and current access. Reload stale revisions or restart a paged read. Preserve the original idempotency key for an identical replay. |
| 18, 19, 130 | Check job status after a timeout, inspect distinct failures separately, or acknowledge cancellation. |

Run these local checks before updating. A component status check may contact its publisher. Ask the owner before network maintenance. A maintenance operation can return its own background job. Check component results and re-run diagnostics after it completes.

```powershell
& $exe doctor --json
& $exe tools check --json
& $exe mcp --help
```


For a locally approved update run `tools update --component all --json`. Finish active downloads first. Restart each long-lived host when changing its launch flags. Never replace the client's MCP configuration with the contents of a tool response. Review output locations in the host's file permissions as well as in the downloader.
