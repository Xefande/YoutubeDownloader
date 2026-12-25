"""Independent stdio client. Usage: python client_example.py EXE URL OUTPUT [--legacy]."""
import argparse
import json
from pathlib import Path
import subprocess
import threading
import time


def download(exe, url, output, legacy=False, *, options=None):
    """Submit once, poll by job ID, and check every advertised output before returning."""
    output = Path(output).resolve()
    command = [str(Path(exe).resolve()), "mcp", "--stdio", "--allow-output", str(output)]
    modern = "2026-07-28"
    meta = {} if legacy else {"_meta": {"io.modelcontextprotocol/protocolVersion": modern,
                                         "io.modelcontextprotocol/clientCapabilities": {}}}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        seq = 0

        def send(method, params=None, notify=False):
            nonlocal seq
            seq += 1
            request = dict(jsonrpc="2.0", method=method, params={**meta, **(params or {})})
            if not notify:
                request["id"] = seq
            process.stdin.write(json.dumps(request).encode() + b"\n")
            process.stdin.flush()
            if not notify:
                response = json.loads(process.stdout.readline(1024 * 1024))
                if response.get("id") != seq or "error" in response:
                    raise RuntimeError("Unexpected MCP response.")
                return response["result"]

        def call(name, args):
            reply = send("tools/call", {"name": name, "arguments": args})
            data = reply["structuredContent"]
            if reply.get("isError") or data != json.loads(reply["content"][0]["text"]):
                raise RuntimeError((data.get("error") or {}).get("code", "Unexpected MCP result."))
            return data

        watchdog = threading.Timer(1800, process.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            if legacy:
                hello = send("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                                 clientInfo=dict(name="python-client", version="1")))
                if hello["protocolVersion"] != "2025-11-25":
                    raise RuntimeError("Unexpected protocol.")
                send("notifications/initialized", notify=True)
            elif modern not in send("server/discover")["supportedVersions"]:
                raise RuntimeError("Incompatible server.")
            names = {t["name"] for t in send("tools/list")["tools"]}
            if names != {"ytd_download", "ytd_download_batch", "ytd_probe", "ytd_job_status", "ytd_cancel"}:
                raise RuntimeError("Expected the five basic tools.")
            args = dict(options if options is not None else {"quality": "2160p", "mode": "video_only"})
            args.update(url=url, output=str(output), guest=True, wait_seconds=0)
            data = call("ytd_download", args)
            jid = data["job_id"]
            while data["status"] in {"queued", "running", "cancel_requested"}:
                data = call("ytd_job_status", dict(job_id=jid, guest=True, wait_seconds=5))
                if data["job_id"] != jid:
                    raise RuntimeError("Job identity changed.")
                if data["status"] == "queued":
                    time.sleep(.25)
            if (data["status"] != "completed" or data["exit_code"] != 0 or data["dry_run"]
                    or len(data["items"]) != 1 or data.get("access_mode") != "guest"):
                raise RuntimeError("No verified guest download.")
            item = data["items"][0]
            artifacts = item["artifacts"]
            if (item["status"] not in {"completed", "reused"} or not artifacts or
                    item["file_path"] != artifacts[0]["file_path"]):
                raise RuntimeError("Missing or incomplete file list.")
            for artifact in artifacts:
                path = Path(artifact["file_path"])
                if (not path.is_absolute() or path.resolve() != path or not path.is_relative_to(output)
                        or not path.is_file() or path.stat().st_size != artifact["size_bytes"]
                        or artifact["size_bytes"] <= 0):
                    raise RuntimeError("Output does not match the advertised artifact.")
            process.stdin.close()
            if process.wait(timeout=20):
                raise RuntimeError("MCP shutdown failed.")
            return data
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe")
    parser.add_argument("url")
    parser.add_argument("output")
    parser.add_argument("--legacy", action="store_true")
    print(json.dumps(download(**vars(parser.parse_args()))))
