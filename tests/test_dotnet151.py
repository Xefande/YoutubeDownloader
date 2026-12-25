"""T26 · Compile the independent .NET client offline and exercise the real CLI parser.

The synthetic executor writes a small marker in an isolated folder. No network or
personal settings are involved. Pass the installed EXE directly to ClientExample
with the same URL and output arguments for a separate, authorized live run.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
JOB = "job_01JK2VZ9"
URL = "https://youtu.be/YE7VzlLtp-4"
SAMPLE = b"isolated desktop client fixture"


def synthetic_cli():
    sys.path.insert(0, str(ROOT))
    from yt_downloader import cli
    from yt_downloader.contracts import snapshot

    folder = Path.cwd()
    journal = folder / "operations"
    if sys.argv.count("--json") != 1:
        return 2

    def execute(operation, args):
        with journal.open("a", encoding="utf-8") as log:
            log.write(operation + "\n")
        assert args["guest"]
        if operation == "download":
            assert args["url"] == URL and Path(args["output"]) == folder
            assert args["wait_seconds"] == 0
            return snapshot("download", JOB, "queued", total=1)
        assert operation == "job_status" and args["job_id"] == JOB
        if journal.read_text().count("job_status") == 1:
            return snapshot("download", JOB, "running", total=1)
        example = ROOT / "tests" / "fixtures_v1" / "examples.json"
        response = json.loads(example.read_bytes())["download"]
        response["job_id"] = JOB
        item = response["items"][0]
        path = folder / "résultat & test.mp4"
        item.update(file_path=str(path), size_bytes=len(SAMPLE))
        item["artifacts"][0].update(file_path=str(path), size_bytes=len(SAMPLE))
        case = folder.name
        if case != "missing":
            path.write_bytes(SAMPLE if case != "truncated" else SAMPLE[:3])
        if case == "preview":
            response["dry_run"] = True
        elif case == "partial":
            response["status"] = "partial"
        elif case == "wrong_job":
            response["job_id"] = "job_01JK2VZ8"
        elif case == "missing_sidecar":
            item["artifacts"].append(dict(kind="subtitle", file_path=str(folder / "missing.srt"), size_bytes=123))
        return response

    from types import SimpleNamespace
    module = SimpleNamespace(Application=lambda ctx: SimpleNamespace(execute=execute))
    with patch.dict(sys.modules, {"yt_downloader.application": module}):
        return cli.run(sys.argv[1:])


class DotNetConsumer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dotnet = shutil.which("dotnet")
        if not dotnet:
            raise unittest.SkipTest(".NET SDK 9+ required")
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.env = dict(os.environ, DOTNET_CLI_HOME=str(cls.work / "dotnet-home"),
                       DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1",
                       DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1", PYTHONDONTWRITEBYTECODE="1")
        versions = subprocess.check_output([dotnet, "--list-sdks"], cwd=cls.work, env=cls.env,
                                           encoding="utf-8", timeout=20)
        sdks = [int(line.split(".")[0]) for line in versions.splitlines() if line[:1].isdigit()]
        if not sdks or max(sdks) < 9:
            raise unittest.SkipTest(".NET SDK 9+ required")
        shutil.copyfile(ROOT / "scripts" / "ClientExample.cs", cls.work / "ClientExample.cs")
        (cls.work / "NuGet.Config").write_text(
            "<configuration><packageSources><clear /></packageSources></configuration>", encoding="utf-8")
        (cls.work / "Client.csproj").write_text(
            f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net{max(sdks)}.0</TargetFramework>'
            '<OutputType>Exe</OutputType><Nullable>enable</Nullable><UseSharedCompilation>false</UseSharedCompilation>'
            '</PropertyGroup></Project>', encoding="utf-8")
        subprocess.run([dotnet, "build", "Client.csproj", "-o", "out", "--nologo", "--verbosity", "quiet"],
                       cwd=cls.work, env=cls.env, timeout=90, check=True)
        cls.client = cls.work / "out" / ("Client.exe" if os.name == "nt" else "Client")

    def test_submit_once_follow_and_verify(self):
        for case in ("success", "preview", "partial", "wrong_job", "missing", "truncated", "missing_sidecar"):
            with self.subTest(case=case):
                folder = self.work / "output & spaces" / case
                folder.mkdir(parents=True)
                result = subprocess.run([str(self.client), sys.executable, URL, str(folder), str(Path(__file__).resolve())],
                                        cwd=folder, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30)
                self.assertEqual((folder / "operations").read_text().splitlines(),
                                 ["download", "job_status", "job_status"])
                if case == "success":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    reply = json.loads(result.stdout)
                    self.assertEqual(reply["job_id"], JOB)
                    self.assertEqual(reply["status"], "completed")
                    self.assertEqual(Path(reply["items"][0]["file_path"]).read_bytes(), SAMPLE)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    sys.exit(synthetic_cli() if "--json" in sys.argv else unittest.main())
