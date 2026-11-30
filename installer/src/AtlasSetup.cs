using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Atlas Setup")]
[assembly: AssemblyDescription("Atlas AI Desktop Application Setup Wizard")]
[assembly: AssemblyCompany("Atlas")]
[assembly: AssemblyProduct("Atlas AI")]
[assembly: AssemblyVersion("2.0.0.0")]
[assembly: AssemblyFileVersion("2.0.0.0")]

namespace AtlasSetup
{
    public class SetupForm : Form
    {
        private CheckBox chkDesktop;
        private CheckBox chkStartMenu;
        private CheckBox chkStartup;
        private CheckBox chkProtocol;
        private ProgressBar progressBar;
        private Label lblStatus;
        private Button btnInstall;
        private Button btnLaunch;
        private Button btnClose;
        private string atlasRoot;
        private bool installedOk = false;

        public SetupForm(string root)
        {
            atlasRoot = root;
            Text = "Atlas AI — Windows Application Setup (v2.0.0)";
            ClientSize = new Size(600, 445);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(19, 21, 26);
            ForeColor = Color.FromArgb(236, 240, 246);
            Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);

            string icoPath = Path.Combine(atlasRoot, @"atlas-dashboard\desktop-app\atlas.ico");
            if (File.Exists(icoPath))
            {
                try { Icon = new Icon(icoPath); } catch { }
            }

            Panel header = new Panel
            {
                Dock = DockStyle.Top,
                Height = 92,
                BackColor = Color.FromArgb(26, 30, 38),
                Padding = new Padding(24, 18, 24, 14)
            };

            int textLeft = 24;
            if (File.Exists(icoPath))
            {
                try
                {
                    PictureBox logoBox = new PictureBox
                    {
                        Size = new Size(56, 56),
                        Location = new Point(22, 18),
                        SizeMode = PictureBoxSizeMode.Zoom,
                        Image = new Icon(icoPath, 64, 64).ToBitmap()
                    };
                    header.Controls.Add(logoBox);
                    textLeft = 92;
                }
                catch { }
            }

            Label title = new Label
            {
                Text = "Atlas AI Desktop v2.0.0",
                Font = new Font("Segoe UI Semibold", 16f, FontStyle.Bold),
                ForeColor = Color.White,
                AutoSize = true,
                Location = new Point(textLeft, 16)
            };
            Label sub = new Label
            {
                Text = "Personal Jarvis OS · Voice Assistant · Top Island Bar · Autonomous PC Operator",
                Font = new Font("Segoe UI", 9.0f),
                ForeColor = Color.FromArgb(160, 172, 190),
                AutoSize = true,
                Location = new Point(textLeft + 2, 52)
            };
            header.Controls.Add(title);
            header.Controls.Add(sub);
            Controls.Add(header);

            Label lblLocation = new Label
            {
                Text = "Application Root:  " + atlasRoot,
                ForeColor = Color.FromArgb(130, 195, 255),
                Font = new Font("Consolas", 9.5f),
                AutoSize = true,
                Location = new Point(28, 110)
            };
            Controls.Add(lblLocation);

            chkDesktop = MakeCheck("Create Desktop Shortcut (Atlas)", 148, true);
            chkStartMenu = MakeCheck("Add to Windows Start Menu (Atlas, PC Operator, Image Studio & Uninstaller)", 182, true);
            chkStartup = MakeCheck("Start Atlas Engine, System Tray & Top Island Bar at Windows Sign-In", 216, true);
            chkProtocol = MakeCheck("Register in Windows Installed Apps (Add/Remove Programs) & atlas:// URL links", 250, true);

            Controls.Add(chkDesktop);
            Controls.Add(chkStartMenu);
            Controls.Add(chkStartup);
            Controls.Add(chkProtocol);

            lblStatus = new Label
            {
                Text = "Ready to install and configure Atlas on Windows.",
                ForeColor = Color.FromArgb(180, 190, 204),
                AutoSize = false,
                Size = new Size(544, 24),
                Location = new Point(28, 300)
            };
            Controls.Add(lblStatus);

            progressBar = new ProgressBar
            {
                Location = new Point(28, 328),
                Size = new Size(544, 20),
                Minimum = 0,
                Maximum = 100,
                Value = 0
            };
            Controls.Add(progressBar);

