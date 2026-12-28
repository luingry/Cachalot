using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using SwissTechKnife.Sdk;
using Cachalot.Module.Diagnostics;
using Cachalot.Module.Native;

namespace Cachalot.Module.Backend
{
    internal enum BackendState
    {
        /// <summary>Not running (never started, stopped, or closed itself after being idle).</summary>
        Stopped,
        Starting,
        Ready,
        /// <summary>First run: downloading and installing Cachalot's own Python and yt-dlp (see <see cref="BackendHost.Progress"/>).</summary>
        Preparing,
        /// <summary>The backend exited with an error or never accepted a connection.</summary>
        Failed,
    }

    /// <summary>
    /// Runs servidor.py hidden (no console, no browser) as a child of the host and talks to it over its
    /// WebSocket. Started on demand; the backend closes itself after a few idle minutes and is started
    /// again by the next command. Events are raised on pool threads.
    /// </summary>
    internal sealed class BackendHost : IDisposable
    {
        private static readonly TimeSpan ConnectTimeout = TimeSpan.FromMinutes(3); // first run installs yt-dlp
        private static readonly TimeSpan ReadyTimeout = TimeSpan.FromMinutes(3);
        private static readonly TimeSpan PrepareTimeout = TimeSpan.FromMinutes(30);
        private const int IdleSeconds = 180;
        private const string TokenHeader = "X-Cachalot-Token";

        private readonly object _gate = new object();
        private readonly string _backendDirectory;
        private readonly string _dataDirectory;
        private readonly string _defaultDownloads;
        private readonly IModuleLog _log;
        private readonly SemaphoreSlim _sendLock = new SemaphoreSlim(1, 1);
        private readonly LinkedList<string> _recentOutput = new LinkedList<string>();

        private Process _process;
        private JobObject _job;
        private ClientWebSocket _socket;
        private CancellationTokenSource _session;
        private TaskCompletionSource<bool> _ready = NewReadySignal();
        private BackendState _state = BackendState.Stopped;
        private string _pythonPath;
        private string _progress = string.Empty;
        private CancellationTokenSource _prepare;
        private StreamWriter _logWriter;
        private bool _disposed;

        public BackendHost(string backendDirectory, string dataDirectory, string defaultDownloads, IModuleLog log)
        {
            _backendDirectory = backendDirectory;
            _dataDirectory = dataDirectory;
            _defaultDownloads = defaultDownloads;
            _log = log;
        }

        public event Action<BackendState> StateChanged;

        /// <summary>Raised while <see cref="BackendState.Preparing"/> with a short status line.</summary>
        public event Action<string> ProgressChanged;

        /// <summary>Current preparation step ("Baixando o Python… 40%").</summary>
        public string Progress
        {
            get { lock (_gate) return _progress; }
        }

        /// <summary>A decoded message from the backend (<c>tipo</c> + payload).</summary>
        public event Action<Dictionary<string, object>> MessageReceived;

        public BackendState State
        {
            get { lock (_gate) return _state; }
        }

        /// <summary>Last lines the backend printed (shown when it fails).</summary>
        public string LastError { get; private set; }

        /// <summary>The python.exe the backend runs on; null until chosen.</summary>
        public string PythonPath
        {
            get { lock (_gate) return _pythonPath; }
        }

        /// <summary>Why preparing the Python runtime failed (readable, Portuguese); null when it did not.</summary>
        public string PreparationError { get; private set; }

        /// <summary>Starts the backend in the background if it is not running; returns at once.</summary>
        public void EnsureStarted()
        {
            lock (_gate)
            {
                if (_disposed || _state == BackendState.Starting || _state == BackendState.Preparing || _state == BackendState.Ready)
                {
                    return;
                }
                SetStateLocked(BackendState.Starting);
            }
            Task.Run(() => LaunchAsync());
        }

