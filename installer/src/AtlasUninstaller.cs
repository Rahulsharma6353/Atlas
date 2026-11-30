using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Atlas Uninstaller")]
[assembly: AssemblyDescription("Uninstall Atlas Desktop Shortcuts & System Integration")]
[assembly: AssemblyCompany("Atlas")]
[assembly: AssemblyProduct("Atlas")]
[assembly: AssemblyVersion("2.0.0.0")]

namespace AtlasUninstaller
{
    static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        public static void PerformUninstall()
        {
            // 1. Stop Atlas UI shell cleanly (leave user files/vault untouched)
            foreach (Process p in Process.GetProcessesByName("Atlas Dashboard"))
            {
                try { p.Kill(); } catch { }
            }

            // 2. Remove Desktop shortcut
            string desktopLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Atlas.lnk");
            if (File.Exists(desktopLnk)) File.Delete(desktopLnk);

            // 3. Remove Start Menu folder
            string startMenuDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Atlas");
            if (Directory.Exists(startMenuDir)) Directory.Delete(startMenuDir, true);
            string legacyStartLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Atlas.lnk");
            if (File.Exists(legacyStartLnk)) File.Delete(legacyStartLnk);

            // 4. Remove Windows Startup shortcut
            string startupLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup), "Atlas.lnk");
            if (File.Exists(startupLnk)) File.Delete(startupLnk);

            // 5. Remove custom atlas:// URL protocol & Uninstall registry entry
            Registry.CurrentUser.DeleteSubKeyTree(@"Software\Classes\atlas", false);
            Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\Atlas", false);
        }

        [STAThread]
        static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            foreach (string a in args)
            {
                if (string.Equals(a, "--silent", StringComparison.OrdinalIgnoreCase))
                {
                    PerformUninstall();
                    return 0;
                }
            }

            DialogResult ans = MessageBox.Show(
                "Remove Atlas Desktop integration (Desktop shortcut, Start Menu folder, Windows Sign-In auto-start, and Installed Apps registration)?\n\n" +
                "Note: Your local D:\\Atlas codebase, Obsidian Vault, and saved memories will NOT be deleted.",
                "Uninstall Atlas AI",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Question
            );
            if (ans == DialogResult.Yes)
            {
                try
                {
                    PerformUninstall();
                    MessageBox.Show("Atlas desktop shortcuts and system registration have been cleanly removed.\n\nYou can re-install anytime by running Atlas-Setup.exe.", "Atlas Uninstalled", MessageBoxButtons.OK, MessageBoxIcon.Information);
                }
                catch (Exception ex)
                {
                    MessageBox.Show("Uninstall encountered an error:\n" + ex.Message, "Atlas Uninstall", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
            }
            return 0;
        }
    }
}
