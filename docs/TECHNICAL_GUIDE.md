# YouTube Downloader 1.5.1 technical guide

This guide is for programmers integrating or maintaining the Windows application. The public automation interface is API 1.0. Use the CLI for individual processes or MCP for a persistent local connection. Both can run without opening the desktop window. The application does not require a model or an AI account.

For the full command table, host configuration and protocol examples see [AI & commands](AGENT_INTEGRATION.md). To give an assistant a single file, use [AI_COMMAND.md](AI_COMMAND.md). The [user guide](USER_GUIDE.md) covers the desktop. Open **Guides → Examples** to inspect the Python MCP client, C# CLI client and JSON template. The two clients submit real downloads when given a source.

## 1. Choose an entry point

| Interface | Entry and responsibility |
| --- | --- |
| Desktop | No arguments. `vod_downloader.py` calls `main.main`. `ui.App` builds Tk controls and connects profiles, media selection and background requests. |
| CLI | `cli.run` parses the verb and options, normalizes request data and invokes `Application.execute`. Use an argument array and `--json`. |
| MCP | `mcp_server.configure` validates launch policy. `Server` accepts JSON-RPC on stdin, exposes only permitted tools and writes replies to stdout. |
| Worker | `jobs.launch` starts an isolated copy of the same executable or interpreter. Worker arguments and smoke switches are internal implementation details. |

**Offline integration test.** This Python example locates the usual installation for the current Windows user, calls the capabilities operation and checks the contract. It requires no URL, profile, network access or download folder. For a different installation pass the trusted absolute launcher shown under **Guides → AI command**.

```python
import json
import os
from pathlib import Path
import subprocess

def check_client(exe):
    proc = subprocess.run(
        [str(exe), "capabilities", "--request", "-", "--json"],
        input=b"{}", capture_output=True, timeout=60, shell=False,
    )
    if len(proc.stdout.splitlines()) != 1:
        raise RuntimeError(f"Unexpected framing, process exit {proc.returncode}")
    reply = json.loads(proc.stdout.decode("utf-8"))
    if (reply.get("schema_version") != "1.0"
            or reply.get("operation") != "capabilities"
            or reply.get("status") != "completed"
            or reply.get("exit_code") != 0 or proc.returncode != 0):
        raise RuntimeError((reply.get("error") or {}).get("code", "Bad reply"))
    return reply["data"]["operations"]

if __name__ == "__main__":
    exe = Path(os.environ["LOCALAPPDATA"]) / "YTDownloader" / "YTDownloader.exe"
    print(check_client(exe))
```

An unavailable executable, process timeout, incompatible schema and application failure need separate handling. A timeout after a write can leave a running job. Store the request key before submission and recover the same job before considering another write.

## 2. Wire format and permissions

The machine-readable definitions in the source tree are under `yt_downloader/api_v1/`. The packaged runtime loads its own copies. A client can discover operations from the installed application without a source checkout.

| Resource | Purpose |
| --- | --- |
| `tools.json` | Tool names, descriptions and JSON input schemas. Request field names use underscores. |
| `commands.json` | CLI examples paired with tool arguments, access groups and exit codes. |
| `data-result.schema.json` | Query results and ordinary application errors. |
| `download-result.schema.json` | Active and terminal download snapshots, items, planned outputs, artifacts and streams. |
| `update-result.schema.json` | Component maintenance snapshots. |
| `profiles.schema.json` | Local persisted profile document. Its integer schema version is separate from the wire version. |

`contracts.loads` rejects duplicate fields and non-finite numbers. `validate_request` applies JSON Schema Draft 2020-12 and checks URL identities, language duplicates and templates. Errors use public codes and sanitized messages. Keep raw extractor errors, headers and private inputs out of logs. CLI JSON input accepts one UTF-8 argument object of at most 1 MiB via `--request FILE` or `--request -`. The operation stays in the CLI verb. For example, `download` with `urls` dispatches `download_batch`. Do not mix request mode and ordinary options.