        /// <summary>Sends an action to the backend, starting it first when needed.</summary>
        public async Task<bool> SendAsync(Dictionary<string, object> message)
        {
            EnsureStarted();
            if (!await WaitReadyAsync().ConfigureAwait(false))
            {
                return false;
            }

            ClientWebSocket socket;
            CancellationToken token;
            lock (_gate)
            {
                socket = _socket;
                token = _session?.Token ?? CancellationToken.None;
            }
            if (socket == null || socket.State != WebSocketState.Open)
            {
                return false;
            }

            byte[] payload = Encoding.UTF8.GetBytes(NewSerializer().Serialize(message));
            await _sendLock.WaitAsync().ConfigureAwait(false);
            try
            {
                await socket.SendAsync(new ArraySegment<byte>(payload), WebSocketMessageType.Text, true, token).ConfigureAwait(false);
                return true;
            }
            catch (Exception error) when (error is WebSocketException || error is OperationCanceledException || error is ObjectDisposedException)
            {
                return false;
            }
            finally
            {
                _sendLock.Release();
            }
        }

        /// <summary>
        /// Waits for the backend to accept commands. The first run's preparation (download + pip) does not count
        /// against <see cref="ReadyTimeout"/>, so a slow connection is not reported as "did not respond".
        /// </summary>
        private async Task<bool> WaitReadyAsync()
        {
            DateTime giveUp = DateTime.UtcNow + PrepareTimeout;
            while (true)
            {
                Task<bool> ready;
                lock (_gate) ready = _ready.Task;
                Task finished = await Task.WhenAny(ready, Task.Delay(ReadyTimeout)).ConfigureAwait(false);
                if (finished == ready && ready.Result)
                {
                    return true;
                }
                BackendState now = State;
                bool stillComing = finished == ready
                    ? now == BackendState.Starting || now == BackendState.Preparing
                    : now == BackendState.Preparing;
                if (!stillComing || DateTime.UtcNow > giveUp)
                {
                    return false;
                }
            }
        }

        /// <summary>Stops the backend and every process it started (downloads in progress are interrupted).</summary>
        public void Stop()
        {
            Process process;
            JobObject job;
            CancellationTokenSource session;
            CancellationTokenSource prepare;
            lock (_gate)
            {
                prepare = _prepare;
                _prepare = null;
                process = _process;
                job = _job;
                session = _session;
                _process = null;
                _job = null;
                _session = null;
                _socket = null;
                _ready.TrySetResult(false);
                _ready = NewReadySignal();
                SetStateLocked(BackendState.Stopped);
            }

            try { prepare?.Cancel(); } catch (ObjectDisposedException) { }
            session?.Cancel();
            if (process != null)
            {
                try
                {
                    if (!process.HasExited)
                    {
                        process.Kill();
                        process.WaitForExit(2000);
                    }
                }
                catch (Exception error) when (error is InvalidOperationException || error is System.ComponentModel.Win32Exception)
                {
                    // Already gone.
                }
                process.Dispose();
            }
            job?.Dispose();
            CloseLog();
        }

        public void Dispose()
        {
            lock (_gate)
            {
                if (_disposed)
                {
                    return;
                }
                _disposed = true;
            }
            Stop();
        }

