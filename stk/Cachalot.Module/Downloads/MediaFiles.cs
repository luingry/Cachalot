using System;
using System.Collections.Generic;
using System.IO;

namespace Cachalot.Module.Downloads
{
    /// <summary>
    /// Which downloaded files open in their default app. Any other type is only shown in its folder.
    /// Same list as tipos_arquivo.py (a test compares them).
    /// </summary>
    internal static class MediaFiles
    {
        internal static readonly HashSet<string> Extensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv", ".3gp", ".ogv",
            ".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".oga", ".wav", ".flac", ".aac", ".wma", ".aiff", ".aif", ".mka", ".weba",
            ".jpg", ".jpeg", ".jfif", ".png", ".gif", ".webp", ".avif", ".heic", ".bmp", ".tif", ".tiff", ".pdf", ".epub",
        };

        public static bool IsMedia(string path)
        {
            try
            {
                return Extensions.Contains(Path.GetExtension(path) ?? string.Empty);
            }
            catch (ArgumentException)
            {
                return false;
            }
        }
    }
}
