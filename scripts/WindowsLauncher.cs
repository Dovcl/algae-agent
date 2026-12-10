// Small optional Windows launcher. Keep this EXE next to compose.yaml and scripts/.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;

[assembly: AssemblyTitle("ALGENT")]
[assembly: AssemblyProduct("ALGENT")]
[assembly: AssemblyDescription("ALGENT launcher")]

class WindowsLauncher
{
    static int Main(string[] args)
    {
        Console.Title = "ALGENT";
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(root, "scripts", "launch.ps1");
        string name = Path.GetFileNameWithoutExtension(Environment.GetCommandLineArgs()[0]);
        string action = name.Equals("STOP", StringComparison.OrdinalIgnoreCase) ? "stop" : "start";
        if (!File.Exists(script)) {
            Console.Error.WriteLine("Extract the entire release ZIP before starting this application.");
            Console.ReadLine();
            return 1;
        }
        try {
            var info = new ProcessStartInfo("powershell.exe", "-NoLogo -NoProfile -ExecutionPolicy Bypass -File \"" + script + "\" " + action);
            info.UseShellExecute = false;
            info.WorkingDirectory = root;
            using (var process = Process.Start(info)) {
                process.WaitForExit();
                int code = process.ExitCode;
                if (code == 3010) {
                    Console.WriteLine("Restart Windows, then run ALGENT.exe again. Press Enter to close.");
                    Console.ReadLine();
                } else if (code != 0) { Console.Error.WriteLine("Launch failed. Press Enter to close."); Console.ReadLine(); }
                return code;
            }
        } catch (Exception error) {
            Console.Error.WriteLine(error.Message);
            Console.ReadLine();
            return 1;
        }
    }
}