        private async Task LaunchAsync()
        {
            try
            {
                string script = Path.Combine(_backendDirectory, "servidor.py");
                if (!File.Exists(script))
                {
                    Fail("servidor.py not found: " + script);
                    return;
                }

                Directory.CreateDirectory(_dataDirectory);
                OpenLog();
                if (_pythonPath == null || !File.Exists(_pythonPath))
                {
                    _pythonPath = await ResolvePythonAsync().ConfigureAwait(false);
                    if (_pythonPath == null)
                    {
                        return; // stopped meanwhile, or Fail() already reported why
                    }
                }

                int port = FreePort();
                string accessToken = NewAccessToken();

                // -B/-u/-X utf8 instead of PYTHON* variables: the embeddable runtime (._pth) ignores those.
                var start = new ProcessStartInfo(_pythonPath, "-B -u -X utf8 \"" + script + "\"")
                {
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    // Never the install folder: a working directory there would block module updates.
                    WorkingDirectory = _dataDirectory,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8,
                };
                start.EnvironmentVariables["VDGET_HOSTED"] = "1";
                start.EnvironmentVariables["VDGET_HOST"] = "127.0.0.1";
                start.EnvironmentVariables["VDGET_PORT"] = port.ToString();
                start.EnvironmentVariables["VDGET_IDLE_SECONDS"] = IdleSeconds.ToString();
                start.EnvironmentVariables["VDGET_DOWNLOADS"] = _defaultDownloads;
                start.EnvironmentVariables["VDGET_DATA"] = _dataDirectory;
                // The backend only accepts a connection that presents this launch's token. Never on the command line or in a log.
                start.EnvironmentVariables["VDGET_TOKEN"] = accessToken;
                start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
                start.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
                start.EnvironmentVariables["PIP_NO_INPUT"] = "1";

                var process = new Process { StartInfo = start, EnableRaisingEvents = true };
                process.OutputDataReceived += (s, e) => OnOutput(e.Data);
                process.ErrorDataReceived += (s, e) => OnOutput(e.Data);
                process.Exited += OnExited;

                var job = new JobObject();
                var session = new CancellationTokenSource();
                lock (_gate)
                {
                    if (_disposed || _state != BackendState.Starting)
                    {
                        job.Dispose();
                        session.Dispose();
                        return;
                    }
                    process.Start();
                    job.Assign(process);
                    _process = process;
                    _job = job;
                    _session = session;
                }
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                _log.Info($"Cachalot backend started (pid {process.Id}, port {port}).");

                await ConnectAsync(process, port, accessToken, session.Token).ConfigureAwait(false);
            }
            catch (Exception error)
            {
                _log.Error("Could not start the Cachalot backend.", error);
                Fail(error.Message);
            }
        }

        /// <summary>
        /// Cachalot's own runtime when it is ready, else a Python the user already has with the backend's packages,
        /// else the own runtime, downloaded and installed now (first run). Null when stopped meanwhile or when
        /// preparing failed (Fail() reports why).
        /// </summary>
        private async Task<string> ResolvePythonAsync()
        {
            var runtime = new PrivateRuntime(_dataDirectory);
            if (runtime.IsReady)
            {
                return runtime.PythonExe;
            }
            // CACHALOT_OWN_PYTHON=1 skips the user's Python (support, and tests that mimic a clean machine).
            string existing = Environment.GetEnvironmentVariable("CACHALOT_OWN_PYTHON") == "1"
                ? null
                : await Task.Run(() => PythonLocator.FindReady(OnOutput)).ConfigureAwait(false);
            if (existing != null)
            {
                return existing;
            }

            var prepare = new CancellationTokenSource(PrepareTimeout);
            lock (_gate)
            {
                if (_disposed || _state != BackendState.Starting)
                {
                    prepare.Dispose();
                    return null;
                }
                _prepare = prepare;
                _progress = string.Empty;
                PreparationError = null;
                SetStateLocked(BackendState.Preparing);
            }
            _log.Info("Preparing Cachalot's own Python runtime in " + runtime.Directory);
            try
            {
                string python = await runtime.EnsureAsync(SetProgress, OnOutput, prepare.Token).ConfigureAwait(false);
                lock (_gate)
                {
                    if (!ReferenceEquals(_prepare, prepare))
                    {
                        return null; // Stop() ran meanwhile
                    }
                    _prepare = null;
                    SetStateLocked(BackendState.Starting);
                }
                return python;
            }
            catch (Exception error)
            {
                bool stopped;
                lock (_gate)
                {
                    stopped = !ReferenceEquals(_prepare, prepare);
                    if (!stopped)
                    {
                        _prepare = null;
                    }
                }
                if (stopped)
                {
                    return null;
                }
                string reason = error is OperationCanceledException
                    ? "A preparação do Cachalot passou do tempo (internet lenta ou bloqueada?)."
                    : error is InvalidOperationException ? error.Message : "Não deu para preparar o Cachalot: " + error.Message;
                _log.Error("Could not prepare the Python runtime.", error);
                PreparationError = reason;
                Fail(reason);
                CloseLog();
                return null;
            }
            finally
            {
                prepare.Dispose();
            }
        }

