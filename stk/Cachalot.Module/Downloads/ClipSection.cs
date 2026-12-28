using System;
using System.Collections.Generic;
using System.Globalization;

namespace Cachalot.Module.Downloads
{
    /// <summary>
    /// Only a piece of the video (seconds): picked in the extension's clip view, sent to the backend as the
    /// <c>trecho</c> option and kept with the item so a retry or a resume downloads the same piece.
    /// </summary>
    internal sealed class ClipSection
    {
        /// <summary>Shorter than this is not a clip (the backend's <c>TRECHO_MINIMO_S</c>).</summary>
        public const double MinLength = 0.1;

        public double Start { get; set; }
        public double End { get; set; }

        /// <summary>A valid section from loose values (JSON numbers or strings); null when it is not one.</summary>
        public static ClipSection From(object start, object end)
        {
            if (!TryNumber(start, out double s) || !TryNumber(end, out double e))
            {
                return null;
            }
            s = Math.Max(0, s);
            return e - s >= MinLength ? new ClipSection { Start = Math.Round(s, 3), End = Math.Round(e, 3) } : null;
        }

        /// <summary>The extension's <c>{ "start": s, "end": s }</c>.</summary>
        public static ClipSection FromJson(object raw) =>
            raw is Dictionary<string, object> map && map.TryGetValue("start", out object s) && map.TryGetValue("end", out object e)
                ? From(s, e)
                : null;

        /// <summary>The backend's <c>[início, fim]</c> (the <c>trecho</c> field of an item).</summary>
        public static ClipSection FromBackend(object raw) =>
            raw is object[] pair && pair.Length == 2 ? From(pair[0], pair[1]) : raw is System.Collections.ArrayList list && list.Count == 2 ? From(list[0], list[1]) : null;

        /// <summary>A copy that is valid, or null (state.json may have been edited by hand).</summary>
        public static ClipSection Sanitize(ClipSection section) => section == null ? null : From(section.Start, section.End);

        public Dictionary<string, object> ToBackend() => new Dictionary<string, object> { ["inicio"] = Start, ["fim"] = End };

        public Dictionary<string, object> ToJson() => new Dictionary<string, object> { ["start"] = Start, ["end"] = End };

        private static bool TryNumber(object value, out double number)
        {
            number = 0;
            if (value == null || value is bool)
            {
                return false;
            }
            try
            {
                number = Convert.ToDouble(value, CultureInfo.InvariantCulture);
            }
            catch (Exception error) when (error is FormatException || error is InvalidCastException || error is OverflowException)
            {
                return false;
            }
            return !double.IsNaN(number) && !double.IsInfinity(number);
        }
    }
}