            btnInstall = MakeButton("Install / Update Atlas", new Point(220, 378), Color.FromArgb(59, 158, 255), Color.White, 170);
            btnInstall.Click += OnInstallClick;

            btnLaunch = MakeButton("Launch Atlas Now", new Point(220, 378), Color.FromArgb(46, 196, 140), Color.FromArgb(12, 18, 15), 170);
            btnLaunch.Visible = false;
            btnLaunch.Click += OnLaunchClick;

            btnClose = MakeButton("Close", new Point(402, 378), Color.FromArgb(44, 49, 60), Color.FromArgb(230, 234, 240), 170);
            btnClose.Click += (s, e) => Close();

            Controls.Add(btnInstall);
            Controls.Add(btnLaunch);
            Controls.Add(btnClose);
        }

        private CheckBox MakeCheck(string text, int y, bool isChecked)
        {
            return new CheckBox
            {
                Text = text,
                Checked = isChecked,
                AutoSize = true,
                Location = new Point(28, y),
                ForeColor = Color.FromArgb(232, 236, 242)
            };
        }

        private Button MakeButton(string text, Point loc, Color bg, Color fg, int width)
        {
            Button b = new Button
            {
                Text = text,
                Location = loc,
                Size = new Size(width, 38),
                FlatStyle = FlatStyle.Flat,
                BackColor = bg,
                ForeColor = fg,
                Font = new Font("Segoe UI Semibold", 9.5f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            b.FlatAppearance.BorderSize = 0;
            return b;
        }

        private void OnInstallClick(object sender, EventArgs e)
        {
            btnInstall.Enabled = false;
            try
            {
                InstallerEngine.RunInstall(
                    atlasRoot,
                    chkDesktop.Checked,
                    chkStartMenu.Checked,
                    chkStartup.Checked,
                    chkProtocol.Checked,
                    (pct, msg) =>
                    {
                        progressBar.Value = Math.Max(0, Math.Min(100, pct));
                        lblStatus.Text = msg;
                        Application.DoEvents();
                    }
                );
                installedOk = true;
                lblStatus.ForeColor = Color.FromArgb(90, 228, 168);
                lblStatus.Text = "Atlas v2.0.0 installed! Available in Start Menu, Desktop & System Tray.";
                btnInstall.Visible = false;
                btnLaunch.Visible = true;
            }
            catch (Exception ex)
            {
                lblStatus.ForeColor = Color.FromArgb(255, 120, 120);
                lblStatus.Text = "Error: " + ex.Message;
                MessageBox.Show("Installation failed:\n" + ex.Message, "Atlas Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                btnInstall.Enabled = true;
            }
        }

        private void OnLaunchClick(object sender, EventArgs e)
        {
            if (!installedOk) return;
            string atlasExe = Path.Combine(atlasRoot, "Atlas.exe");
            if (File.Exists(atlasExe))
            {
                Process.Start(new ProcessStartInfo { FileName = atlasExe, WorkingDirectory = atlasRoot, UseShellExecute = true });
            }
            Close();
        }
    }

    public static class InstallerEngine
    {
        [DllImport("shell32.dll")]
        private static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);

        public static void RefreshShellIcons()
        {
            try { SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero); } catch { }
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = "ie4uinit.exe",
                    Arguments = "-show",
                    CreateNoWindow = true,
                    UseShellExecute = false,
                    WindowStyle = ProcessWindowStyle.Hidden
                });
            }
            catch { }
        }

        public static void CreateShortcut(string shortcutPath, string targetPath, string arguments, string workingDir, string iconPath, string description)
        {
            string dir = Path.GetDirectoryName(shortcutPath);
            if (!Directory.Exists(dir)) Directory.CreateDirectory(dir);
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            dynamic shell = Activator.CreateInstance(shellType);
            dynamic lnk = shell.CreateShortcut(shortcutPath);
            lnk.TargetPath = targetPath;
            lnk.Arguments = arguments ?? "";
            lnk.WorkingDirectory = workingDir;
            if (!string.IsNullOrEmpty(iconPath) && File.Exists(iconPath))
                lnk.IconLocation = iconPath + ",0";
            lnk.Description = description ?? "Atlas AI";
            lnk.Save();
        }

        public static void RunInstall(string root, bool desktop, bool startMenu, bool startup, bool registerApps, Action<int, string> progress)
        {
            progress(10, "Validating Atlas runtime & native Electron shell...");
            string serverPy = Path.Combine(root, @"atlas-core\server.py");
            string srcShellDir = Path.Combine(root, @"atlas-dashboard\desktop-app");
            string dstShellDir = Path.Combine(root, @"atlas-dashboard\app\resources\app");
            string electronExe = Path.Combine(root, @"atlas-dashboard\app\Atlas Dashboard.exe");
            string atlasExe = Path.Combine(root, "Atlas.exe");
            string uninstallExe = Path.Combine(root, @"app\Uninstall-Atlas.exe");
            string icoPath = Path.Combine(srcShellDir, "atlas.ico");

            if (!File.Exists(serverPy))
                throw new FileNotFoundException("Missing backend server.py at " + serverPy);
            if (!File.Exists(electronExe))
                throw new FileNotFoundException("Missing native shell at " + electronExe);

            progress(30, "Syncing latest Electron shell, System Tray & Island resources...");
            if (Directory.Exists(srcShellDir) && Directory.Exists(dstShellDir))
            {
                foreach (string file in Directory.GetFiles(srcShellDir))
                {
                    string name = Path.GetFileName(file);
                    File.Copy(file, Path.Combine(dstShellDir, name), true);
                }
            }

            progress(40, "Initializing portable Obsidian-style Atlas Memory Vault...");
            string vaultRoot = Path.Combine(root, "memory-vault");
            string[] vaultDirs = new string[] {
                vaultRoot,
                Path.Combine(vaultRoot, "Core Notes"),
                Path.Combine(vaultRoot, "Profile"),
                Path.Combine(vaultRoot, "Browser Notes"),
                Path.Combine(vaultRoot, "Chat Memories"),
                Path.Combine(vaultRoot, "Saved Memory"),
                Path.Combine(vaultRoot, "Knowledge"),
                Path.Combine(vaultRoot, "Agents")
            };
            foreach (string vd in vaultDirs)
            {
                if (!Directory.Exists(vd)) Directory.CreateDirectory(vd);
            }
            string welcomeMd = Path.Combine(vaultRoot, "Core Notes", "Welcome to Atlas Vault.md");
            if (!File.Exists(welcomeMd))
            {
                File.WriteAllText(welcomeMd,
                    "---\ntitle: Welcome to Atlas Vault\ntags: [atlas, memory, guide]\n---\n" +
                    "# Welcome to Atlas Vault\n\n" +
                    "This is Atlas's built-in Obsidian-style portable memory vault inside `" + vaultRoot + "`.\n" +
                    "- Connect notes with `[[WikiLinks]]` and `#tags`.\n" +
                    "- All chats, browser saves, and model training notes sync here automatically.\n");
            }

            progress(45, "Preserving portable offline Whisper, trained Atlas Cloned Voice & Voice Profile...");
            string whisperDir = Path.Combine(root, @"models\whisper");
            string voiceProfDir = Path.Combine(root, @"models\voice-profile\samples");
            string atlasVoiceDataDir = Path.Combine(root, @"models\atlas-voice\data");
            string atlasVoiceClipsDir = Path.Combine(root, @"models\atlas-voice\clips");
            if (!Directory.Exists(whisperDir)) Directory.CreateDirectory(whisperDir);
            if (!Directory.Exists(voiceProfDir)) Directory.CreateDirectory(voiceProfDir);
            if (!Directory.Exists(atlasVoiceDataDir)) Directory.CreateDirectory(atlasVoiceDataDir);
            if (!Directory.Exists(atlasVoiceClipsDir)) Directory.CreateDirectory(atlasVoiceClipsDir);

            string targetLauncher = File.Exists(atlasExe) ? atlasExe : electronExe;

            if (desktop)
            {
                progress(50, "Creating Desktop shortcut...");
                string desktopLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Atlas.lnk");
                CreateShortcut(desktopLnk, targetLauncher, "", root, icoPath, "Open Atlas AI Workspace & PC Operator");
            }

            if (startMenu)
            {
                progress(68, "Creating Windows Start Menu entries...");
                string smDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Atlas");
                Directory.CreateDirectory(smDir);
                CreateShortcut(Path.Combine(smDir, "Atlas.lnk"), targetLauncher, "", root, icoPath, "Open Atlas AI Workspace");
                CreateShortcut(Path.Combine(smDir, "Atlas PC Operator.lnk"), targetLauncher, "--atlas-view=screen", root, icoPath, "Open Atlas Autonomous PC Operator & Live Screen");
                CreateShortcut(Path.Combine(smDir, "Atlas Image Studio.lnk"), targetLauncher, "--atlas-view=studio", root, icoPath, "Open Local Qwen Image Studio");
                if (File.Exists(uninstallExe))
                {
                    CreateShortcut(Path.Combine(smDir, "Uninstall Atlas.lnk"), uninstallExe, "", root, icoPath, "Uninstall Atlas Desktop Integration");
                }
            }

            string startupLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup), "Atlas.lnk");
            if (startup)
            {
                progress(82, "Configuring Windows Sign-In startup (Tray + Top Island Bar)...");
                CreateShortcut(startupLnk, targetLauncher, "--startup", root, icoPath, "Start Atlas Backend, System Tray & Island Bar on Sign-In");
            }
            else if (File.Exists(startupLnk))
            {
                File.Delete(startupLnk);
            }

            if (registerApps)
            {
                progress(92, "Registering in Windows Installed Apps & atlas:// protocol...");
                using (RegistryKey uKey = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\Atlas"))
                {
                    uKey.SetValue("DisplayName", "Atlas AI");
                    uKey.SetValue("DisplayVersion", "2.0.0");
                    uKey.SetValue("Publisher", "Atlas");
                    uKey.SetValue("DisplayIcon", icoPath);
                    uKey.SetValue("InstallLocation", root);
                    uKey.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
                    uKey.SetValue("UninstallString", "\"" + uninstallExe + "\"");
                    uKey.SetValue("QuietUninstallString", "\"" + uninstallExe + "\" --silent");
                    uKey.SetValue("ModifyPath", "\"" + Path.Combine(root, "Atlas-Setup.exe") + "\"");
                    uKey.SetValue("NoRepair", 0, RegistryValueKind.DWord);
                    uKey.SetValue("EstimatedSize", 245000, RegistryValueKind.DWord);
                }

                using (RegistryKey pKey = Registry.CurrentUser.CreateSubKey(@"Software\Classes\atlas"))
                {
                    pKey.SetValue("", "URL:Atlas AI Protocol");
                    pKey.SetValue("URL Protocol", "");
                    using (RegistryKey iconKey = pKey.CreateSubKey("DefaultIcon"))
                    {
                        iconKey.SetValue("", "\"" + icoPath + "\",0");
                    }
                    using (RegistryKey cmdKey = pKey.CreateSubKey(@"shell\open\command"))
                    {
                        cmdKey.SetValue("", "\"" + targetLauncher + "\" \"%1\"");
                    }
                }
            }

            RefreshShellIcons();
            progress(100, "Installation complete.");
        }
    }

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

        [STAThread]
        static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string root = ResolveRoot();
            bool silent = false;
            bool launchAfter = false;

            foreach (string a in args)
            {
                if (string.Equals(a, "--silent", StringComparison.OrdinalIgnoreCase) || string.Equals(a, "/S", StringComparison.OrdinalIgnoreCase))
                    silent = true;
                if (string.Equals(a, "--launch", StringComparison.OrdinalIgnoreCase))
                    launchAfter = true;
            }

            if (silent)
            {
                try
                {
                    InstallerEngine.RunInstall(root, true, true, true, true, (p, m) => { });
                    if (launchAfter)
                    {
                        string atlasExe = Path.Combine(root, "Atlas.exe");
                        if (File.Exists(atlasExe))
                            Process.Start(new ProcessStartInfo { FileName = atlasExe, WorkingDirectory = root, UseShellExecute = false });
                    }
                    return 0;
                }
                catch
                {
                    return 1;
                }
            }

            Application.Run(new SetupForm(root));
            return 0;
        }
    }
}