        private void SetProgress(string text)
        {
            lock (_gate)
            {
                if (_progress == text)
                {
                    return;
                }
                _progress = text;
            }
            (_log as RecentLog)?.Record("prepare", text);
            Task.Run(() =>
            {
                try { ProgressChanged?.Invoke(text); }
                catch (Exception error) { _log.Error("Cachalot progress handler failed.", error); }
            });
        }

        private async Task ConnectAsync(Process process, int port, string accessToken, CancellationToken token)
        {
            var uri = new Uri("ws://127.0.0.1:" + port + "/");
            DateTime deadline = DateTime.UtcNow + ConnectTimeout;
            while (!token.IsCancellationRequested)
            {
                if (HasExited(process))
                {
                    return; // OnExited reports it.
                }
                var socket = new ClientWebSocket();
                socket.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
                socket.Options.SetRequestHeader(TokenHeader, accessToken);
                try
                {
                    await socket.ConnectAsync(uri, token).ConfigureAwait(false);
                }
                catch (Exception error) when (error is WebSocketException || error is OperationCanceledException || error is ObjectDisposedException)
                {
                    socket.Dispose();
                    if (token.IsCancellationRequested)
                    {
                        return;
                    }
                    if (DateTime.UtcNow > deadline)
                    {
                        Stop();
                        Fail("The backend did not accept a connection in time.");
                        return;
                    }
                    await Task.Delay(300).ConfigureAwait(false);
                    continue;
                }

                lock (_gate)
                {
                    if (token.IsCancellationRequested)
                    {
                        socket.Dispose();
                        return;
                    }
                    _socket = socket;
                    SetStateLocked(BackendState.Ready);
                    _ready.TrySetResult(true);
                }
                await ReceiveLoopAsync(socket, token).ConfigureAwait(false);
                socket.Dispose();
                return;
            }
        }

        private async Task ReceiveLoopAsync(ClientWebSocket socket, CancellationToken token)
        {
            var buffer = new byte[64 * 1024];
            var message = new MemoryStream();
            try
            {
                while (socket.State == WebSocketState.Open && !token.IsCancellationRequested)
                {
                    WebSocketReceiveResult result = await socket.ReceiveAsync(new ArraySegment<byte>(buffer), token).ConfigureAwait(false);
                    if (result.MessageType == WebSocketMessageType.Close)
                    {
                        break;
                    }
                    message.Write(buffer, 0, result.Count);
                    if (!result.EndOfMessage)
                    {
                        continue;
                    }
                    string text = Encoding.UTF8.GetString(message.GetBuffer(), 0, (int)message.Length);
                    message.SetLength(0);
                    Dispatch(text);
                }
            }
            catch (Exception error) when (error is WebSocketException || error is OperationCanceledException || error is ObjectDisposedException)
            {
                // Closed by the backend or by Stop().
            }
        }

        private void Dispatch(string text)
        {
            Dictionary<string, object> message;
            try
            {
                message = NewSerializer().DeserializeObject(text) as Dictionary<string, object>;
            }
            catch (ArgumentException)
            {
                return;
            }
            if (message == null)
            {
                return;
            }
            try
            {
                MessageReceived?.Invoke(message);
            }
            catch (Exception error)
            {
                _log.Error("Cachalot message handler failed.", error);
            }
        }

