using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Threading;

namespace Cachalot.Module.Backend
{
    /// <summary>
    /// Runs a short-lived helper process (python probe, pip) with no window, stdin closed and a hard timeout.
    /// Never blocks past the timeout: output is read asynchronously and the process is killed when it overruns
    /// (a launcher waiting on a prompt, pip stuck on the network).
    /// </summary>
    internal static class ProcessRunner
    {
        internal sealed class Result
        {
            public int ExitCode = -1;
            public bool TimedOut;
            public string Output = string.Empty;

            public bool Ok => !TimedOut && ExitCode == 0;
        }

        public static Result Run(string fileName, string arguments, TimeSpan timeout, Action<string> onLine = null,
            IDictionary<string, string> environment = null, CancellationToken token = default(CancellationToken))
        {
            var result = new Result();
            var output = new StringBuilder();
            var start = new ProcessStartInfo(fileName, arguments)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            if (environment != null)
            {
                foreach (KeyValuePair<string, string> pair in environment)
                {
                    start.EnvironmentVariables[pair.Key] = pair.Value;
                }
            }

            Process process;
            try
            {
                process = Process.Start(start);
            }
            catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException)
            {
                result.Output = error.Message;
                return result;
            }
            if (process == null)
            {
                return result;
            }

            using (process)
            {
                DataReceivedEventHandler collect = (s, e) =>
                {
                    if (e.Data == null)
                    {
                        return;
                    }
                    lock (output) output.AppendLine(e.Data);
                    try { onLine?.Invoke(e.Data); } catch { /* a log sink must not break the run */ }
                };
                process.OutputDataReceived += collect;
                process.ErrorDataReceived += collect;
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                try
                {
                    // EOF on stdin answers any prompt ("install this runtime? [y/N]") with "no" instead of hanging.
                    process.StandardInput.Close();
                }
                catch (Exception error) when (error is System.IO.IOException || error is InvalidOperationException)
                {
                }

                DateTime deadline = DateTime.UtcNow + timeout;
                bool exited = false;
                while (!exited)
                {
                    exited = process.WaitForExit(250);
                    if (!exited && (DateTime.UtcNow > deadline || token.IsCancellationRequested))
                    {
                        result.TimedOut = true;
                        Kill(process);
                        break;
                    }
                }
                if (exited)
                {
                    process.WaitForExit(); // flushes the async readers
                    result.ExitCode = process.ExitCode;
                }
            }
            lock (output) result.Output = output.ToString().Trim();
            return result;
        }

        private static void Kill(Process process)
        {
            try
            {
                // taskkill /T also ends children (pip's build subprocesses).
                using (Process killer = Process.Start(new ProcessStartInfo("taskkill", "/F /T /PID " + process.Id)
                {
                    UseShellExecute = false,
                    CreateNoWindow = true,
                }))
                {
                    killer?.WaitForExit(5000);
                }
            }
            catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException)
            {
            }
            try
            {
                if (!process.HasExited)
                {
                    process.Kill();
                }
            }
            catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException)
            {
            }
        }
    }
}
