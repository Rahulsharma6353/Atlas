using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Atlas")]
[assembly: AssemblyDescription("Atlas Personal AI Desktop OS & Autonomous PC Operator")]
[assembly: AssemblyCompany("Atlas")]
[assembly: AssemblyProduct("Atlas")]
[assembly: AssemblyVersion("2.0.0.0")]
[assembly: AssemblyFileVersion("2.0.0.0")]

namespace AtlasDesktop
{
    static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        private static string ResolveRoot()
        {
            string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string[] candidates = new string[]
            {
                exeDir,
                Path.GetFullPath(Path.Combine(exeDir, "..")),
                @"D:\Atlas"
            };
            foreach (string c in candidates)
            {
                if (File.Exists(Path.Combine(c, @"atlas-core\server.py")))
                    return c;
            }
            return @"D:\Atlas";
        }

        private static string ResolvePythonw(string root)
        {
            string[] candidates = new string[]
            {
                @"C:\Program Files\Python313\pythonw.exe",
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python\Python313\pythonw.exe"),
                Path.Combine(root, @"voice-live\.venv\Scripts\pythonw.exe")
            };
            foreach (string p in candidates)
            {
                if (File.Exists(p)) return p;
            }
            return "pythonw.exe";
        }

        private static bool IsBackendHealthy()
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:9120/api/health");
                req.Proxy = null;
                req.Timeout = 1500;
                req.ReadWriteTimeout = 1500;
                req.AllowAutoRedirect = false;
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    return resp.StatusCode == HttpStatusCode.OK;
                }
            }
            catch
            {
                return false;
            }
        }

        [STAThread]
        static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            string root = ResolveRoot();
            bool isStartup = false;
            string viewArg = "";

            foreach (string a in args)
            {
                if (string.Equals(a, "--startup", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(a, "--atlas-hidden", StringComparison.OrdinalIgnoreCase))
                {
                    isStartup = true;
                }
                else if (a.StartsWith("--atlas-view=", StringComparison.OrdinalIgnoreCase) ||
                         a.StartsWith("atlas://", StringComparison.OrdinalIgnoreCase))
                {
                    viewArg = a;
                }
                else if (a.StartsWith("--view=", StringComparison.OrdinalIgnoreCase))
                {
                    viewArg = "--atlas-view=" + a.Substring("--view=".Length);
                }
            }

            try
            {
                if (!IsBackendHealthy())
                {
                    string pyw = ResolvePythonw(root);
                    string serverPy = Path.Combine(root, @"atlas-core\server.py");
                    if (File.Exists(serverPy))
                    {
                        ProcessStartInfo psi = new ProcessStartInfo
                        {
                            FileName = pyw,
                            Arguments = "\"" + serverPy + "\"",
                            WorkingDirectory = Path.GetDirectoryName(serverPy),
                            UseShellExecute = false,
                            CreateNoWindow = true,
                            WindowStyle = ProcessWindowStyle.Hidden
                        };
                        Process.Start(psi);
                        for (int i = 0; i < 45; i++)
                        {
                            Thread.Sleep(300);
                            if (IsBackendHealthy()) break;
                        }
                    }
                }

                string electronExe = Path.Combine(root, @"atlas-dashboard\app\Atlas Dashboard.exe");
                if (!File.Exists(electronExe))
                {
                    if (!isStartup)
                    {
                        MessageBox.Show(
                            "Atlas native shell was not found at:\n" + electronExe + "\n\nRun Atlas-Setup.exe to repair the installation.",
                            "Atlas",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error
                        );
                    }
                    return 1;
                }

                string launchArgs = isStartup ? "--atlas-hidden" : viewArg;
                ProcessStartInfo uiPsi = new ProcessStartInfo
                {
                    FileName = electronExe,
                    Arguments = launchArgs,
                    WorkingDirectory = Path.GetDirectoryName(electronExe),
                    UseShellExecute = false
                };
                Process.Start(uiPsi);
                return 0;
            }
            catch (Exception ex)
            {
                if (!isStartup)
                {
                    MessageBox.Show("Atlas could not start:\n" + ex.Message, "Atlas", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                return 1;
            }
        }
    }
}
