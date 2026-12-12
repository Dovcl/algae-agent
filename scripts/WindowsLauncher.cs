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
            Console.Error.WriteLine("배포 ZIP 전체를 먼저 압축 해제한 뒤 다시 실행하세요.");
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
                    Console.WriteLine("Windows를 다시 시작하고 ALGENT.exe를 실행하세요. Enter를 누르면 닫힙니다.");
                    Console.ReadLine();
                } else if (code != 0) { Console.Error.WriteLine("실행에 실패했습니다. 위의 원인과 조치 방법을 확인하세요. Enter를 누르면 닫힙니다."); Console.ReadLine(); }
                return code;
            }
        } catch (Exception error) {
            Console.Error.WriteLine(error.Message);
            Console.ReadLine();
            return 1;
        }
    }
}
