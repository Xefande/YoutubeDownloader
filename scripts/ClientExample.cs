// .NET 9+ console client. Usage: ClientExample YTDownloader.exe URL OUTPUT
// For a local checkout use: ClientExample python.exe URL OUTPUT path/to/vod_downloader.py
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

internal static class ClientExample
{
    static async Task<JsonElement> Invoke(string[] args, string[] command, CancellationToken token)
    {
        var start = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false,
            RedirectStandardOutput = true,
            StandardOutputEncoding = new UTF8Encoding(false, true),
            CreateNoWindow = true
        };
        if (args.Length == 4) start.ArgumentList.Add(args[3]);
        foreach (var arg in command) start.ArgumentList.Add(arg);
        start.ArgumentList.Add("--json");
        using var child = Process.Start(start) ?? throw new IOException("Client launch failed.");
        using var stop = token.Register(() =>
        {
            if (!child.HasExited) child.Kill(entireProcessTree: false);
        });
        var output = await child.StandardOutput.ReadToEndAsync(token);
        await child.WaitForExitAsync(token);
        using var document = JsonDocument.Parse(output);
        var reply = document.RootElement;
        if (reply.GetProperty("schema_version").GetString() != "1.0" || child.ExitCode != 0 ||
            reply.GetProperty("operation").GetString() != "download" ||
            reply.GetProperty("dry_run").GetBoolean() || reply.GetProperty("error").ValueKind != JsonValueKind.Null)
            throw new InvalidDataException("Download was rejected, partial, failed or only a preview.");
        return reply.Clone();
    }

    static async Task<int> Main(string[] args)
    {
        if (args.Length is not (3 or 4))
        {
            Console.Error.WriteLine("Usage: ClientExample EXE URL OUTPUT [SCRIPT]");
            return 2;
        }
        try
        {
            string root = Path.GetFullPath(args[2]);
            using var timeout = new CancellationTokenSource(TimeSpan.FromHours(2));
            // Submit once. A transport failure never authorizes another submission.
            var result = await Invoke(args, ["download", "--url", args[1], "--output", root,
                "--guest", "--wait-seconds", "0"], timeout.Token);
            var job = result.GetProperty("job_id").GetString();
            if (string.IsNullOrWhiteSpace(job)) throw new InvalidDataException();
            while (result.GetProperty("exit_code").ValueKind == JsonValueKind.Null)
            {
                var next = result.GetProperty("next");
                if (next.GetProperty("tool").GetString() != "ytd_job_status" ||
                    next.GetProperty("arguments").GetProperty("job_id").GetString() != job)
                    throw new InvalidDataException("Invalid follow-up.");
                await Task.Delay(250, timeout.Token);
                result = await Invoke(args, ["jobs", "status", job, "--guest", "--wait-seconds", "5"], timeout.Token);
                if (result.GetProperty("job_id").GetString() != job) throw new InvalidDataException();
            }

            var items = result.GetProperty("items");
            if (result.GetProperty("status").GetString() != "completed" ||
                result.GetProperty("exit_code").GetInt32() != 0 ||
                result.GetProperty("next").ValueKind != JsonValueKind.Null ||
                result.GetProperty("summary").GetProperty("total").GetInt32() != 1 ||
                items.GetArrayLength() != 1 || items[0].GetProperty("status").GetString() is not ("completed" or "reused"))
                throw new InvalidDataException("No successful terminal item.");
            var files = items[0].GetProperty("artifacts");
            if (files.GetArrayLength() == 0) throw new InvalidDataException("No files to verify.");
            foreach (var file in files.EnumerateArray())
            {
                string path = file.GetProperty("file_path").GetString()!;
                if (!Path.IsPathFullyQualified(path)) throw new InvalidDataException();
                string relative = Path.GetRelativePath(root, path);
                if (Path.IsPathRooted(relative) || relative == ".." ||
                    relative.StartsWith(".." + Path.DirectorySeparatorChar, StringComparison.Ordinal))
                    throw new InvalidDataException("Artifact outside output directory.");
                var actual = new FileInfo(path);
                if (!actual.Exists || actual.Length <= 0 || actual.Length != file.GetProperty("size_bytes").GetInt64())
                    throw new InvalidDataException("Missing or incomplete artifact.");
            }
            Console.OutputEncoding = new UTF8Encoding(false);
            Console.WriteLine(result.GetRawText());
            return 0;
        }
        catch (OperationCanceledException)
        {
            Console.Error.WriteLine("Timed out. Check job status before considering another request.");
            return 1;
        }
        catch (Exception)
        {
            Console.Error.WriteLine("No verified completion. Inspect local jobs before resubmitting.");
            return 1;
        }
    }
}
