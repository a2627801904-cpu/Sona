using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

namespace SonaLauncher
{
    internal static class Program
    {
        private const uint GENERIC_READ = 0x80000000;
        private const uint FILE_APPEND_DATA = 0x0004;
        private const uint FILE_SHARE_READ = 0x00000001;
        private const uint FILE_SHARE_WRITE = 0x00000002;
        private const uint OPEN_EXISTING = 3;
        private const uint OPEN_ALWAYS = 4;
        private const uint FILE_ATTRIBUTE_NORMAL = 0x00000080;

        private const uint CREATE_NO_WINDOW = 0x08000000;
        private const int STARTF_USESTDHANDLES = 0x00000100;
        private const uint WAIT_OBJECT_0 = 0x00000000;
        private const uint WAIT_TIMEOUT = 0x00000102;
        private static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);

        [StructLayout(LayoutKind.Sequential)]
        private struct SECURITY_ATTRIBUTES
        {
            public int nLength;
            public IntPtr lpSecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)]
            public bool bInheritHandle;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct STARTUPINFO
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX;
            public int dwY;
            public int dwXSize;
            public int dwYSize;
            public int dwXCountChars;
            public int dwYCountChars;
            public int dwFillAttribute;
            public int dwFlags;
            public short wShowWindow;
            public short cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct PROCESS_INFORMATION
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public int dwProcessId;
            public int dwThreadId;
        }

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern IntPtr CreateFileW(
            string lpFileName,
            uint dwDesiredAccess,
            uint dwShareMode,
            ref SECURITY_ATTRIBUTES lpSecurityAttributes,
            uint dwCreationDisposition,
            uint dwFlagsAndAttributes,
            IntPtr hTemplateFile);

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CreateProcessW(
            string lpApplicationName,
            StringBuilder lpCommandLine,
            IntPtr lpProcessAttributes,
            IntPtr lpThreadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool bInheritHandles,
            uint dwCreationFlags,
            IntPtr lpEnvironment,
            string lpCurrentDirectory,
            ref STARTUPINFO lpStartupInfo,
            out PROCESS_INFORMATION lpProcessInformation);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint WaitForSingleObject(IntPtr hHandle, uint dwMilliseconds);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CloseHandle(IntPtr hObject);

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg))
                return "\"\"";
            bool needsQuotes = false;
            for (int i = 0; i < arg.Length; i++)
            {
                char c = arg[i];
                if (c == ' ' || c == '\t' || c == '\n' || c == '\v' || c == '"')
                {
                    needsQuotes = true;
                    break;
                }
            }
            if (!needsQuotes)
                return arg;

            var sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            for (int i = 0; i < arg.Length; i++)
            {
                char c = arg[i];
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(c);
                }
            }
            if (backslashes > 0)
                sb.Append('\\', backslashes * 2);
            sb.Append('"');
            return sb.ToString();
        }

        private static string ReadTail(string logPath, int maxLines)
        {
            if (!File.Exists(logPath))
                return string.Empty;
            try
            {
                var lines = new List<string>();
                using (var fs = new FileStream(logPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (var sr = new StreamReader(fs, Encoding.UTF8, true))
                {
                    string line;
                    while ((line = sr.ReadLine()) != null)
                    {
                        if (!string.IsNullOrWhiteSpace(line))
                            lines.Add(line);
                    }
                }
                int start = Math.Max(0, lines.Count - maxLines);
                var tail = new StringBuilder();
                for (int i = start; i < lines.Count; i++)
                {
                    tail.AppendLine(lines[i]);
                }
                return tail.ToString().Trim();
            }
            catch
            {
                return string.Empty;
            }
        }

        [STAThread]
        public static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string pyExe = Path.Combine(baseDir, ".venv", "Scripts", "python.exe");
            if (!File.Exists(pyExe))
            {
                MessageBox.Show(
                    "未找到独立运行环境 .venv，请先运行 install.exe 或 install.bat 完成安装。",
                    "声映 Sona",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning);
                return 1;
            }

            string cfgPath = Path.Combine(baseDir, "config.yaml");
            string cfgExample = Path.Combine(baseDir, "config.example.yaml");
            if (!File.Exists(cfgPath) && File.Exists(cfgExample))
            {
                try { File.Copy(cfgExample, cfgPath, false); } catch { }
            }

            string logDir = Path.Combine(baseDir, "logs");
            string logPath = Path.Combine(logDir, "app.log");
            try
            {
                Directory.CreateDirectory(logDir);
                string header = string.Format(
                    "{0}===== 声映 Sona session {1} ====={0}",
                    Environment.NewLine,
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"));
                File.AppendAllText(logPath, header, new UTF8Encoding(false));
            }
            catch
            {
            }

            Environment.SetEnvironmentVariable("PYTHONUTF8", "1");
            Environment.SetEnvironmentVariable("PYTHONIOENCODING", "utf-8");

            var sa = new SECURITY_ATTRIBUTES
            {
                nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES)),
                lpSecurityDescriptor = IntPtr.Zero,
                bInheritHandle = true
            };

            IntPtr hLog = CreateFileW(
                logPath,
                FILE_APPEND_DATA,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                ref sa,
                OPEN_ALWAYS,
                FILE_ATTRIBUTE_NORMAL,
                IntPtr.Zero);

            IntPtr hNul = CreateFileW(
                "NUL",
                GENERIC_READ,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                ref sa,
                OPEN_EXISTING,
                FILE_ATTRIBUTE_NORMAL,
                IntPtr.Zero);

            var cmdLine = new StringBuilder();
            cmdLine.Append(QuoteArg(pyExe));
            cmdLine.Append(" -m app.main");
            if (args != null)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    cmdLine.Append(' ');
                    cmdLine.Append(QuoteArg(args[i]));
                }
            }

            bool hasValidHandles = hLog != INVALID_HANDLE_VALUE && hLog != IntPtr.Zero
                && hNul != INVALID_HANDLE_VALUE && hNul != IntPtr.Zero;

            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            if (hasValidHandles)
            {
                si.dwFlags = STARTF_USESTDHANDLES;
                si.hStdInput = hNul;
                si.hStdOutput = hLog;
                si.hStdError = hLog;
            }

            PROCESS_INFORMATION pi;
            bool started = CreateProcessW(
                pyExe,
                cmdLine,
                IntPtr.Zero,
                IntPtr.Zero,
                hasValidHandles,
                CREATE_NO_WINDOW,
                IntPtr.Zero,
                baseDir,
                ref si,
                out pi);

            if (hLog != INVALID_HANDLE_VALUE && hLog != IntPtr.Zero)
                CloseHandle(hLog);
            if (hNul != INVALID_HANDLE_VALUE && hNul != IntPtr.Zero)
                CloseHandle(hNul);

            if (!started)
            {
                int err = Marshal.GetLastWin32Error();
                MessageBox.Show(
                    string.Format("无法启动 声映 Sona 主程序（Win32 错误 {0}）。\n请确认已通过 install.exe / install.bat 完成环境配置。", err),
                    "声映 Sona",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return 1;
            }

            if (pi.hThread != IntPtr.Zero)
                CloseHandle(pi.hThread);

            uint waitRes = WaitForSingleObject(pi.hProcess, 4500);
            if (waitRes == WAIT_TIMEOUT)
            {
                CloseHandle(pi.hProcess);
                return 0;
            }

            uint exitCode = 1;
            if (waitRes == WAIT_OBJECT_0)
            {
                GetExitCodeProcess(pi.hProcess, out exitCode);
            }
            CloseHandle(pi.hProcess);

            if (exitCode == 0)
                return 0;

            string tail = ReadTail(logPath, 18);
            string msg = string.Format(
                "声映 Sona 启动异常退出（退出码 {0}）。\n\n日志文件：{1}",
                exitCode,
                logPath);
            if (!string.IsNullOrEmpty(tail))
                msg += "\n\n最近日志：\n" + tail;

            MessageBox.Show(msg, "声映 Sona", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return (int)exitCode;
        }
    }
}
