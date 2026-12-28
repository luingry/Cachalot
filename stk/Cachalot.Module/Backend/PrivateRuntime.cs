using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;

namespace Cachalot.Module.Backend
{
    /// <summary>
    /// Cachalot's own Python: the official embeddable package from python.org (pinned version, SHA-256 checked)
    /// plus pip, websockets and yt-dlp, kept in the module's data folder. The user never has to install Python,
    /// and a Python they install (any version, any installer) can't break the backend.
    /// <para>
    /// Every step can be retried: downloads are reused when their hash matches, and the runtime only counts as
    /// ready once <see cref="MarkerName"/> is written after the final import check.
    /// </para>
    /// </summary>
    internal sealed class PrivateRuntime
    {
        internal const string PythonVersion = "3.14.10";
        internal const string PthName = "python314._pth";
        internal const string MarkerName = "cachalot-runtime.ok";

        /// <summary>Same version as dependencias.py (a test compares them); yt-dlp always comes in its latest one.</summary>
        internal const string Websockets = "websockets==17.4";

        private const string PipWheel = "pip-26.3-py3-none-any.whl";
        private const string PipUrl = "https://files.pythonhosted.org/packages/07/25/ee8c38ae72d66b844ce8eb9711ba905dba21ca1a8a0c960057c41cd23337/" + PipWheel;
        private const string PipSha256 = "f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13";

        // Hashes from python.org's release data for 3.14.10.
        private static readonly Dictionary<Architecture, Tuple<string, string>> Packages = new Dictionary<Architecture, Tuple<string, string>>
        {
            [Architecture.X64] = Tuple.Create("amd64", "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"),
            [Architecture.Arm64] = Tuple.Create("arm64", "bbe116bb1248820359cbf25127ac5c7794ea161869d83686cfbc9a45203ff836"),
            [Architecture.X86] = Tuple.Create("win32", "11a28e8c00a6d8f56b0a6164d52546133a9ed015a5b33e04536917e4fd6e306c"),
        };

        private static readonly TimeSpan DownloadTimeout = TimeSpan.FromMinutes(10);
        private static readonly TimeSpan PipTimeout = TimeSpan.FromMinutes(15);

        private readonly string _root;

        public PrivateRuntime(string dataDirectory)
        {
            _root = Path.Combine(dataDirectory, "python");
        }

        public string Directory => Path.Combine(_root, PythonVersion);

        public string PythonExe => Path.Combine(Directory, "python.exe");

        public bool IsReady => File.Exists(Path.Combine(Directory, MarkerName)) && File.Exists(PythonExe);

        /// <summary>Downloads and installs what is missing; returns python.exe. Throws with a readable reason.</summary>
        public async Task<string> EnsureAsync(Action<string> progress, Action<string> log, CancellationToken token)
        {
            if (IsReady)
            {
                return PythonExe;
            }
            System.IO.Directory.CreateDirectory(_root);
            string downloads = Path.Combine(_root, "downloads");
            System.IO.Directory.CreateDirectory(downloads);

            if (!Packages.TryGetValue(RuntimeInformation.OSArchitecture, out Tuple<string, string> package))
            {
                throw new InvalidOperationException("Arquitetura não suportada: " + RuntimeInformation.OSArchitecture);
            }
            string zipName = $"python-{PythonVersion}-embed-{package.Item1}.zip";
            string zip = Path.Combine(downloads, zipName);
            string wheel = Path.Combine(downloads, PipWheel);

            await DownloadAsync($"https://www.python.org/ftp/python/{PythonVersion}/{zipName}", zip, package.Item2,
                p => progress($"Baixando o Python… {p}%"), log, token).ConfigureAwait(false);
            await DownloadAsync(PipUrl, wheel, PipSha256, p => progress($"Baixando o pip… {p}%"), log, token).ConfigureAwait(false);

            progress("Instalando o Python…");
            if (System.IO.Directory.Exists(Directory))
            {
                System.IO.Directory.Delete(Directory, true); // a half-done earlier attempt
            }
            ZipFile.ExtractToDirectory(zip, Directory);
            File.WriteAllText(Path.Combine(Directory, PthName), PthContents());
            // A wheel is a zip of the installed files: extracting it into site-packages is a working pip.
            // (Running pip from the wheel to install itself is refused on Windows.)
            ZipFile.ExtractToDirectory(wheel, Path.Combine(Directory, "Lib", "site-packages"));

            progress("Instalando o yt-dlp (primeira vez, leva um ou dois minutos)…");
            ProcessRunner.Result pip = await Task.Run(() => Pip(Websockets + " \"yt-dlp[default,curl-cffi]\"", log, token)).ConfigureAwait(false);
            if (!pip.Ok && !token.IsCancellationRequested)
            {
                // curl-cffi is optional (browser impersonation); never let it block the install.
                log("pip with curl-cffi failed; retrying without it");
                pip = await Task.Run(() => Pip(Websockets + " \"yt-dlp[default]\"", log, token)).ConfigureAwait(false);
            }
            token.ThrowIfCancellationRequested();
            if (!pip.Ok)
            {
                throw new InvalidOperationException(pip.TimedOut
                    ? "A instalação do yt-dlp passou do tempo (internet lenta ou bloqueada?)."
                    : "Não deu para instalar o yt-dlp: " + LastLines(pip.Output));
            }

            ProcessRunner.Result check = ProcessRunner.Run(PythonExe, PythonLocator.ReadyCheck, TimeSpan.FromSeconds(60), log, token: token);
            if (!check.Ok)
            {
                throw new InvalidOperationException("O Python do Cachalot não ficou pronto: " + LastLines(check.Output));
            }
            File.WriteAllText(Path.Combine(Directory, MarkerName), DateTime.UtcNow.ToString("o"));
            TryDelete(zip);
            TryDelete(wheel);
            progress("Pronto");
            return PythonExe;
        }

