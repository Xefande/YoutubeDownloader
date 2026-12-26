// Windows x64 setup. The only payload is the tested, hash-pinned internal archive.
using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Diagnostics;
using System.Drawing;
using System.Windows.Forms;
using System.ComponentModel;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("YouTube Downloader Setup")]
[assembly: AssemblyCompany("Xefande")]
[assembly: AssemblyProduct("YouTube Downloader")]
[assembly: AssemblyVersion(Payload.Version)]
[assembly: AssemblyFileVersion(Payload.Version)]

internal static class Setup {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    internal static readonly string AppDir = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "YTDownloader");
    internal static readonly string Exe = Path.Combine(AppDir, "YTDownloader.exe");

    internal static string Action {
        get {
            if (!File.Exists(Exe)) return "Install";
            string version = FileVersionInfo.GetVersionInfo(Exe).ProductVersion;
            return version == Payload.Version || version == Payload.Version + ".0" ? "Repair" : "Update";
        }
    }

    [STAThread]
    static int Main(string[] args) {
        if (args.Length != 0) {
            if (args.Length > 2 || args[0] != "--quiet" || (args.Length == 2 && args[1] != "--no-shortcuts")) return 2;
            try { return Install(args.Length == 2, delegate(string state, int percent) {}); }
            catch { return 1; }
        }
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var form = new Installer()) {
            Application.Run(form);
            return form.Completed ? 0 : 1;
        }
    }

    internal static int Install(bool isolated, Action<string,int> progress) {
        string work = Path.Combine(Path.GetTempPath(), "ytd-setup-" + Guid.NewGuid().ToString("N"));
        if (Directory.Exists(work)) throw new IOException("Temporary folder already exists.");
        Directory.CreateDirectory(work);
        try {
            progress("Checking the installer", 5);
            string root = Path.GetFullPath(work) + Path.DirectorySeparatorChar;
            using (var stream = typeof(Setup).Assembly.GetManifestResourceStream("payload.zip"))
            using (var sha = SHA256.Create()) {
                string hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                if (hash != Payload.Hash) throw new InvalidDataException("Incorrect archive hash.");
                stream.Position = 0;
                using (var archive = new ZipArchive(stream, ZipArchiveMode.Read)) {
                    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    int n = 0;
                    foreach (var entry in archive.Entries) {
                        if (!entry.FullName.StartsWith(Payload.Folder + "/", StringComparison.Ordinal))
                            throw new InvalidDataException("Unexpected archive root.");
                        var name = entry.FullName.Substring(Payload.Folder.Length + 1);
                        if (name.Contains(":") || name.Contains("\\") || !seen.Add(name)) throw new InvalidDataException();
                        string dest = Path.GetFullPath(Path.Combine(root, name));
                        if (!dest.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
                        Directory.CreateDirectory(Path.GetDirectoryName(dest));
                        using (Stream contents = entry.Open())
                        using (Stream file = File.Open(dest, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                            contents.CopyTo(file);
                        progress("Preparing the application and media tools", 12 + 55 * (++n) / archive.Entries.Count);
                    }
                }
            }
            progress("Installing for this Windows account", 72);
            string shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            var start = new ProcessStartInfo(shell, "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" +
                Path.Combine(work, "install.ps1") + "\" -Mode Install" + (isolated ? " -SkipShortcuts" : ""));
            start.WorkingDirectory = work;
            start.UseShellExecute = false;
            start.RedirectStandardOutput = true;
            start.CreateNoWindow = true;
            start.WindowStyle = ProcessWindowStyle.Hidden;
            int result;
            using (var child = Process.Start(start)) {
                string output = child.StandardOutput.ReadToEnd();
                child.WaitForExit();
                result = child.ExitCode;
                if (result != 0 && result != 3) {
                    const string marker = "YTD_SETUP_CONFLICT=";
                    foreach (string line in output.Split('\n')) {
                        if (line.StartsWith(marker, StringComparison.Ordinal))
                            throw new SetupConflict(line.Substring(marker.Length).Trim());
                    }
                    throw new IOException("Installation did not complete.");
                }
            }
            progress("Verifying installed files", 95);
            if (!File.Exists(Exe) || !File.Exists(Path.Combine(AppDir, "support", "install.ps1")))
                throw new IOException("Incomplete installation.");
            progress("Ready to use", 100);
            return result;
        } finally {
            try { Directory.Delete(work, true); } catch (IOException) {} catch (UnauthorizedAccessException) {}
        }
    }
}

internal sealed class SetupConflict : IOException {
    internal SetupConflict(string name) : base(name) {}
}

internal sealed class Installer : Form {
    readonly Color text = Color.FromArgb(242,246,249);
    readonly Color muted = Color.FromArgb(180,193,204);
    readonly Color mint = Color.FromArgb(62,228,199);
    readonly Label title, description, state;
    readonly Button primary, secondary;
    readonly ProgressBar bar;
    readonly LinkLabel notice;
    bool running;
    internal bool Completed { get; private set; }

    Label Caption(string value, int x, int y, int width, int height, float size, Color color, bool bold) {
        var item = new Label { Text=value, Location=new Point(x,y), Size=new Size(width,height),
            ForeColor=color, UseMnemonic=false, Font=new Font("Segoe UI",size,bold ? FontStyle.Bold : FontStyle.Regular) };
        Controls.Add(item);
        return item;
    }
    Button ControlButton(string value, int x, int w, bool accent) {
        var item = new Button { Text=value, Location=new Point(x,320), Size=new Size(w,43),
            FlatStyle=FlatStyle.Flat, BackColor=accent ? mint : Color.FromArgb(42,50,62),
            ForeColor=accent ? BackColor : text, Cursor=Cursors.Hand, Font=new Font("Segoe UI",10,FontStyle.Bold) };
        item.FlatAppearance.BorderSize = 0;
        Controls.Add(item);
        return item;
    }
    // Display the same text that will be installed with the English user guide.
    // This never opens a browser, executes Markdown or writes an extracted file.
    internal static string ReadNotice() {
        using (var stream = typeof(Setup).Assembly.GetManifestResourceStream("payload.zip"))
        using (var archive = new ZipArchive(stream, ZipArchiveMode.Read)) {
            var entry = archive.GetEntry(Payload.Folder + "/docs/USER_GUIDE.md");
            if (entry == null || entry.Length > 512 * 1024) throw new InvalidDataException();
            using (var reader = new StreamReader(entry.Open())) {
                string text = reader.ReadToEnd().Replace("\r\n","\n");
                const string heading = "\n## Privacy policy and terms of use\n";
                int start = text.LastIndexOf(heading, StringComparison.Ordinal);
                if (start < 0) throw new InvalidDataException();
                return text.Substring(start + heading.Length).Trim().Replace("### ", "").Replace("\n","\r\n");
            }
        }
    }

    void SetNoticeText() {
        const string terms = "Privacy policy and terms of use";
        string lead = "By clicking " + primary.Text + ", you agree to the ";
        notice.Text=lead+terms+".";
        notice.LinkArea=new LinkArea(lead.Length,terms.Length);
    }

    void ShowNotice() {
        string content;
        try { content = ReadNotice(); }
        catch (IOException) { state.Text="Unable to read the notice. Download the installer again."; return; }
        catch (InvalidDataException) { state.Text="Incomplete installer. Download it again."; return; }
        using (var page = new Form()) {
            page.Text="Privacy policy and terms of use";
            page.StartPosition=FormStartPosition.CenterParent;
            page.ClientSize=new Size(650,495);
            page.MinimumSize=new Size(370,270);
            page.BackColor=BackColor;
            page.Padding=new Padding(18);
            page.ShowInTaskbar=false;
            var body = new TextBox { Multiline=true, ReadOnly=true, ScrollBars=ScrollBars.Vertical,
                Dock=DockStyle.Fill, BackColor=BackColor, ForeColor=text, BorderStyle=BorderStyle.None,
                Font=new Font("Segoe UI",10), Text=content };
            var close = new Button { Text="Close", Dock=DockStyle.Bottom, Height=37, FlatStyle=FlatStyle.Flat,
                ForeColor=BackColor, BackColor=mint, DialogResult=DialogResult.Cancel };
            page.Controls.Add(body);
            page.Controls.Add(close);
            page.CancelButton=close;
            page.ShowDialog(this);
        }
    }

    internal Installer() {
        SuspendLayout();
        AutoScaleDimensions = new SizeF(96,96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(552,391);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        Text = "YouTube Downloader Setup";
        BackColor = Color.FromArgb(16,21,28);
        Icon = Icon.ExtractAssociatedIcon(typeof(Installer).Assembly.Location);
        Controls.Add(new PictureBox { Location=new Point(28,25), Size=new Size(46,46),
            Image=new Bitmap(typeof(Installer).Assembly.GetManifestResourceStream("logo.png")), SizeMode=PictureBoxSizeMode.Zoom });
        Caption("YouTube Downloader",86,22,430,33,16,text,true);
        Caption("VERSION " + Payload.Version + "    /    WINDOWS 64-BIT",88,54,422,24,9,mint,true);
        title = Caption(Setup.Action == "Install" ? "Install for this Windows account" :
                        Setup.Action + " your installation",27,102,500,40,18,text,true);
        description = Caption("Download video, audio and subtitles. All media tools are included.\nYour existing downloads and settings will be kept.",28,150,500,60,10,muted,false);
        state = Caption(Setup.AppDir,28,219,498,39,9,muted,false);
        state.AutoEllipsis = true;
        bar = new ProgressBar { Location=new Point(30,257), Size=new Size(492,6), Visible=false };
        Controls.Add(bar);
        primary = ControlButton(Setup.Action,350,172,true);
        secondary = ControlButton("Cancel",220,118,false);
        notice = new LinkLabel { Location=new Point(28,272), Size=new Size(498,44),
            ForeColor=muted, LinkColor=mint, ActiveLinkColor=text, Font=new Font("Segoe UI",9) };
        SetNoticeText();
        notice.LinkClicked += delegate { ShowNotice(); };
        Controls.Add(notice);
        AcceptButton = primary;
        CancelButton = secondary;
        primary.Click += delegate { BeginInstall(); };
        secondary.Click += delegate { Close(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { e.Cancel = running; };
        ResumeLayout(true);
    }

    void BeginInstall() {
        if (Completed) {
            try {
                Process.Start(new ProcessStartInfo(Setup.Exe) { WorkingDirectory=Setup.AppDir, UseShellExecute=false, CreateNoWindow=true });
                Close();
            } catch { state.Text="Open YouTube Downloader from the Start menu."; }
            return;
        }
        if (running) return;
        running=true;
        notice.Visible=false;
        primary.Enabled=secondary.Enabled=false;
        title.Text="Setting up YouTube Downloader";
        bar.Visible=true;
        var worker = new BackgroundWorker { WorkerReportsProgress=true };
        worker.DoWork += delegate(object sender, DoWorkEventArgs e) {
            e.Result = Setup.Install(false, (msg, pct) => worker.ReportProgress(pct, msg));
        };
        worker.ProgressChanged += delegate(object sender, ProgressChangedEventArgs e) {
            state.Text=(string)e.UserState; bar.Value=e.ProgressPercentage;
        };
        worker.RunWorkerCompleted += delegate(object sender, RunWorkerCompletedEventArgs e) {
            running=false;
            primary.Enabled=secondary.Enabled=true;
            Completed=e.Error==null;
            title.Text=Completed ? "Ready to download" : "Setup could not finish";
            description.Text=Completed ? "Paste a link to get started. No sign-in is required.\nYou can also open the app from the Start menu." :
                "Close the app and any active downloads. Check free disk space\nand folder permissions, then try again.";
            primary.Text=Completed ? "Open app" : "Try again";
            if (!Completed) {
                SetNoticeText();
                notice.Visible=true;
            }
            if (Completed && (int)e.Result == 3)
                description.Text="Installed successfully. Some shortcuts could not be created.\nOpen the app here or use the folder below.";
            secondary.Text="Close";
            state.Text=Completed ? Setup.AppDir : "Check the installer and destination folder.";
            if (e.Error is SetupConflict) {
                title.Text="Existing file kept";
                description.Text="Setup found an existing file it cannot replace safely.\nMove or rename the item below, then try again.";
                state.Text=Path.Combine(Setup.AppDir, e.Error.Message);
            }
            bar.Visible=false;
            worker.Dispose();
        };
        worker.RunWorkerAsync();
    }
}