MCP transport uses one UTF-8 JSON-RPC message per line. Flush writes, match replies by unique request ID and drain stderr independently. The server allows 32 pending requests, dispatches tool calls through four threads and serializes output. An input line over 2 MiB fails. A serialized reply of 1 MiB or more is replaced with an RPC error. Ask for smaller data pages when necessary.

- In the stateful protocol, use `initialize`, check the negotiated `2025-11-25` version, send `notifications/initialized` and request `tools/list`.
- For `2026-07-28` discovery, supply `io.modelcontextprotocol/protocolVersion` and `io.modelcontextprotocol/clientCapabilities` in `params._meta` on each request. Check `server/discover` before calling tools.
- Handle top-level RPC `error` first. Then inspect `result.structuredContent` and `result.isError`. The text content contains the same application payload. Partial results may include usable files.
- `notifications/cancelled` concerns the RPC request. To cancel a durable job, issue `ytd_cancel` with its job ID and matching access scope. Continue to poll until terminal.

`application.permitted` derives the allowed operations from host context. The basic set has five operations. Standard adds retry, diagnostics, component status and capabilities. Extended adds inspection of jobs, logs, history, settings, profiles, languages and saved artifacts. Updating components, writing settings, opening Explorer and managing linked accounts each have explicit startup grants. Never accept these grants from a tool argument. A CLI process runs with the caller's Windows identity. Limit shell access separately.

## 3. Follow a download through the code

```text
GUI request / CLI arguments / MCP tools/call
    Application.execute → validate_request → permitted
    Jobs.execute → Application.execution → Application.output
    Jobs._submit → JobStore.create → worker launch
    jobs._run_job → media_pipeline.download_one
    metadata → catalog → make_plan → preflight
    dry run → plan
    real job → fetch → export → inspect → publish
    JobStore.save → jobs status → item and artifact records
```

A probe runs in its own child process with a 120-second caller timeout. It returns `data.tracks` and has no download job ID. A download, batch or tool update is durable. Track choices and actual downloads can see different provider responses, even within one session.

**Submission.** `contracts.source` canonicalizes a supported HTTPS YouTube URL to a single video identity or an explicitly bounded playlist. A batch accepts up to 100 URLs. A playlist is one download with `scope=playlist` and `playlist_limit` of 1 to 500. The worker expands the playlist before processing items. Within one job, an already completed copy of the same canonical URL can supply a reused item for another input position.

**Execution.** `Application.execution` resolves effective settings, the profile instance and account access. `safe_output` checks an absolute local path, protected locations, links and configured MCP roots. A saved output outside the permitted roots can fall back to the first root when output is omitted. Explicitly requesting an unauthorized destination fails. Use a separate approved folder to keep outputs predictable.

**Job identity.** `JobStore.create` uses a short SQLite write transaction to reserve a job. At most 16 jobs may hold leases. The pair of access scope and `idempotency_key` identifies a replay. The explicit request fingerprint excludes `wait_seconds`. A matching replay returns the original job, including its original resolved choices. A different request with the same key returns `CONFLICT`. Keep the installation, profile instance and access mode stable when recovering a job.

**Worker lifetime.** The worker receives a random ID in its argument list and a private claim token through stdin. The initial lease lasts 60 seconds. A successful claim starts a 30-second renewable lease. A watchdog checks the worker approximately once per second. Store initialization reconciles expired leases into interrupted results. Generation, claim and cancellation checks guard publication. A stale worker cannot simply resume writing a completed job.

## 4. Consume replies correctly

Queries such as `probe` return the common fields `schema_version`, `operation`, `status`, `exit_code`, `error` and `data`. A successful job submission or status lookup returns a snapshot with `operation=download` or `operation=tools_update`. A failed lookup can return an ordinary error envelope. Read the common fields before indexing operation-specific data.