        /// <summary>The embeddable package ignores site-packages until "import site" is enabled here.</summary>
        internal static string PthContents() =>
            "python314.zip\r\n.\r\nLib\\site-packages\r\nimport site\r\n";

        private ProcessRunner.Result Pip(string packages, Action<string> log, CancellationToken token) =>
            ProcessRunner.Run(PythonExe,
                "-B -m pip install --only-binary :all: --no-warn-script-location --disable-pip-version-check --no-input " + packages,
                PipTimeout, log, new Dictionary<string, string> { ["PIP_NO_INPUT"] = "1" }, token);

        internal static async Task DownloadAsync(string url, string target, string sha256, Action<int> progress,
            Action<string> log, CancellationToken token)
        {
            if (File.Exists(target) && HashOf(target) == sha256)
            {
                return;
            }
            string partial = target + ".partial";
            log("download " + url);
            using (var timeout = CancellationTokenSource.CreateLinkedTokenSource(token))
            using (var client = new HttpClient { Timeout = System.Threading.Timeout.InfiniteTimeSpan })
            {
                timeout.CancelAfter(DownloadTimeout);
                try
                {
                    using (HttpResponseMessage response = await client.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, timeout.Token).ConfigureAwait(false))
                    {
                        response.EnsureSuccessStatusCode();
                        long total = response.Content.Headers.ContentLength ?? 0;
                        using (Stream source = await response.Content.ReadAsStreamAsync().ConfigureAwait(false))
                        using (var file = new FileStream(partial, FileMode.Create, FileAccess.Write, FileShare.None))
                        {
                            var buffer = new byte[81920];
                            long done = 0;
                            int last = -1;
                            int read;
                            while ((read = await source.ReadAsync(buffer, 0, buffer.Length, timeout.Token).ConfigureAwait(false)) > 0)
                            {
                                await file.WriteAsync(buffer, 0, read, timeout.Token).ConfigureAwait(false);
                                done += read;
                                int percent = total > 0 ? (int)(done * 100 / total) : 0;
                                if (percent != last)
                                {
                                    last = percent;
                                    progress(percent);
                                }
                            }
                        }
                    }
                }
                catch (OperationCanceledException) when (!token.IsCancellationRequested)
                {
                    TryDelete(partial);
                    throw new InvalidOperationException("O download de " + Path.GetFileName(target) + " passou do tempo.");
                }
                catch (HttpRequestException error)
                {
                    TryDelete(partial);
                    throw new InvalidOperationException("Sem acesso a " + new Uri(url).Host + " (" + (error.InnerException?.Message ?? error.Message) + ").");
                }
            }
            if (HashOf(partial) != sha256)
            {
                TryDelete(partial);
                throw new InvalidOperationException("O arquivo " + Path.GetFileName(target) + " chegou corrompido (hash diferente).");
            }
            TryDelete(target);
            File.Move(partial, target);
        }

        internal static string HashOf(string path)
        {
            using (var sha = SHA256.Create())
            using (var stream = File.OpenRead(path))
            {
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", string.Empty).ToLowerInvariant();
            }
        }

        private static string LastLines(string text)
        {
            string[] lines = (text ?? string.Empty).Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            int skip = Math.Max(0, lines.Length - 3);
            return string.Join(" ", lines, skip, lines.Length - skip);
        }

        private static void TryDelete(string path)
        {
            try
            {
                File.Delete(path);
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
            {
            }
        }
    }
}
