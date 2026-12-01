using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Microsoft.Win32;

namespace Cachalot.Module.Backend
{
    /// <summary>
    /// Finds a python.exe the user already has that can run the backend as is (Python 3.10+ with websockets and
    /// yt-dlp installed). Anything else is left alone and the module uses its own <see cref="PrivateRuntime"/>.
    /// <para>
    /// Only real python.exe files are ever run: never py.exe nor the WindowsApps aliases (Microsoft Store stub,
    /// Python install manager), which can open the Store or wait on a console prompt forever.
    /// </para>
    /// </summary>
    internal static class PythonLocator
    {
        private static readonly TimeSpan ProbeTimeout = TimeSpan.FromSeconds(20);

        internal const string ReadyCheck =
            "-B -c \"import sys; assert sys.version_info >= (3, 10); import websockets, yt_dlp\"";

        /// <summary>Full path of a ready python.exe, or null.</summary>
        public static string FindReady(Action<string> log = null)
        {
            foreach (string candidate in Candidates())
            {
                ProcessRunner.Result probe = ProcessRunner.Run(candidate, ReadyCheck, ProbeTimeout);
                log?.Invoke($"python candidate {candidate}: {(probe.Ok ? "ready" : probe.TimedOut ? "timed out" : "not ready")}");
                if (probe.Ok)
                {
                    return candidate;
                }
            }
            return null;
        }

        /// <summary>Distinct, existing python.exe paths: registry (PEP 514), usual install folders, then PATH.</summary>
        internal static IEnumerable<string> Candidates()
        {
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string path in Registered().Concat(UsualFolders()).Concat(OnPath()))
            {
                string full;
                try
                {
                    full = Path.GetFullPath(path);
                }
                catch (Exception error) when (error is ArgumentException || error is NotSupportedException || error is PathTooLongException)
                {
                    continue;
                }
                if (IsAlias(full) || !File.Exists(full) || !seen.Add(full))
                {
                    continue;
                }
                yield return full;
            }
        }

        internal static bool IsAlias(string path) =>
            path.IndexOf(@"\WindowsApps\", StringComparison.OrdinalIgnoreCase) >= 0;

        private static IEnumerable<string> Registered()
        {
            var found = new List<string>();
            var roots = new[]
            {
                Tuple.Create(RegistryHive.CurrentUser, RegistryView.Default),
                Tuple.Create(RegistryHive.LocalMachine, RegistryView.Registry64),
                Tuple.Create(RegistryHive.LocalMachine, RegistryView.Registry32),
            };
            foreach (Tuple<RegistryHive, RegistryView> root in roots)
            {
                try
                {
                    using (RegistryKey hive = RegistryKey.OpenBaseKey(root.Item1, root.Item2))
                    using (RegistryKey companies = hive.OpenSubKey(@"Software\Python"))
                    {
                        if (companies == null)
                        {
                            continue;
                        }
                        foreach (string company in companies.GetSubKeyNames())
                        {
                            using (RegistryKey tags = companies.OpenSubKey(company))
                            {
                                if (tags == null)
                                {
                                    continue;
                                }
                                // Newest first, so a ready 3.13 wins over an old 3.10.
                                foreach (string tag in tags.GetSubKeyNames().OrderByDescending(VersionOf))
                                {
                                    using (RegistryKey install = tags.OpenSubKey(tag + @"\InstallPath"))
                                    {
                                        if (install == null)
                                        {
                                            continue;
                                        }
                                        string exe = install.GetValue("ExecutablePath") as string;
                                        string dir = install.GetValue(null) as string;
                                        if (!string.IsNullOrWhiteSpace(exe))
                                        {
                                            found.Add(exe);
                                        }
                                        else if (!string.IsNullOrWhiteSpace(dir))
                                        {
                                            found.Add(Path.Combine(dir, "python.exe"));
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                catch (Exception error) when (error is System.Security.SecurityException || error is UnauthorizedAccessException || error is IOException)
                {
                }
            }
            return found;
        }

        private static IEnumerable<string> UsualFolders()
        {
            var bases = new[]
            {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Python"),
                Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            };
            var found = new List<string>();
            foreach (string folder in bases.Where(b => !string.IsNullOrEmpty(b) && Directory.Exists(b)))
            {
                try
                {
                    found.AddRange(Directory.GetDirectories(folder)
                        .Where(d => Path.GetFileName(d).StartsWith("Python3", StringComparison.OrdinalIgnoreCase)
                                    || Path.GetFileName(d).StartsWith("pythoncore-3", StringComparison.OrdinalIgnoreCase))
                        .OrderByDescending(d => VersionOf(Path.GetFileName(d)))
                        .Select(d => Path.Combine(d, "python.exe")));
                }
                catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
                {
                }
            }
            return found;
        }

        /// <summary>PATH of this process plus the one in the registry: the host may predate a Python install.</summary>
        private static IEnumerable<string> OnPath()
        {
            string paths = string.Join(";",
                Environment.GetEnvironmentVariable("PATH") ?? string.Empty,
                Environment.GetEnvironmentVariable("PATH", EnvironmentVariableTarget.User) ?? string.Empty,
                Environment.GetEnvironmentVariable("PATH", EnvironmentVariableTarget.Machine) ?? string.Empty);
            foreach (string directory in paths.Split(';'))
            {
                string trimmed = Environment.ExpandEnvironmentVariables(directory.Trim().Trim('"'));
                if (trimmed.Length == 0)
                {
                    continue;
                }
                string candidate;
                try
                {
                    candidate = Path.Combine(trimmed, "python.exe");
                }
                catch (ArgumentException)
                {
                    continue;
                }
                yield return candidate;
            }
        }

        /// <summary>"3.13-64", "Python313", "pythoncore-3.14-64" → a sortable number (313, 314); 0 when unknown.</summary>
        internal static int VersionOf(string name)
        {
            string digits = new string((name ?? string.Empty).SkipWhile(c => !char.IsDigit(c)).TakeWhile(c => char.IsDigit(c) || c == '.').ToArray());
            string[] parts = digits.Split(new[] { '.' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length >= 2 && int.TryParse(parts[0], out int major) && int.TryParse(parts[1], out int minor))
            {
                return major * 100 + minor;
            }
            if (parts.Length == 1 && parts[0].Length >= 2 && int.TryParse(parts[0].Substring(0, 1), out major)
                && int.TryParse(parts[0].Substring(1), out minor))
            {
                return major * 100 + minor;
            }
            return 0;
        }
    }
}