| Observation | Client action |
| --- | --- |
| `queued`, `running` or `cancel_requested` | Preserve `job_id`. Expect null `exit_code` and a `next` instruction. Process exit 0 can mean accepted. |
| `next.tool=ytd_job_status` | Verify the job ID and access scope. Pass `next.arguments` to the status operation. Set a client deadline and keep the last valid continuation. |
| `page.next_cursor` | Continue the same job status query to read the remaining items. Do this even after the job finishes. |
| `data.next_cursor` | Repeat the original list or probe with `cursor`, the same access, limit and filters. |
| `completed` | Check `dry_run` and each item's status. A planned result has no exported file. |
| `partial`, `no_match`, `failed` or `cancelled` | Keep any valid outputs. Inspect individual failures and missing outputs before deciding on a retry. |
| `components` | This is a tool update. Check each component's `status`, `verified` and `error`. |

A CLI submission normally waits for completion. MCP submissions default to a five-second wait. Explicit `wait_seconds` ranges from 0 to 30. A zero wait is useful for interactive clients. Poll using the same profile and any returned `guest`, `require_account` or `account_revision`. Access changes can intentionally make a previous job appear unavailable.

Track, job and history pages in `JobStore` are snapshots with a 15-minute lifetime. Preserve the client connection, page size and filters. For a changed or expired cursor restart the read. Profile and language pages bind to a profile revision and caller context separately. A job's `index` is local to this job. `input_index` preserves its original input position through a retry. `jobs retry` creates a new job for a finished real download. With no indices it checks for missing or invalid outputs.

## 5. Media selection and file integrity

- `media_probe.py` configures the yt-dlp engine and Deno, checks the extracted identity and excludes upcoming or still-live videos. Linked sessions restrict transport and destinations. The public catalog omits direct stream URLs.
- `media_select.catalog` groups encodings into logical tracks. Video, audio and subtitle IDs depend on the source, access scope and track properties. They expire after 900 seconds. A stale or changed selection requires a new probe. Manual and automatic captions are distinct. Translated variants and live chat are excluded from the caption catalog.
- `media_select.make_plan` resolves audio, captions, video and container compatibility. It allows up to 16 audio and 32 subtitle tracks. For 2160p, `auto` tries 2160p, 1440p and 1080p. For 1440p it stops at 1080p. At 1080p and below it tries just the requested tier. `exact` limits selection to one tier. `lower` follows the ladder down to 480p. `best` ranks eligible sources by pixel area. No video upscaling is performed.
- `media_pipeline.download_one` applies the `after` filter before planning. Missing or older upload dates can produce a skipped item. `media_export.preflight` checks required tools and requested encoders even during a dry run. The plan reports selected tracks, estimated bytes when available and output kinds.
- `media_export.export` maps selected streams explicitly into FFmpeg. Video is copied. Audio can be copied or encoded, and subtitle text may need conversion. FFprobe checks streams, codecs and packet counts. Rotation can change reported dimensions. `selected_quality` is a tier. `resolution` is the measured size of the primary output.

The worker uses a temporary directory on the output volume. `publish` checks the account, destination, job lease and cancellation under the publication guard. It records a journal before placing the file, avoids replacing existing paths and compares file identity and SHA-256 after placement. An unfinished journal can require reconciliation. A failed secondary export can leave a valid primary file and a partial result.

Read `items[].artifacts[]` for all outputs and their `streams`. A separate audio or subtitle file is an artifact in its own right. Reuse compares the saved journal, path, file identity, size, content hash and probed streams. An existing name alone is insufficient. `verify` rechecks recorded outputs and returns `data.valid` plus per-file results. `reveal` also requires desktop permission on MCP.

## 6. Profiles, account state and local storage

The usual Windows install and state home is `%LOCALAPPDATA%\YTDownloader`. `app_paths.APP_DIR` is based on the executable directory in a frozen Windows build and the application root in a source checkout. `application.default_home` isolates other installations under `instances`. `YTDOWNLOADER_HOME` overrides the state home, while the tool location and legacy settings path still derive from the application. Treat state and exported media as private local data.

