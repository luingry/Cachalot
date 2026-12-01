using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using SwissTechKnife.Sdk;

namespace Cachalot.Module.Diagnostics
{
    /// <summary>
    /// Everything the module did in the last <see cref="Window"/> (its log, the backend's and pip's output, state
    /// changes, notifications), kept in memory and mirrored to <c>diagnostics\recent.log</c> every few seconds so
    /// it survives a crash. The previous session's file is kept as <c>recent.previous.log</c>.
    /// <see cref="Export"/> writes it all, with the backend logs, into one file the user can send.
    /// </summary>
    internal sealed class RecentLog : IModuleLog, IDisposable
    {
        internal static readonly TimeSpan Window = TimeSpan.FromMinutes(5);
        private const int MaxEntries = 20000;
        private static readonly TimeSpan FlushEvery = TimeSpan.FromSeconds(5);

        private readonly IModuleLog _inner;
        private readonly string _directory;
        private readonly string _file;
        private readonly LinkedList<Entry> _entries = new LinkedList<Entry>();
        private readonly Func<DateTime> _now;
        private readonly Timer _timer;
        private bool _dirty;
        private bool _disposed;

        private struct Entry
        {
            public DateTime Time;
            public string Line;
        }

        public RecentLog(IModuleLog inner, string dataDirectory, Func<DateTime> now = null, bool autoFlush = true)
        {
            _inner = inner;
            _now = now ?? (() => DateTime.Now);
            _directory = Path.Combine(dataDirectory, "diagnostics");
            _file = Path.Combine(_directory, "recent.log");
            try
            {
                Directory.CreateDirectory(_directory);
                if (File.Exists(_file))
                {
                    File.Copy(_file, PreviousFile, true);
                    File.Delete(_file);
                }
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
            {
            }
            if (autoFlush)
            {
                _timer = new Timer(_ => Flush(), null, FlushEvery, FlushEvery);
            }
        }

        public string PreviousFile => Path.Combine(_directory, "recent.previous.log");

        public void Info(string message)
        {
            _inner?.Info(message);
            Record("info", message);
        }

        public void Warn(string message)
        {
            _inner?.Warn(message);
            Record("warn", message);
        }

        public void Error(string message, Exception exception)
        {
            _inner?.Error(message, exception);
            Record("error", exception == null ? message : message + " " + exception);
        }

        /// <summary>Only to the diagnostics log (not the host's): backend output, state changes, notifications.</summary>
        public void Record(string source, string text)
        {
            if (text == null)
            {
                return;
            }
            DateTime now = _now();
            string stamp = now.ToString("HH:mm:ss.fff");
            lock (_entries)
            {
                foreach (string line in text.Split(new[] { "\r\n", "\n" }, StringSplitOptions.None))
                {
                    _entries.AddLast(new Entry { Time = now, Line = $"{stamp} [{source}] {line}" });
                }
                PruneLocked(now);
                _dirty = true;
            }
        }

        /// <summary>The lines still inside the window, oldest first.</summary>
        public List<string> Snapshot()
        {
            lock (_entries)
            {
                PruneLocked(_now());
                return _entries.Select(e => e.Line).ToList();
            }
        }

        public void Flush()
        {
            List<string> lines;
            lock (_entries)
            {
                if (!_dirty || _disposed)
                {
                    return;
                }
                _dirty = false;
                PruneLocked(_now());
                lines = _entries.Select(e => e.Line).ToList();
            }
            try
            {
                string temp = _file + ".tmp";
                File.WriteAllLines(temp, lines, new UTF8Encoding(false));
                if (File.Exists(_file))
                {
                    File.Delete(_file);
                }
                File.Move(temp, _file);
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
            {
                lock (_entries) _dirty = true; // next tick tries again
            }
        }

        /// <summary>
        /// One text file: <paramref name="header"/> (environment), the last minutes, the previous session's last
        /// minutes, and the tail of the backend logs found in <paramref name="dataDirectory"/>.
        /// </summary>
        public void Export(string path, string header, string dataDirectory)
        {
            var text = new StringBuilder();
            text.AppendLine("Cachalot · diagnóstico · " + _now().ToString("yyyy-MM-dd HH:mm:ss zzz"));
            text.AppendLine(header?.TrimEnd());
            text.AppendLine();
            text.AppendLine($"=== Últimos {Window.TotalMinutes:0} minutos ===");
            foreach (string line in Snapshot())
            {
                text.AppendLine(line);
            }
            AppendFile(text, "Sessão anterior (últimos minutos antes de fechar)", PreviousFile, int.MaxValue);
            AppendFile(text, "backend.log (fim)", Path.Combine(dataDirectory, "backend.log"), 300);
            AppendFile(text, "backend.previous.log (fim)", Path.Combine(dataDirectory, "backend.previous.log"), 150);
            File.WriteAllText(path, text.ToString(), new UTF8Encoding(false));
        }

        public void Dispose()
        {
            _timer?.Dispose();
            Flush();
            lock (_entries) _disposed = true;
        }

        private void PruneLocked(DateTime now)
        {
            DateTime oldest = now - Window;
            while (_entries.Count > 0 && (_entries.First.Value.Time < oldest || _entries.Count > MaxEntries))
            {
                _entries.RemoveFirst();
            }
        }

        private static void AppendFile(StringBuilder text, string title, string path, int lastLines)
        {
            text.AppendLine();
            text.AppendLine("=== " + title + " ===");
            try
            {
                if (!File.Exists(path))
                {
                    text.AppendLine("(não existe)");
                    return;
                }
                // FileShare.ReadWrite: the backend may be writing backend.log right now.
                string[] lines;
                using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var reader = new StreamReader(stream, Encoding.UTF8))
                {
                    lines = reader.ReadToEnd().Split(new[] { "\r\n", "\n" }, StringSplitOptions.None);
                }
                foreach (string line in lines.Skip(Math.Max(0, lines.Length - lastLines)))
                {
                    text.AppendLine(line);
                }
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
            {
                text.AppendLine("(não deu para ler: " + error.Message + ")");
            }
        }
    }

    /// <summary>The host's context with the log routed through <see cref="RecentLog"/> and notifications recorded.</summary>
    internal sealed class DiagnosticContext : IModuleContext
    {
        private readonly IModuleContext _inner;
        private readonly RecentLog _log;

        public DiagnosticContext(IModuleContext inner, RecentLog log)
        {
            _inner = inner;
            _log = log;
        }

        public string ModuleId => _inner.ModuleId;
        public Version ModuleVersion => _inner.ModuleVersion;
        public Version HostVersion => _inner.HostVersion;
        public string InstallDirectory => _inner.InstallDirectory;
        public string DataDirectory => _inner.DataDirectory;
        public System.Windows.Threading.Dispatcher Dispatcher => _inner.Dispatcher;
        public IModuleLog Log => _log;

        public void Notify(string message, NotificationKind kind)
        {
            _log.Record("notify:" + kind.ToString().ToLowerInvariant(), message);
            _inner.Notify(message, kind);
        }

        public void ShowModulePage() => _inner.ShowModulePage();
    }
}
