using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Threading.Tasks;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace Cachalot.Module.Downloads
{
    /// <summary>Fetches and decodes thumbnails off the UI thread into small frozen bitmaps.</summary>
    internal static class ThumbnailLoader
    {
        private const int DecodeWidth = 192;
        private const int MaxCached = 300;
        private const int MaxDownloadBytes = 20 * 1024 * 1024;

        private static readonly Dictionary<string, Task<ImageSource>> Cache = new Dictionary<string, Task<ImageSource>>();
        private static readonly Lazy<HttpClient> Http = new Lazy<HttpClient>(() =>
        {
            var client = new HttpClient { Timeout = TimeSpan.FromSeconds(20), MaxResponseContentBufferSize = MaxDownloadBytes };
            client.DefaultRequestHeaders.UserAgent.ParseAdd(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36");
            return client;
        });

        /// <summary>
        /// Null when the source is empty or cannot be decoded. A file (first image of a gallery, already on disk) is
        /// only read from inside <paramref name="folders"/>.
        /// </summary>
        public static Task<ImageSource> LoadAsync(string source, params string[] folders)
        {
            if (string.IsNullOrWhiteSpace(source) || (!IsInline(source) && !IsWeb(source) && !IsInside(source, folders)))
            {
                return Task.FromResult<ImageSource>(null);
            }
            lock (Cache)
            {
                if (Cache.TryGetValue(source, out Task<ImageSource> cached))
                {
                    return cached;
                }
                if (Cache.Count >= MaxCached)
                {
                    Cache.Clear();
                }
                Task<ImageSource> load = Task.Run(() => FetchAsync(source));
                Cache[source] = load;
                return load;
            }
        }

        private static bool IsInline(string source) => source.StartsWith("data:", StringComparison.OrdinalIgnoreCase);

        private static bool IsWeb(string source) =>
            source.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || source.StartsWith("https://", StringComparison.OrdinalIgnoreCase);

        /// <summary>
        /// Whether the path is on a drive letter and inside one of the folders. Decided from the text alone: the disk
        /// (or the network) is not touched for a path that is refused.
        /// </summary>
        internal static bool IsInside(string path, params string[] folders)
        {
            if (!IsDrivePath(path))
            {
                return false;
            }
            try
            {
                string full = Path.GetFullPath(path);
                foreach (string folder in folders)
                {
                    if (IsDrivePath(folder) &&
                        full.StartsWith(Path.GetFullPath(folder).TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
                    {
                        return true;
                    }
                }
            }
            catch (Exception error) when (error is ArgumentException || error is NotSupportedException || error is PathTooLongException)
            {
                // Not a usable path.
            }
            return false;
        }

        /// <summary>"C:\…": never a share, a device path, a relative path or an alternate stream.</summary>
        private static bool IsDrivePath(string path) =>
            path != null && path.Length >= 3 && path[1] == ':' && (path[2] == '\\' || path[2] == '/') &&
            ((path[0] >= 'a' && path[0] <= 'z') || (path[0] >= 'A' && path[0] <= 'Z')) && path.IndexOf(':', 2) < 0;

        private static async Task<ImageSource> FetchAsync(string source)
        {
            try
            {
                byte[] bytes;
                if (IsInline(source))
                {
                    int comma = source.IndexOf(',');
                    if (comma < 0 || source.Length > MaxDownloadBytes / 3 * 4 || source.IndexOf(";base64", 0, comma, StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        return null;
                    }
                    bytes = Convert.FromBase64String(source.Substring(comma + 1));
                }
                else if (IsWeb(source))
                {
                    bytes = await Http.Value.GetByteArrayAsync(source).ConfigureAwait(false);
                }
                else if (File.Exists(source) && new FileInfo(source).Length < 40 * 1024 * 1024)
                {
                    // LoadAsync already checked the folder.
                    bytes = File.ReadAllBytes(source);
                }
                else
                {
                    return null;
                }

                var bitmap = new BitmapImage();
                bitmap.BeginInit();
                bitmap.CacheOption = BitmapCacheOption.OnLoad;
                bitmap.CreateOptions = BitmapCreateOptions.IgnoreColorProfile;
                bitmap.DecodePixelWidth = DecodeWidth;
                bitmap.StreamSource = new MemoryStream(bytes);
                bitmap.EndInit();
                bitmap.Freeze();
                return bitmap;
            }
            catch (Exception error) when (error is HttpRequestException || error is TaskCanceledException || error is FormatException ||
                                          error is NotSupportedException || error is IOException || error is ArgumentException ||
                                          error is InvalidOperationException || error is System.Runtime.InteropServices.COMException)
            {
                // No codec (e.g. WebP without the extension), offline or expired URL: the placeholder stays.
                return null;
            }
        }
    }
}