| Relative location | Owner and behavior |
| --- | --- |
| `vod_downloader.config.json` | Legacy settings in the app directory. `ProfileStore` derives initial values when no current profile document exists. |
| `profiles.json`, `profiles.json.bak`, `profiles.lock` | Versioned profile document, previous saved bytes and cooperating writer lock under the state home. |
| `state/<installation>/jobs.sqlite3` | Job payloads, results, events and page snapshots. Installation identity includes the resolved application path and installation marker when present. |
| `state/<installation>/exports/<scope>` | Content and stream journals used for reuse, repair and verification. |
| `vault/bindings.dat` | Local Windows account records protected with DPAPI and bound to the installation and home. Never include these in reports or client requests. |
| `tool-plans` | Short-lived component update plans tied to the installed state and publisher response. |
| `.yt-verified-151` and `.yt-tools.lock` | Active tool generations, activation journal and interprocess access lock in the application directory. |

Store initialization cleans up expired pages, events older than seven days and finished jobs older than 30 days. Job history is therefore temporary. Exported media has its own lifecycle. Keep a client-side record of approved results if long-term tracking is required.

**Settings precedence.** `ProfileStore.resolve` combines factory values, global settings, selected profile overrides and request fields in that order. A new selector replaces the previous selector for that media type. Changing modes drops incompatible options. An explicit empty subtitle list clears inherited captions. The desktop can supply its own first-run choices. For repeatable automation send the relevant media choices, output and guest flag explicitly.

**Concurrent edits.** Read `data.revision` immediately before writing. A settings patch changes supplied fields. Saving a profile replaces its full override set. Writers take a lock, compare revisions, validate the result and publish an atomic replacement. A stale revision yields code 17. Reload, compare and merge deliberately. The protected `default` profile uses guest access. The nine built-in language shortcuts are independent of extra languages and actual provider tracks.

**Profile identity.** A display name, automation name and internal profile instance have different purposes. Copying a profile gives it a new identity and guest access. A recreated profile cannot inherit a previous instance's account permission. A named profile can automatically select a permitted linked session. Send `guest=true` to require guest access or `require_account=true` and a current account revision to require the intended link.

**Local approval.** `account_policy.py` checks the channel, profile instance and host grants. `account_service.py` tracks pending requests, which expire after ten minutes. The owner approves or declines locally. Account revisions and profile revisions serve different purposes. Disconnect privileges are separate. `AccountService.guard` checks current linked access again at publication. Keep the original account choices on later status calls.

## 7. Desktop, maintenance and tests

Tk controls stay on the main thread. `automation_ui.py` submits service calls to worker threads and delivers results through a mailbox. Scheduled polling follows a job without blocking Tk. The desktop tracks view changes so responses from an earlier private context can be discarded. `guide_ui.py` renders local Markdown and examples as inert text. Clipboard and folder operations are explicit user actions.

For local diagnosis use `doctor --json` and `tools status --json`. Inspect `data.ready` and individual checks. `tools check --json` contacts approved publishers and can produce a 15-minute plan. Update only with authorization. `maintenance.py` validates staged component files, runs a smoke test, switches one family at a time and checks the active generation. A pending switch can restore the prior pointer on recovery. `tool_access.py` separates shared readers from exclusive maintenance. Preserve valid components when another family fails.

For source work use the application checkout containing `vod_downloader.py`, `yt_downloader/` and `scripts/`. The Windows build uses Python 3.12 and pinned dependencies in `requirements.txt` and `requirements-build.txt`. Run the following in that checkout. Release validation requires an existing matching package.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_tests.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\validate_release.ps1
```

For new tests use temporary state, a disposable legacy configuration and controlled media fixtures. In subprocess tests isolate the application directory as well as the state home. Cover malformed requests, permission denial, a stale revision, replay after a lost response and preservation of existing files. Use `test_contracts151.py` for schema checks, `test_jobs151.py` and `test_recovery151.py` for lifecycle cases, `test_media151.py` for media, and `test_agent_guide151.py` and `test_guide_window.py` for these integration paths. Report simulated checks separately from real provider downloads, host connections and installed-package tests.
