using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Interop;
using SwissTechKnife.Sdk;
using Cachalot.Module.Downloads;
using Cachalot.Module.Native;
using Cachalot.Module.Setup;

namespace Cachalot.Module.Bridge
{
    /// <summary>
    /// Transient mode on an audio file of this PC: the Windows file picker, the backend's analysis of the file (no
    /// download) and the extension's editor in a Chrome tab. Started by the button in the Cachalot page or by the one in
    /// the extension's popup (which closes as soon as the picker takes the focus, so the editor opens in a tab instead).
    /// Chrome only takes web URLs on its command line: it opens the bridge's <c>/transient/editor?id=…</c> page and the
    /// extension turns that tab into its own editor page. The file's path never reaches the extension.
    /// </summary>
    internal sealed class LocalTransient
    {
        public const string EditorPath = "/transient/editor";

        private static readonly TimeSpan PrepareTimeout = TimeSpan.FromSeconds(90); // the backend may have to start first

        private const string Filter =
            "Áudio e vídeo|*.mp3;*.wav;*.flac;*.m4a;*.aac;*.ogg;*.oga;*.opus;*.wma;*.aif;*.aiff;*.alac;*.mp4;*.m4v;*.mkv;*.webm;*.mov;*.avi" +
            "|Todos os arquivos (*.*)|*.*";

        private readonly IModuleContext _context;
        private readonly Func<DownloadService> _service;
        private readonly Func<LocalBridge> _bridge;
        private bool _busy;
        private string _lastFolder;

        public LocalTransient(IModuleContext context, Func<DownloadService> service, Func<LocalBridge> bridge)
        {
            _context = context;
            _service = service;
            _bridge = bridge;
        }

        /// <summary>UI thread. owner: the Cachalot page's window; null when the extension asked (the picker comes to the front).</summary>
        public async Task StartAsync(Window owner)
        {
            if (_busy)
            {
                return;
            }
            LocalBridge bridge = _bridge();
            if (bridge == null || bridge.Port == 0)
            {
                _context.Notify("O modo transiente abre na extensão do Chrome: ative a extensão do navegador nas configurações do Cachalot.", NotificationKind.Warning);
                return;
            }
            _busy = true;
            try
            {
                string file = Pick(owner);
                if (file == null)
                {
                    return;
                }
                _lastFolder = Path.GetDirectoryName(file);
                DownloadService service = _service();
                var fields = new Dictionary<string, object>
                {
                    ["arquivo"] = file,
                    ["titulo"] = Path.GetFileNameWithoutExtension(file),
                };
                Dictionary<string, object> reply = await service.TransientAsync("preparar_arquivo", fields, PrepareTimeout);
                if (reply == null)
                {
                    _context.Notify("O Cachalot não respondeu a tempo. Tente de novo.", NotificationKind.Warning);
                    return;
                }
                if (!(reply.TryGetValue("ok", out object ok) && ok is bool yes && yes))
                {
                    _context.Notify(Str(reply, "erro").Length > 0 ? Str(reply, "erro") : "Não foi possível abrir esse arquivo.", NotificationKind.Warning);
                    return;
                }
                string url = "http://127.0.0.1:" + bridge.Port.ToString(CultureInfo.InvariantCulture) + EditorPath + "?id=" + Uri.EscapeDataString(Str(reply, "id"));
                bool opened = await Task.Run(() => OpenInChrome(url));
                if (!opened)
                {
                    _context.Notify("Não deu para abrir o Chrome. Abra o modo transiente pela extensão.", NotificationKind.Warning);
                }
            }
            finally
            {
                _busy = false;
            }
        }

        private string Pick(Window owner)
        {
            var dialog = new Microsoft.Win32.OpenFileDialog
            {
                Title = "Modo transiente: escolha um arquivo de áudio",
                Filter = Filter,
                CheckFileExists = true,
                Multiselect = false,
            };
            string folder = _lastFolder;
            if (string.IsNullOrEmpty(folder) || !Directory.Exists(folder))
            {
                DownloadService service = _service();
                folder = service.State.Folder ?? service.DefaultFolder;
            }
            if (!string.IsNullOrEmpty(folder) && Directory.Exists(folder))
            {
                dialog.InitialDirectory = folder;
            }
            if (owner != null)
            {
                return dialog.ShowDialog(owner) == true ? dialog.FileName : null;
            }

            // Asked by the extension: the browser has the focus, so the picker needs an owner that is in front.
            var anchor = new Window
            {
                WindowStyle = WindowStyle.None,
                ResizeMode = ResizeMode.NoResize,
                ShowInTaskbar = false,
                AllowsTransparency = true,
                Background = System.Windows.Media.Brushes.Transparent,
                Width = 1,
                Height = 1,
                Topmost = true,
                WindowStartupLocation = WindowStartupLocation.CenterScreen,
                Title = "Cachalot",
            };
            try
            {
                anchor.Show();
                Foreground.Activate(new WindowInteropHelper(anchor).Handle);
                return dialog.ShowDialog(anchor) == true ? dialog.FileName : null;
            }
            finally
            {
                anchor.Close();
            }
        }

        private bool OpenInChrome(string url)
        {
            string executable = ChromeProbe.FindExecutable();
            try
            {
                Process.Start(new ProcessStartInfo(executable ?? "chrome.exe", "\"" + url + "\"") { UseShellExecute = true });
                return true;
            }
            catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException || error is FileNotFoundException)
            {
                _context.Log.Warn("Could not start Chrome for the transient editor: " + error.Message);
                return false;
            }
        }

        /// <summary>
        /// What the bridge answers on <see cref="EditorPath"/>: the extension replaces this tab with its editor before it
        /// even shows; this text only stays when the extension is not installed in this Chrome.
        /// </summary>
        public const string EditorHtml =
            "<!doctype html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\"><title>Cachalot · modo transiente</title>" +
            "<style>body{font:15px/1.5 'Segoe UI',system-ui,sans-serif;background:#16181d;color:#e7e9ee;display:grid;place-items:center;min-height:90vh;margin:0}" +
            "main{max-width:440px;padding:24px;text-align:center}h1{font-size:18px;font-weight:600;margin:0 0 8px}p{color:#9aa1ad;margin:0}</style></head>" +
            "<body><main><h1>Abrindo o modo transiente…</h1>" +
            "<p>Se esta página não mudar, a extensão do Cachalot não está instalada (ou está desativada) neste Chrome. " +
            "Instale-a em Cachalot › Configurações › Extensão do navegador.</p></main></body></html>";

        private static string Str(Dictionary<string, object> d, string key) =>
            d.TryGetValue(key, out object v) && v != null ? Convert.ToString(v, CultureInfo.InvariantCulture) : string.Empty;
    }
}
