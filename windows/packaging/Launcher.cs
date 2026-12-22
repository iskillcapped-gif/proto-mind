using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using System.Reflection;
using System.Text;
using System.Threading;

[assembly: AssemblyTitle("Proto-Mind")]
[assembly: AssemblyCompany("VIRENCORE")]
[assembly: AssemblyDescription("Proto-Mind desktop workspace")]
[assembly: AssemblyVersion("0.91.6.0")]

static class Launcher {
    static string Quote(string input) {
        StringBuilder s = new StringBuilder("\"");
        int slashes = 0;
        foreach (var c in input) {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') s.Append('\\',slashes+1);
            s.Append('\\',slashes).Append(c);
            slashes = 0;
        }
        return s.Append('\\',slashes*2).Append('"').ToString();
    }

    [STAThread]
    static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string exe = Path.Combine(root,"runtime","pythonw.exe");
        var start = new ProcessStartInfo(exe) {
            WorkingDirectory = root, UseShellExecute = false,
            Arguments = "-X utf8 -B -m windows",
        };
        foreach (string arg in args) start.Arguments += " " + Quote(arg);
        foreach (string key in new [] { "PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH",
            "QTWEBENGINEPROCESS_PATH", "QTWEBENGINE_CHROMIUM_FLAGS", "QTWEBENGINE_DISABLE_SANDBOX", "QML_IMPORT_PATH" })
            start.EnvironmentVariables.Remove(key);
        try {
            // Presence, not ownership, interlocks setup and uninstall with all
            // the open profiles. A separate QLockFile protects each writer.
            using (var active = new Mutex(false, @"Local\VIRENCORE.ProtoMind.Desktop.Active"))
            using (var p = Process.Start(start)) {
                p.WaitForExit();
                if (p.ExitCode != 0 && args.Length == 0)
                    MessageBox.Show("Proto-Mind closed unexpectedly. Try reopening the app or reinstalling this version. Your workspace is stored separately.", "Proto-Mind");
                return p.ExitCode;
            }
        } catch {
            if (args.Length == 0) MessageBox.Show("Cannot start Proto-Mind. Reinstall this version and try again.", "Proto-Mind");
            return 1;
        }
    }
}