        private void OnExited(object sender, EventArgs e)
        {
            var process = (Process)sender;
            int code;
            try { code = process.ExitCode; }
            catch (InvalidOperationException) { code = -1; }

            CancellationTokenSource session;
            JobObject job;
            lock (_gate)
            {
                if (!ReferenceEquals(_process, process))
                {
                    return; // Stop() already handled it.
                }
                session = _session;
                job = _job;
                _process = null;
                _job = null;
                _session = null;
                _socket = null;
                _ready.TrySetResult(false);
                _ready = NewReadySignal();
            }
            session?.Cancel();
            job?.Dispose();
            process.Dispose();

            if (code == 0)
            {
                _log.Info("Cachalot backend closed itself after being idle.");
                lock (_gate) SetStateLocked(BackendState.Stopped);
            }
            else
            {
                Fail($"The backend exited with code {code}.");
            }
            CloseLog();
        }

        private void Fail(string reason)
        {
            if (reason != PreparationError)
            {
                PreparationError = null;
            }
            string tail;
            lock (_recentOutput) tail = string.Join(Environment.NewLine, _recentOutput);
            LastError = string.IsNullOrWhiteSpace(tail) ? reason : reason + Environment.NewLine + tail;
            _log.Warn("Cachalot backend failed: " + LastError);
            lock (_gate)
            {
                _ready.TrySetResult(false);
                _ready = NewReadySignal();
                if (!_disposed)
                {
                    SetStateLocked(BackendState.Failed);
                }
            }
        }

        private void OnOutput(string line)
        {
            if (line == null)
            {
                return;
            }
            (_log as RecentLog)?.Record("backend", line);
            lock (_recentOutput)
            {
                _recentOutput.AddLast(line);
                while (_recentOutput.Count > 12)
                {
                    _recentOutput.RemoveFirst();
                }
                try
                {
                    _logWriter?.WriteLine(line);
                }
                catch (Exception error) when (error is IOException || error is ObjectDisposedException)
                {
                    _logWriter = null;
                }
            }
        }

        private void OpenLog()
        {
            lock (_recentOutput)
            {
                _recentOutput.Clear();
                CloseLogLocked();
                string path = Path.Combine(_dataDirectory, "backend.log");
                try
                {
                    if (File.Exists(path))
                    {
                        File.Copy(path, Path.Combine(_dataDirectory, "backend.previous.log"), true);
                    }
                    _logWriter = new StreamWriter(path, false, new UTF8Encoding(false)) { AutoFlush = true };
                }
                catch (IOException)
                {
                    _logWriter = null;
                }
                catch (UnauthorizedAccessException)
                {
                    _logWriter = null;
                }
            }
        }

        private void CloseLog()
        {
            lock (_recentOutput) CloseLogLocked();
        }

        private void CloseLogLocked()
        {
            try
            {
                _logWriter?.Dispose();
            }
            catch (IOException)
            {
            }
            _logWriter = null;
        }

        private void SetStateLocked(BackendState state)
        {
            if (_state == state)
            {
                return;
            }
            (_log as RecentLog)?.Record("state", _state + " -> " + state);
            _state = state;
            Task.Run(() =>
            {
                try
                {
                    StateChanged?.Invoke(state);
                }
                catch (Exception error)
                {
                    _log.Error("Cachalot state handler failed.", error);
                }
            });
        }

        private static bool HasExited(Process process)
        {
            try
            {
                return process.HasExited;
            }
            catch (InvalidOperationException)
            {
                return true;
            }
        }

        private static string NewAccessToken()
        {
            var bytes = new byte[32];
            using (RandomNumberGenerator random = RandomNumberGenerator.Create())
            {
                random.GetBytes(bytes);
            }
            return BitConverter.ToString(bytes).Replace("-", string.Empty).ToLowerInvariant();
        }

        private static int FreePort()
        {
            var listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            int port = ((IPEndPoint)listener.LocalEndpoint).Port;
            listener.Stop();
            return port;
        }

        internal static JavaScriptSerializer NewSerializer() => new JavaScriptSerializer { MaxJsonLength = int.MaxValue };

        private static TaskCompletionSource<bool> NewReadySignal() =>
            new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
    }
}
