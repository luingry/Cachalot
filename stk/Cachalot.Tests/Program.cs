using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Threading;
using SwissTechKnife.Sdk;
using Cachalot.Module;
using Cachalot.Module.Backend;
using Cachalot.Module.Bridge;
using Cachalot.Module.Diagnostics;
using Cachalot.Module.Downloads;
using Cachalot.Module.Native;
using Cachalot.Module.Setup;

namespace Cachalot.Tests
{
    internal static class Program
    {
        private static int _failed;
        private static int _passed;

        [STAThread]
        private static int Main(string[] args)
        {
            int serve = Array.IndexOf(args, "--serve");
            if (serve >= 0 && serve + 3 < args.Length)
            {
                // Real module (bridge + backend) for an external client such as the extension e2e:
                // --serve <data dir> <pairing code> <seconds>. Exits after the first finished download.
                return Serve(args[serve + 1], args[serve + 2], int.Parse(args[serve + 3]));
            }

            Run("registrable domain", RegistrableDomain);
            Run("cookies: import splits by site", CookieImport);
            Run("cookies: browser cookies to Netscape", CookieFromBrowser);
            Run("preferences: round trip and defaults", PreferencesRoundTrip);
            Run("cookies: global and per-site switches", CookieSwitches);
            Run("audio format: per site and audio detection", AudioFormatPerSite);
            // Own STA thread: RunOnDispatcher shuts its dispatcher down, and the integration test needs this one.
            var upgrade = new Thread(() => RunOnDispatcher("upgrade: 1.x state.json opens the page", LegacyStateAsync));
            upgrade.SetApartmentState(ApartmentState.STA);
            upgrade.Start();
            upgrade.Join();
            Run("download item: detail line", ItemDetail);
            Run("clip section: parsing and round trip", ClipSectionParsing);
            Run("clipboard: first link", ClipboardLink);
            Run("bridge: auth, origin and CORS", () => BridgeAsync().GetAwaiter().GetResult());
            Run("bridge: only the extension and only this PC", () => BridgeCallersAsync().GetAwaiter().GetResult());
            Run("bridge: slow, many and failed connections", () => BridgeConnectionsAsync().GetAwaiter().GetResult());
            Run("open: media opens, other files are shown", OpenOnlyMedia);
            Run("thumbnails: only files of the download", ThumbnailFolders);
            Run("backend: module connects and downloads", () => BackendConnectionAsync().GetAwaiter().GetResult());
            Run("chrome: developer mode and unpacked extension", ChromeDetection);
            Run("extension: mirror, pairing and build files", ExtensionInstall);
            Run("python: helper processes never hang", ProcessRunnerNeverHangs);
            Run("python: locator skips aliases, reads versions", LocatorCandidates);
            Run("python: runtime download checks the hash", () => RuntimeDownloadHashAsync().GetAwaiter().GetResult());
            Run("diagnostics: last 5 minutes, kept across a restart, exported", RecentLogWindow);

            if (args.Contains("--integration"))
            {
                Run("integration: own Python runtime from scratch", () => PrivateRuntimeFromScratchAsync().GetAwaiter().GetResult());
                RunOnDispatcher("integration: module + real backend", IntegrationAsync);
            }

            Console.WriteLine($"{_passed} passed, {_failed} failed");
            return _failed == 0 ? 0 : 1;
        }

        // ── unit ──

        private static void RegistrableDomain()
        {
            Equal("youtube.com", CookieStore.RegistrableDomain("www.youtube.com"));
            Equal("youtube.com", CookieStore.RegistrableDomain(".youtube.com"));
            Equal("globo.com.br", CookieStore.RegistrableDomain("g1.globo.com.br"));
            Equal("x.com", CookieStore.RegistrableDomain("x.com"));
            Equal("bbc.co.uk", CookieStore.RegistrableDomain("www.bbc.co.uk"));
        }

        private static void CookieImport()
        {
            string dir = TempDir();
            string txt = Path.Combine(dir, "cookies.txt");
            File.WriteAllText(txt, "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tabc\n" +
                                   "#HttpOnly_.www.youtube.com\tTRUE\t/\tTRUE\t1999999999\tHSID\tdef\n" +
                                   ".instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\tghi\n# comment\n\n", Encoding.UTF8);
            var store = new CookieStore(dir);
            IReadOnlyList<string> sites = store.Import(txt);
            True(sites.Contains("youtube.com") && sites.Contains("instagram.com") && sites.Count == 2, "sites: " + string.Join(",", sites));
            IReadOnlyList<CookieSite> list = store.List();
            Equal(2, list.First(s => s.Domain == "youtube.com").Count);
            store.Delete("instagram.com");
            Equal(1, store.List().Count);
        }

        private static void CookieFromBrowser()
        {
            string dir = TempDir();
            var store = new CookieStore(dir);
            int count = store.SaveFromBrowser("www.youtube.com", new[]
            {
                new Dictionary<string, object> { ["name"] = "SID", ["value"] = "v1", ["domain"] = ".youtube.com", ["path"] = "/", ["secure"] = true, ["hostOnly"] = false, ["httpOnly"] = false, ["expirationDate"] = 1999999999.5 },
                new Dictionary<string, object> { ["name"] = "PREF", ["value"] = "v2", ["domain"] = "www.youtube.com", ["path"] = "/", ["secure"] = false, ["hostOnly"] = true, ["httpOnly"] = true },
            });
            Equal(2, count);
            string[] lines = File.ReadAllLines(Path.Combine(dir, "cookies", "youtube.com.txt"));
            True(lines.Contains(".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tv1"), "secure domain cookie line");
            True(lines.Contains("#HttpOnly_www.youtube.com\tFALSE\t/\tFALSE\t0\tPREF\tv2"), "host-only httpOnly line");
        }

        private static void AudioFormatPerSite()
        {
            string dir = TempDir();
            var store = new PreferencesStore(dir);
            Preferences prefs = store.Load();
            True(!prefs.SaveThumbnail, "the cover is not saved as a file by default");
            Equal(false, (bool)prefs.ToBackendConfig()["salvar_capa"]);
            Equal(string.Empty, prefs.AudioFormatFor("https://soundcloud.com/forss/flickermood"));
            True(prefs.SetSiteAudioFormat("https://soundcloud.com/forss", "MP3"), "site from a page URL");
            True(!prefs.SetSiteAudioFormat("not a site", "mp3"), "not a site");
            Equal("mp3", prefs.AudioFormatFor("https://m.soundcloud.com/forss/flickermood?in=x"));
            Equal(string.Empty, prefs.AudioFormatFor("https://bandcamp.com/x"));
            prefs.AudioFormatSites["bad site!"] = "mp3";
            prefs.AudioFormatSites["vimeo.com"] = "exe";
            store.Save(prefs);
            Preferences back = store.Load();
            Equal(1, back.AudioFormatSites.Count);
            Equal("mp3", back.AudioFormatFor("https://soundcloud.com/a/b"));
            back.SetSiteAudioFormat("soundcloud.com", string.Empty); // "Perguntar sempre"
            Equal(0, back.AudioFormatSites.Count);

            // whether the extension asks: only when the download comes out as audio
            var p = new Preferences();
            True(CachalotModule.WillBeAudio(p, "https://soundcloud.com/a/b", "https://soundcloud.com/a/b", null), "music site");
            True(!CachalotModule.WillBeAudio(p, "https://www.youtube.com/watch?v=1", "https://www.youtube.com/watch?v=1", null), "video page");
            True(CachalotModule.WillBeAudio(p, "https://www.youtube.com/watch?v=1", "https://www.youtube.com/watch?v=1", "audio"), "Só áudio");
            True(!CachalotModule.WillBeAudio(p, "https://soundcloud.com/a/b", "https://soundcloud.com/a/b", "video"), "asked video");
            p.Rules.Add(new Rule { Value = "youtube.com", Mode = Modes.Audio });
            True(CachalotModule.WillBeAudio(p, "https://www.youtube.com/watch?v=1", "https://www.youtube.com/watch?v=1", null), "audio rule");
            p.Mode = Modes.Audio;
            True(CachalotModule.WillBeAudio(p, "https://vimeo.com/1", "https://vimeo.com/1", null), "page in audio mode");
        }

        private static void PreferencesRoundTrip()
        {
            string dir = TempDir();
            var store = new PreferencesStore(dir);
            Preferences prefs = store.Load();
            Equal(8, prefs.BridgeCode.Length);
            True(prefs.BridgeCode.All(c => "ABCDEFGHJKLMNPQRSTUVWXYZ23456789".IndexOf(c) >= 0), "code alphabet");
            prefs.Mode = Modes.Audio;
            prefs.AudioFormat = "mp3";
            prefs.MaxConcurrent = 99;
            Equal(TransientFormats.Ask, prefs.TransientFormat);
            prefs.TransientFormat = "FLAC";
            prefs.Rules.Add(new Rule { Value = "soundcloud.com", Folder = @"C:\Musica", Mode = Modes.Audio });
            prefs.Channels.Add(new Channel { Url = "https://www.youtube.com/@x", IntervalMinutes = 1 });
            store.Save(prefs);
            Preferences back = new PreferencesStore(dir).Load();
            True(!back.NeedsSave && !File.ReadAllText(store.FilePath).Contains("NeedsSave"), "loaded code is kept and the flag is not persisted");
            var module = new CachalotModule();
            string fresh = TempDir();
            module.Initialize(new TestContext(fresh));
            string code = module.Prefs.BridgeCode;
            module.Dispose();
            var again = new CachalotModule();
            again.Initialize(new TestContext(fresh));
            Equal(code, again.Prefs.BridgeCode);
            again.Dispose();
            Equal(Modes.Audio, back.Mode);
            Equal("mp3", back.AudioFormat);
            Equal("flac", back.TransientFormat);

            // Build from before the per-install check: its "offered" flag (set even when skipped) must not block a reinstall.
            string legacy = TempDir();
            File.WriteAllText(Path.Combine(legacy, "settings.json"), "{\"BridgeCode\":\"ABCD2345\",\"ExtensionOffered\":true}");
            Preferences old = new PreferencesStore(legacy).Load();
            True(!old.ExtensionPromptShown && old.ExtensionCheckedInstall == string.Empty && old.BridgeCode == "ABCD2345", "legacy ExtensionOffered ignored");
            Equal(TransientFormats.Ask, TransientFormats.Normalize("ogg"));
            Equal(prefs.BridgeCode, back.BridgeCode);
            Equal(15, back.Channels[0].IntervalMinutes);
            Dictionary<string, object> config = back.ToBackendConfig();
            Equal(10, (int)config["simultaneos"]);
            Equal("audio", (string)config["modo"]);
            Equal(1, ((List<object>)config["regras"]).Count);
        }

        private static void CookieSwitches()
        {
            // Defaults, and a settings.json from before the switches (missing or null list).
            var fresh = new Preferences();
            fresh.Normalize();
            True(fresh.CookiesEnabled && fresh.CookiesDisabledSites.Count == 0, "defaults: on, no site off");
            string legacy = TempDir();
            File.WriteAllText(Path.Combine(legacy, "settings.json"), "{\"BridgeCode\":\"ABCD2345\",\"CookiesDisabledSites\":null}");
            Preferences old = new PreferencesStore(legacy).Load();
            True(old.CookiesEnabled && old.CookiesDisabledSites != null && old.CookiesDisabledSites.Count == 0, "null list from an old settings.json");

            // Normalize: registrable domain, lower case, trimmed, no duplicates or junk.
            var prefs = new Preferences
            {
                CookiesDisabledSites = new List<string> { " Instagram.com ", "https://www.instagram.com/p/abc", "music.youtube.com", "", "localhost", "a b.com", "www.bbc.co.uk:443" },
            };
            prefs.Normalize();
            Equal("bbc.co.uk,instagram.com,youtube.com", string.Join(",", prefs.CookiesDisabledSites));
            Equal("instagram.com", Preferences.NormalizeSite("user:pw@cdn.instagram.com:8080/x"));
            Equal(string.Empty, Preferences.NormalizeSite("not a site"));

            // Matching: host, parent domains and the site's aliases.
            True(!prefs.CookiesAllowedFor("www.instagram.com"), "host under a disabled site");
            True(!prefs.CookiesAllowedFor("instagram.com"), "the site itself");
            True(!prefs.CookiesAllowedFor("youtu.be"), "alias of a disabled site");
            True(prefs.CookiesAllowedFor("notinstagram.com"), "suffix without a dot does not match");
            True(prefs.CookiesAllowedFor("vimeo.com"), "other sites keep their cookies");
            var x = new Preferences { CookiesDisabledSites = new List<string> { "x.com" } };
            True(!x.CookiesAllowedFor("mobile.twitter.com"), "twitter.com follows x.com");
            True(prefs.SetSiteCookies("www.instagram.com", true) && prefs.CookiesAllowedFor("instagram.com"), "turned back on");
            True(prefs.SetSiteCookies("vimeo.com", false) && !prefs.CookiesAllowedFor("player.vimeo.com"), "turned off");
            True(!prefs.SetSiteCookies("nada", false), "not a site");
            prefs.CookiesEnabled = false;
            True(!prefs.CookiesAllowedFor("example.com"), "global switch off");

            // Backend keys and persistence.
            Dictionary<string, object> config = prefs.ToBackendConfig();
            Equal(false, (bool)config["cookies_ativos"]);
            Equal("bbc.co.uk,vimeo.com,youtube.com", string.Join(",", ((List<object>)config["cookies_sites_off"]).Cast<string>()));
            string dir = TempDir();
            var store = new PreferencesStore(dir);
            store.Save(prefs);
            Preferences back = store.Load();
            True(!back.CookiesEnabled && back.CookiesDisabledSites.SequenceEqual(prefs.CookiesDisabledSites), "round trip");

            // The extension's cookies are not saved for a disabled site (POST /cookies answers 0).
            var module = new CachalotModule();
            string data = TempDir();
            module.Initialize(new TestContext(data));
            try
            {
                DownloadService service = module.Service;
                var cookie = new[] { new Dictionary<string, object> { ["name"] = "sessionid", ["value"] = "v", ["domain"] = ".instagram.com", ["path"] = "/" } };
                service.Prefs.SetSiteCookies("instagram.com", false);
                Equal(0, service.SaveBrowserCookies("www.instagram.com", cookie));
                True(!File.Exists(Path.Combine(data, "cookies", "instagram.com.txt")), "nothing written for a disabled site");
                service.Prefs.SetSiteCookies("instagram.com", true);
                service.Prefs.CookiesEnabled = false;
                Equal(0, service.SaveBrowserCookies("www.instagram.com", cookie));
                service.Prefs.CookiesEnabled = true;
                Equal(1, service.SaveBrowserCookies("www.instagram.com", cookie));
            }
            finally
            {
                module.Dispose();
            }
        }

        /// <summary>The state.json VDGET 1.1.0 left behind (legacy "Quality", no "Unfinished").</summary>
        private static async Task LegacyStateAsync()
        {
            string data = TempDir();
            File.WriteAllText(Path.Combine(data, "state.json"),
                "{\"Folders\":[\"I:\\\\Downloads\"],\"Folder\":\"I:\\\\Downloads\",\"Quality\":\"audio\",\"Draft\":\"\",\"OldestFirst\":false,\"History\":[]}");
            var module = new CachalotModule();
            module.Initialize(new TestContext(data));
            try
            {
                // The page needs the host theme, as in the DevHost.
                var app = System.Windows.Application.Current ?? new System.Windows.Application { ShutdownMode = System.Windows.ShutdownMode.OnExplicitShutdown };
                app.Resources.MergedDictionaries.Add(new System.Windows.ResourceDictionary { Source = new Uri("pack://application:,,,/SwissTechKnife.Sdk;component/Theme/Theme.xaml") });
                True(module.CreateView() != null, "page created");
                DownloadService service = module.Service;
                Equal(Modes.Audio, service.Prefs.Mode);
                Equal("I:\\Downloads", service.State.Folder);
                await Task.Delay(1500);
                string state = File.ReadAllText(Path.Combine(data, "state.json"));
                True(state.Contains("\"Quality\":null") && !state.Contains("\"Quality\":\"audio\""), "legacy quality cleared in state.json");
                True(File.ReadAllText(Path.Combine(data, "settings.json")).Contains("\"Mode\":\"audio\""), "mode migrated to settings.json");
            }
            finally
            {
                module.Dispose();
            }
        }

        private static void ItemDetail()
        {
            var item = new DownloadItem { Platform = "YouTube", Status = Statuses.Downloading, Progress = 46.3, Downloaded = "10MiB", Total = "20MiB", Speed = "1MiB/s", Eta = "00:10" };
            Equal("YouTube · 46,3% · 10MiB de 20MiB · 1MiB/s · faltam 00:10", item.Detail);
            item.Status = Statuses.Pending;
            item.Attempt = 2;
            item.Hint = "O site limitou os pedidos por agora.";
            Equal("YouTube · Nova tentativa em instantes (2ª) · O site limitou os pedidos por agora.", item.Detail);
            item.Status = Statuses.Paused;
            Equal("YouTube · Pausado em 46%", item.Detail);
            True(item.IsActive && !item.CanPause && item.IsPaused, "paused flags");
            item.Status = Statuses.Downloading;
            item.Pausing = true;
            Equal("YouTube · Pausando…", item.Detail);
            item.Status = Statuses.Error;
            item.Error = "Conteúdo privado.";
            Equal("YouTube · Conteúdo privado. · O site limitou os pedidos por agora.", item.Detail);
            var gallery = new DownloadItem { Platform = "wallhaven.cc", Engine = "galeria", Status = Statuses.Done, Files = 3 };
            True(gallery.Detail.EndsWith("3 arquivos"), gallery.Detail);
        }

        private static void ClipSectionParsing()
        {
            ClipSection json = ClipSection.FromJson(new Dictionary<string, object> { ["start"] = 12.5m, ["end"] = "40" });
            True(json != null && json.Start == 12.5 && json.End == 40, "from the extension");
            True(ClipSection.FromJson(new Dictionary<string, object> { ["start"] = 5, ["end"] = 5.05 }) == null, "too short");
            True(ClipSection.FromJson(new Dictionary<string, object> { ["start"] = "x", ["end"] = 9 }) == null, "not a number");
            True(ClipSection.FromJson(new Dictionary<string, object> { ["start"] = true, ["end"] = 9 }) == null, "bool");
            True(ClipSection.FromJson("1-2") == null, "not an object");
            ClipSection negative = ClipSection.From(-4, 3);
            True(negative != null && negative.Start == 0 && negative.End == 3, "start clamped to 0");
            ClipSection backend = ClipSection.FromBackend(new object[] { 1, 2.25m });
            True(backend != null && backend.Start == 1 && backend.End == 2.25, "from the backend");
            True(ClipSection.FromBackend(null) == null, "whole video");
            Dictionary<string, object> sent = json.ToBackend();
            Equal(12.5, (double)sent["inicio"]);
            Equal(40.0, (double)sent["fim"]);
            var serializer = new System.Web.Script.Serialization.JavaScriptSerializer();
            HistoryRecord back = serializer.Deserialize<HistoryRecord>(serializer.Serialize(new HistoryRecord { Url = "u", Section = json }));
            True(back.Section != null && back.Section.Start == 12.5 && back.Section.End == 40, "state.json round trip");
            True(ClipSection.Sanitize(new ClipSection { Start = 9, End = 1 }) == null, "hand-edited state.json");
        }

        private static void ClipboardLink()
        {
            Equal("https://youtu.be/abc", ClipboardLinks.First("veja isso: https://youtu.be/abc."));
            Equal("magnet:?xt=urn:btih:123&dn=Linux+ISO", ClipboardLinks.First("magnet:?xt=urn:btih:123&dn=Linux+ISO"));
            Equal(null, ClipboardLinks.First("só texto"));
            Equal("Torrent: Linux ISO", ClipboardLinks.Short("magnet:?xt=urn:btih:123&dn=Linux+ISO"));
            Equal("youtube.com/watch?v=jNQXAC9IVRw", ClipboardLinks.Short("https://www.youtube.com/watch?v=jNQXAC9IVRw"));
        }

        private static async Task BridgeAsync()
        {
            BridgeDownload received = null;
            int shown = 0;
            var bridge = new LocalBridge(() => "ABCD2345", "9.9.9", new ConsoleLog())
            {
                DownloadRequested = d =>
                {
                    received = d;
                    return Task.FromResult(d.Urls.Count);
                },
                CookiesReceived = (domain, cookies) => cookies.Count,
                OpenFolderRequested = id => id == "done-1",
                ShowRequested = () => shown++,
                CancelRequested = id => id == "run-1",
            };
            bridge.Start();
            try
            {
                True(bridge.IsRunning, "listening");
                string root = "http://127.0.0.1:" + bridge.Port;
                using (var http = new HttpClient())
                {
                    HttpResponseMessage ping = await http.GetAsync(root + "/ping");
                    string pingBody = await ping.Content.ReadAsStringAsync();
                    True(ping.StatusCode == HttpStatusCode.OK && pingBody.Contains("\"paired\":false") && pingBody.Contains("cachalot"), pingBody);
                    True(pingBody.Contains("\"features\":[\"section\"]"), "ping lists the clip feature: " + pingBody);

                    string body = "{\"urls\":[\"https://www.youtube.com/watch?v=x\",\"javascript:alert(1)\"],\"mode\":\"audio\",\"pageUrl\":\"https://www.youtube.com/watch?v=x\"," +
                                  "\"headers\":{\"Referer\":\"https://www.youtube.com/\"},\"cookies\":[{\"name\":\"SID\",\"value\":\"1\",\"domain\":\".youtube.com\"}]," +
                                  "\"section\":{\"start\":12.5,\"end\":40}}";
                    HttpResponseMessage noAuth = await http.PostAsync(root + "/download", new StringContent(body, Encoding.UTF8, "application/json"));
                    Equal(HttpStatusCode.Unauthorized, noAuth.StatusCode);

                    var fromSite = new HttpRequestMessage(HttpMethod.Post, root + "/download") { Content = new StringContent(body, Encoding.UTF8, "application/json") };
                    fromSite.Headers.Add("Authorization", "Bearer ABCD2345");
                    fromSite.Headers.Add("Origin", "https://evil.example");
                    Equal(HttpStatusCode.Forbidden, (await http.SendAsync(fromSite)).StatusCode);

                    var preflight = new HttpRequestMessage(HttpMethod.Options, root + "/download");
                    preflight.Headers.Add("Origin", "chrome-extension://abcdefghijklmnop");
                    HttpResponseMessage options = await http.SendAsync(preflight);
                    Equal(HttpStatusCode.NoContent, options.StatusCode);
                    True(options.Headers.TryGetValues("Access-Control-Allow-Origin", out IEnumerable<string> allow) && allow.First() == "chrome-extension://abcdefghijklmnop", "CORS origin echoed");

                    var good = new HttpRequestMessage(HttpMethod.Post, root + "/download") { Content = new StringContent(body, Encoding.UTF8, "application/json") };
                    good.Headers.Add("Authorization", "Bearer abcd-2345");
                    good.Headers.Add("Origin", "chrome-extension://abcdefghijklmnop");
                    HttpResponseMessage accepted = await http.SendAsync(good);
                    Equal(HttpStatusCode.Accepted, accepted.StatusCode);
                    True(received != null && received.Urls.Count == 1 && received.Mode == "audio" && received.Cookies.Count == 1 &&
                         (string)received.Headers["Referer"] == "https://www.youtube.com/", "parsed request");
                    True(received.Section != null && received.Section.Start == 12.5 && received.Section.End == 40, "clip section");

                    Func<string, string, Task<HttpStatusCode>> openFolder = async (json, auth) =>
                    {
                        var request = new HttpRequestMessage(HttpMethod.Post, root + "/open-folder") { Content = new StringContent(json, Encoding.UTF8, "application/json") };
                        if (auth != null)
                        {
                            request.Headers.Add("Authorization", auth);
                        }
                        request.Headers.Add("Origin", "chrome-extension://abcdefghijklmnop");
                        return (await http.SendAsync(request)).StatusCode;
                    };
                    Equal(HttpStatusCode.Unauthorized, await openFolder("{\"id\":\"done-1\"}", null));
                    Equal(HttpStatusCode.OK, await openFolder("{\"id\":\"done-1\"}", "Bearer ABCD2345"));
                    Equal(HttpStatusCode.NotFound, await openFolder("{\"id\":\"other\"}", "Bearer ABCD2345"));
                    Equal(HttpStatusCode.BadRequest, await openFolder("{}", "Bearer ABCD2345"));

                    Func<string, Task<HttpStatusCode>> show = async auth =>
                    {
                        var request = new HttpRequestMessage(HttpMethod.Post, root + "/show") { Content = new StringContent("{}", Encoding.UTF8, "application/json") };
                        if (auth != null)
                        {
                            request.Headers.Add("Authorization", auth);
                        }
                        request.Headers.Add("Origin", "chrome-extension://abcdefghijklmnop");
                        return (await http.SendAsync(request)).StatusCode;
                    };
                    Equal(HttpStatusCode.Unauthorized, await show(null));
                    Equal(HttpStatusCode.OK, await show("Bearer ABCD2345"));
                    Equal(1, shown);

                    var cancel = new HttpRequestMessage(HttpMethod.Post, root + "/cancel") { Content = new StringContent("{\"id\":\"run-1\"}", Encoding.UTF8, "application/json") };
                    cancel.Headers.Add("Authorization", "Bearer ABCD2345");
                    cancel.Headers.Add("Origin", "chrome-extension://abcdefghijklmnop");
                    Equal(HttpStatusCode.OK, (await http.SendAsync(cancel)).StatusCode);
                    Equal(HttpStatusCode.NotFound, await openFolder("{\"id\":\"run-1\"}", "Bearer ABCD2345"));

                    // Transient mode: JSON operations go to the module, the PCM comes back as raw bytes.
                    string transientOp = null;
                    Dictionary<string, object> transientBody = null;
                    bridge.TransientRequested = (op, b) =>
                    {
                        transientOp = op;
                        transientBody = b;
                        return Task.FromResult(new BridgeReply(200, new Dictionary<string, object> { ["ok"] = true, ["state"] = "pronto" }));
                    };
                    bridge.TransientPcmRequested = id => Task.FromResult(id == "job-1" ? new byte[] { 1, 2, 3, 4 } : null);
                    Func<string, string, string, Task<HttpResponseMessage>> transient = (path, json, auth) =>
                    {
                        var request = new HttpRequestMessage(HttpMethod.Post, root + "/transient/" + path) { Content = new StringContent(json, Encoding.UTF8, "application/json") };
                        if (auth != null)
                        {
                            request.Headers.Add("Authorization", auth);
                        }
                        request.Headers.Add("Origin", "chrome-extension://abcdefghijklmnop");
                        return http.SendAsync(request);
                    };
                    Equal(HttpStatusCode.Unauthorized, (await transient("prepare", "{\"url\":\"https://a/b\"}", null)).StatusCode);
                    HttpResponseMessage prepared = await transient("prepare", "{\"url\":\"https://a/b\",\"title\":\"T\"}", "Bearer ABCD2345");
                    Equal(HttpStatusCode.OK, prepared.StatusCode);
                    True(transientOp == "prepare" && (string)transientBody["title"] == "T" && (await prepared.Content.ReadAsStringAsync()).Contains("\"state\":\"pronto\""), "transient prepare forwarded");
                    Equal(HttpStatusCode.NotFound, (await transient("delete", "{}", "Bearer ABCD2345")).StatusCode);
                    Equal(HttpStatusCode.OK, (await transient("format", "{}", "Bearer ABCD2345")).StatusCode);
                    Equal("format", transientOp);
                    HttpResponseMessage pcm = await transient("pcm", "{\"id\":\"job-1\"}", "Bearer ABCD2345");
                    Equal(HttpStatusCode.OK, pcm.StatusCode);
                    Equal("application/octet-stream", pcm.Content.Headers.ContentType.MediaType);
                    Equal("1,2,3,4", string.Join(",", await pcm.Content.ReadAsByteArrayAsync()));
                    Equal(HttpStatusCode.NotFound, (await transient("pcm", "{\"id\":\"other\"}", "Bearer ABCD2345")).StatusCode);
                    Equal(HttpStatusCode.BadRequest, (await transient("pcm", "{}", "Bearer ABCD2345")).StatusCode);
                    Equal(HttpStatusCode.OK, (await transient("pick", "{}", "Bearer ABCD2345")).StatusCode);
                    Equal("pick", transientOp);

                    // The editor page Chrome opens for a file of this PC: a plain page, no pairing, the query ignored.
                    HttpResponseMessage editor = await http.GetAsync(root + "/transient/editor?id=0123456789ab");
                    Equal(HttpStatusCode.OK, editor.StatusCode);
                    Equal("text/html", editor.Content.Headers.ContentType.MediaType);
                    True((await editor.Content.ReadAsStringAsync()).Contains("modo transiente"), "editor page text");
                    var editorFromSite = new HttpRequestMessage(HttpMethod.Get, root + "/transient/editor?id=0123456789ab");
                    editorFromSite.Headers.Add("Origin", "https://evil.example");
                    Equal(HttpStatusCode.Forbidden, (await http.SendAsync(editorFromSite)).StatusCode);
                }
            }
            finally
            {
                bridge.Dispose();
            }
        }

        /// <summary>Sends a request as raw text; the status code, or 0 when the bridge closed without answering.</summary>
        private static async Task<int> RawAsync(int port, string text)
        {
            using (var client = new TcpClient())
            {
                await client.ConnectAsync(IPAddress.Loopback, port);
                NetworkStream stream = client.GetStream();
                byte[] bytes = Encoding.ASCII.GetBytes(text);
                var answer = new MemoryStream();
                try
                {
                    await stream.WriteAsync(bytes, 0, bytes.Length);
                    await stream.CopyToAsync(answer);
                }
                catch (IOException)
                {
                }
                string head = Encoding.ASCII.GetString(answer.ToArray());
                return head.StartsWith("HTTP/1.1 ") ? int.Parse(head.Substring(9, 3)) : 0;
            }
        }

        private static async Task BridgeCallersAsync()
        {
            using (var bridge = new LocalBridge(() => "ABCD2345", "9.9.9", new ConsoleLog()))
            {
                bridge.Start();
                Func<string, string, string, Task<int>> call = (method, host, origin) => RawAsync(bridge.Port,
                    method + " /ping HTTP/1.1\r\n" + (host == null ? "" : "Host: " + host + "\r\n") + (origin == null ? "" : "Origin: " + origin + "\r\n") + "\r\n");
                string here = "127.0.0.1:" + bridge.Port;
                Equal(200, await call("GET", here, null));
                Equal(200, await call("GET", "localhost:" + bridge.Port, "chrome-extension://abcdefghijklmnop"));
                Equal(204, await call("OPTIONS", here, "chrome-extension://abcdefghijklmnop"));
                foreach (string origin in new[] { "null", "https://site.example", "http://127.0.0.1:8080", "file://", "moz-extension://x" })
                {
                    Equal(403, await call("GET", here, origin));
                    Equal(403, await call("OPTIONS", here, origin));
                }
                foreach (string host in new[] { "site.example:" + bridge.Port, "127.0.0.1.site.example", null })
                {
                    Equal(403, await call("GET", host, null));
                }
                True(LocalBridge.IsLoopbackHost("[::1]:47821") && LocalBridge.IsLoopbackHost("[::1]"), "IPv6 loopback");
            }
        }

        private static async Task BridgeConnectionsAsync()
        {
            using (var bridge = new LocalBridge(() => "ABCD2345", "9.9.9", new ConsoleLog()) { ReadTimeout = TimeSpan.FromSeconds(2) })
            {
                bridge.Start();
                string ping = "GET /ping HTTP/1.1\r\nHost: 127.0.0.1:" + bridge.Port + "\r\n\r\n";
                var idle = new List<TcpClient>();
                try
                {
                    for (int i = 0; i < LocalBridge.MaxConnections; i++)
                    {
                        var client = new TcpClient();
                        await client.ConnectAsync(IPAddress.Loopback, bridge.Port);
                        idle.Add(client);
                    }
                    await Task.Delay(300);
                    Equal(0, await RawAsync(bridge.Port, ping));
                    Task<int> closed = idle[0].GetStream().ReadAsync(new byte[1], 0, 1);
                    True(await Task.WhenAny(closed, Task.Delay(8000)) == closed, "a client that never sends its request is closed");
                    await Task.Delay(500);
                    Equal(200, await RawAsync(bridge.Port, ping));
                }
                finally
                {
                    idle.ForEach(c => c.Close());
                }
            }

            int calls = 0, accepted = 0;
            var stop = new CancellationTokenSource();
            Task loop = LocalBridge.AcceptLoopAsync(() =>
            {
                calls++;
                if (calls == 1) throw new SocketException(10054);
                if (calls == 2) return Task.FromResult(new TcpClient());
                throw new ObjectDisposedException("listener");
            }, client => { accepted++; client.Close(); }, stop.Token);
            True(await Task.WhenAny(loop, Task.Delay(5000)) == loop && accepted == 1, "one failed accept does not stop the bridge");
        }

        private static void OpenOnlyMedia()
        {
            foreach (string name in new[] { "a.mp4", "a.MP3", "a.jpg", "a.pdf" })
            {
                Equal(@"C:\d\" + name, DownloadService.OpenCommand(@"C:\d\" + name).FileName);
            }
            foreach (string name in new[] { "a.exe", "a.lnk", "a.bat", "a.html", "a.zip", "a", "a.mp4.exe" })
            {
                System.Diagnostics.ProcessStartInfo start = DownloadService.OpenCommand(@"C:\d\" + name);
                Equal("explorer.exe", start.FileName);
                Equal("/select,\"C:\\d\\" + name + "\"", start.Arguments);
            }
        }

        private static void ThumbnailFolders()
        {
            string dir = TempDir();
            string inside = Path.Combine(dir, "baixados", "galeria");
            string outside = Path.Combine(dir, "baixados-2");
            Directory.CreateDirectory(inside);
            Directory.CreateDirectory(outside);
            byte[] png = Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==");
            File.WriteAllBytes(Path.Combine(inside, "1.png"), png);
            File.WriteAllBytes(Path.Combine(outside, "1.png"), png);
            string folder = Path.Combine(dir, "baixados");
            True(ThumbnailLoader.LoadAsync(Path.Combine(inside, "1.png"), folder).Result != null, "file of the download");
            True(ThumbnailLoader.LoadAsync(Path.Combine(outside, "1.png"), folder).Result == null, "file elsewhere");
            True(ThumbnailLoader.LoadAsync("data:image/png;base64," + Convert.ToBase64String(png), folder).Result != null, "inline image");

            True(ThumbnailLoader.IsInside(@"c:\dados\x.jpg", @"D:\outra", @"C:\Dados\"), "second folder, any case");
            foreach (string path in new[] { @"\\host\d\x.jpg", "//host/d/x.jpg", @"\\?\C:\d\x.jpg", @"\\.\C:\d\x.jpg", @"\d\x.jpg", @"C:x.jpg",
                                            @"C:\d\..\x.jpg", @"C:\d\x.jpg:s", @"C:\d", "file:///C:/d/x.jpg", "x.jpg" })
            {
                True(!ThumbnailLoader.IsInside(path, @"C:\d", @"\\host\d"), "refused: " + path);
            }
        }

        /// <summary>The module's own BackendHost against the packaged backend: no network, and nothing is installed.</summary>
        private static async Task BackendConnectionAsync()
        {
            if (PythonLocator.FindReady() == null)
            {
                Console.WriteLine("   skipped: no Python with websockets and yt-dlp on this PC");
                return;
            }
            Environment.SetEnvironmentVariable("VDGET_AUTO_UPDATE", "0");
            Environment.SetEnvironmentVariable("VDGET_SNIFFER", "0");
            string data = TempDir();
            string downloads = Path.Combine(data, "baixados");
            Directory.CreateDirectory(downloads);
            var hostLog = new NullLog();
            var log = new RecentLog(hostLog, data);
            var done = new TaskCompletionSource<string>();
            var backend = new BackendHost(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "backend"), data, downloads, log);
            try
            {
                backend.MessageReceived += message =>
                {
                    if (message.TryGetValue("download", out object raw) && raw is Dictionary<string, object> download)
                    {
                        string status = Convert.ToString(download["status"]);
                        if (status == "concluido") done.TrySetResult(Convert.ToString(download["arquivo"]));
                        if (status == "erro") done.TrySetException(new Exception(Convert.ToString(download["erro"])));
                    }
                };
                using (var server = new RangeServer(200000, 10000000))
                {
                    True(await backend.SendAsync(new Dictionary<string, object>
                    {
                        ["acao"] = "adicionar", ["urls"] = new[] { server.Url("pacote.zip") }, ["destino"] = downloads,
                    }), "connected and sent");
                    True(await Task.WhenAny(done.Task, Task.Delay(60000)) == done.Task && File.Exists(await done.Task), "downloaded");
                }
                log.Flush();
            }
            finally
            {
                backend.Dispose();
                log.Dispose();
            }
            string printed = string.Join("\n", hostLog.Lines) + backend.LastError +
                string.Concat(Directory.GetFiles(data, "*.*").Select(f => File.ReadAllText(f)));
            True(printed.Contains("servidor em ws://") && !Regex.IsMatch(printed, "[0-9a-f]{64}"), "the access token is in no log");
            try { Directory.Delete(data, true); } catch (IOException) { }
        }

        // ── integration (real Python backend, real network) ──

        private static async Task IntegrationAsync()
        {
            string data = TempDir();
            string downloads = Path.Combine(data, "baixados");
            Directory.CreateDirectory(downloads);
            var context = new TestContext(data);
            var module = new CachalotModule();
            module.Initialize(context);
            module.Prefs.BridgeCode = "TEST2345";
            module.Start();
            try
            {
                DownloadService service = module.Service;
                service.RememberFolder(downloads);

                // 1) Page path: audio MP3 from YouTube.
                service.Prefs.Mode = Modes.Audio;
                service.Prefs.AudioFormat = "mp3";
                True(await service.AddAsync(new[] { "https://www.youtube.com/watch?v=jNQXAC9IVRw" }, downloads), "add sent");
                DownloadItem mp3 = await WaitFinished(service, i => i.Url.Contains("jNQXAC9IVRw"), TimeSpan.FromMinutes(4));
                True(mp3 != null && mp3.IsDone && File.Exists(mp3.FilePath) && mp3.FilePath.EndsWith(".mp3"), "mp3: " + mp3?.Detail + " " + mp3?.FilePath);
                Console.WriteLine("   mp3 → " + mp3?.FilePath);

                // 2) Extension path: POST /download through the bridge, video mode, with cookies.
                service.Prefs.Mode = Modes.Video;
                service.Prefs.VideoQuality = "360";
                using (var http = new HttpClient())
                {
                    var request = new HttpRequestMessage(HttpMethod.Post, "http://127.0.0.1:" + module.Bridge.Port + "/download")
                    {
                        Content = new StringContent("{\"urls\":[\"https://www.youtube.com/watch?v=jNQXAC9IVRw\"],\"mode\":\"video\",\"pageUrl\":\"https://www.youtube.com/watch?v=jNQXAC9IVRw\"," +
                                                    "\"cookies\":[{\"name\":\"PREF\",\"value\":\"f6=40000000\",\"domain\":\".youtube.com\",\"path\":\"/\",\"secure\":true}]}", Encoding.UTF8, "application/json"),
                    };
                    request.Headers.Add("Authorization", "Bearer TEST2345");
                    HttpResponseMessage response = await http.SendAsync(request);
                    Equal(HttpStatusCode.Accepted, response.StatusCode);
                }
                True(File.Exists(Path.Combine(data, "cookies", "youtube.com.txt")), "cookies saved for youtube.com");
                DownloadItem mp4 = await WaitFinished(service, i => i.Url.Contains("jNQXAC9IVRw") && i.Mode == Modes.Video, TimeSpan.FromMinutes(4));
                True(mp4 != null && mp4.IsDone && File.Exists(mp4.FilePath) && mp4.FilePath.EndsWith(".mp4"), "mp4: " + mp4?.Detail + " " + mp4?.FilePath);
                Console.WriteLine("   mp4 → " + mp4?.FilePath);

                // 3) Pause, resume and cancel a direct file (local throttled server: 40 MiB, ~1.6 MiB/s with 8 connections).
                using (var files = new RangeServer(40L * 1024 * 1024, 200 * 1024))
                {
                    await DirectFileAsync(service, downloads, files.Url("100Mb.dat"));
                }

                // 4) Channel check (first check only learns ids).
                object[] results = await service.CheckChannelsAsync(new[] { new Channel { Id = "c1", Url = "https://www.youtube.com/@NASA" } });
                var first = results?.OfType<Dictionary<string, object>>().FirstOrDefault();
                True(first != null && first.ContainsKey("ids") && ((object[])first["ids"]).Length > 5 && ((object[])first["novos"]).Length == 0, "channel seeded");
            }
            finally
            {
                module.Stop();
                module.Dispose();
            }
        }

        private static async Task DirectFileAsync(DownloadService service, string downloads, string url)
        {
            {
                True(await service.AddAsync(new[] { url }, downloads), "add direct");
                DownloadItem big = await WaitFor(service, i => i.Url.EndsWith("100Mb.dat") && i.Status == Statuses.Downloading && i.Progress > 3, TimeSpan.FromMinutes(3));
                True(big != null, "direct file started");
                if (big != null)
                {
                    service.Pause(big);
                    DownloadItem paused = await WaitFor(service, i => i == big && i.IsPaused, TimeSpan.FromSeconds(40));
                    True(paused != null, "paused: " + big.Detail);
                    double at = big.Progress;
                    await service.ResumeAsync(big);
                    DownloadItem resumed = await WaitFor(service, i => i == big && i.Status == Statuses.Downloading && i.Progress >= at - 1, TimeSpan.FromMinutes(1));
                    True(resumed != null, $"resumed from {at:0.0}% → {big.Progress:0.0}%");
                    service.Remove(big);
                    for (int i = 0; i < 40 && Directory.GetFiles(downloads, "100Mb.dat*").Any(); i++)
                    {
                        await Task.Delay(250);
                    }
                    True(!Directory.GetFiles(downloads, "100Mb.dat*").Any(), "partial files removed after cancel: " + string.Join(",", Directory.GetFiles(downloads, "100Mb*")));
                }
            }
        }

        private static int Serve(string data, string code, int seconds)
        {
            int exit = 2;
            Dispatcher dispatcher = Dispatcher.CurrentDispatcher;
            dispatcher.BeginInvoke(new Action(async () =>
            {
                var module = new CachalotModule();
                module.Initialize(new TestContext(data));
                module.Prefs.BridgeCode = code;
                string folder = Path.Combine(data, "baixados");
                Directory.CreateDirectory(folder);
                module.Service.RememberFolder(folder);
                module.Start();
                Console.WriteLine("SERVING 127.0.0.1:" + module.Bridge.Port);
                DownloadItem done = await WaitFor(module.Service, i => i.IsDone || i.IsError, TimeSpan.FromSeconds(seconds));
                Console.WriteLine(done == null ? "RESULT timeout" : $"RESULT {done.Status} mode={done.Mode} file={done.FilePath} detail={done.Detail}");
                exit = done != null && done.IsDone && File.Exists(done.FilePath) ? 0 : 1;
                module.Stop();
                module.Dispose();
                dispatcher.BeginInvokeShutdown(DispatcherPriority.Background);
            }));
            Dispatcher.Run();
            return exit;
        }

        private static async Task<DownloadItem> WaitFinished(DownloadService service, Func<DownloadItem, bool> match, TimeSpan timeout) =>
            await WaitFor(service, i => match(i) && (i.IsDone || i.IsError), timeout);

        private static async Task<DownloadItem> WaitFor(DownloadService service, Func<DownloadItem, bool> match, TimeSpan timeout)
        {
            DateTime deadline = DateTime.UtcNow + timeout;
            while (DateTime.UtcNow < deadline)
            {
                DownloadItem found = service.Active.Concat(service.Completed).FirstOrDefault(match);
                if (found != null)
                {
                    return found;
                }
                await Task.Delay(250);
            }
            return null;
        }

        private static void ChromeDetection()
        {
            string userData = TempDir();
            string folder = Path.Combine(TempDir(), "extensao-chrome");
            var probe = new ChromeProbe(userData);
            File.WriteAllText(Path.Combine(userData, "Local State"),
                "{\"profile\":{\"last_used\":\"Profile 2\",\"info_cache\":{\"Default\":{},\"Profile 2\":{}}}}");
            Directory.CreateDirectory(Path.Combine(userData, "Default"));
            Directory.CreateDirectory(Path.Combine(userData, "Profile 2"));

            ChromeState state = probe.Read(folder);
            True(state.Found && state.LastProfile == "Profile 2" && !state.DeveloperMode && !state.Installed, "fresh profiles: nothing on");

            // Synced profile: developer mode under account_values, in Secure Preferences.
            File.WriteAllText(Path.Combine(userData, "Profile 2", "Secure Preferences"),
                "{\"account_values\":{\"extensions\":{\"ui\":{\"developer_mode\":true}}},\"extensions\":{\"settings\":{}}}");
            True(probe.Read(folder).DeveloperMode, "developer mode from account_values");

            // Developer mode in another profile does not count; the extension in any profile does.
            File.WriteAllText(Path.Combine(userData, "Profile 2", "Secure Preferences"), "{\"extensions\":{\"settings\":{}}}");
            string escaped = folder.Replace("\\", "\\\\");
            File.WriteAllText(Path.Combine(userData, "Default", "Secure Preferences"),
                "{\"extensions\":{\"ui\":{\"developer_mode\":true},\"settings\":{" +
                "\"aaaa\":{\"location\":1,\"path\":\"" + escaped + "\"}," +
                "\"bbbb\":{\"location\":4,\"path\":\"" + escaped.ToLowerInvariant() + "\\\\\",\"disable_reasons\":[1]}}}}");
            state = probe.Read(folder);
            True(!state.DeveloperMode, "developer mode is read from the last used profile");
            True(state.Installed && state.InstalledProfiles.SequenceEqual(new[] { "Default" }), "unpacked from our folder (case and trailing slash ignored)");
            True(state.InstalledButDisabled, "disabled through disable_reasons");

            True(!new ChromeProbe(Path.Combine(userData, "missing")).Read(folder).Found, "no user data, no executable: not found");
        }

        private static void ExtensionInstall()
        {
            string bundle = TempDir();
            string target = Path.Combine(TempDir(), "extensao-chrome");
            File.WriteAllText(Path.Combine(bundle, "manifest.json"), "{\"version\":\"1\"}");
            Directory.CreateDirectory(Path.Combine(bundle, "src"));
            File.WriteAllText(Path.Combine(bundle, "src", "a.js"), "a");
            var installer = new ExtensionInstaller(bundle, target);
            True(installer.HasBundle && !installer.IsCopied, "bundle present, nothing copied yet");

            string hash = installer.BundleHash();
            installer.Install("ABCD2345", hash);
            True(installer.IsCopied && File.Exists(Path.Combine(target, "src", "a.js")), "copied");
            True(File.ReadAllText(Path.Combine(target, ExtensionInstaller.PairingFile)).Contains("ABCD2345"), "pairing file");
            string build1 = File.ReadAllText(Path.Combine(target, ExtensionInstaller.BuildFile));
            True(build1.Contains(hash.Substring(0, 12)), "build stamp carries the bundle hash");

            // New bundle: removed files go away, the pairing file stays, the stamp changes.
            File.Delete(Path.Combine(bundle, "src", "a.js"));
            File.WriteAllText(Path.Combine(bundle, "src", "b.js"), "b");
            string hash2 = installer.BundleHash();
            True(hash2 != hash, "hash follows the bundle");
            System.Threading.Thread.Sleep(1100);
            installer.Install("ABCD2345", hash2);
            True(!File.Exists(Path.Combine(target, "src", "a.js")) && File.Exists(Path.Combine(target, "src", "b.js")), "mirrored");
            True(File.ReadAllText(Path.Combine(target, ExtensionInstaller.BuildFile)) != build1, "new stamp");

            installer.WritePairing("WXYZ6789");
            True(File.ReadAllText(Path.Combine(target, ExtensionInstaller.PairingFile)).Contains("WXYZ6789"), "new code written");
        }

        // ── python runtime ──

        private static void ProcessRunnerNeverHangs()
        {
            // A prompt waiting on stdin gets EOF instead of blocking (py.exe / install manager asking y/N).
            var watch = System.Diagnostics.Stopwatch.StartNew();
            ProcessRunner.Result prompt = ProcessRunner.Run("cmd.exe", "/c set /p answer=Install? & echo after", TimeSpan.FromSeconds(20));
            True(!prompt.TimedOut && watch.Elapsed < TimeSpan.FromSeconds(10), "prompt answered by EOF");
            True(prompt.Output.Contains("after"), "output captured");

            watch.Restart();
            ProcessRunner.Result stuck = ProcessRunner.Run("ping.exe", "-n 30 127.0.0.1", TimeSpan.FromSeconds(2));
            True(stuck.TimedOut && !stuck.Ok, "stuck process reported as timed out");
            True(watch.Elapsed < TimeSpan.FromSeconds(12), "stuck process killed near the timeout");

            ProcessRunner.Result missing = ProcessRunner.Run(@"C:\nope\python.exe", "-V", TimeSpan.FromSeconds(5));
            True(!missing.Ok && !missing.TimedOut, "missing executable is a plain failure");
        }

        private static void LocatorCandidates()
        {
            True(PythonLocator.IsAlias(@"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe"), "WindowsApps is an alias");
            True(PythonLocator.Candidates().All(c => !PythonLocator.IsAlias(c) && File.Exists(c)), "candidates are real files, no aliases");
            Equal(314, PythonLocator.VersionOf("3.14-64"));
            Equal(313, PythonLocator.VersionOf("Python313"));
            Equal(315, PythonLocator.VersionOf("pythoncore-3.15-64"));
            Equal(0, PythonLocator.VersionOf("PythonCore"));
            True(PrivateRuntime.PthContents().Contains("import site") && PrivateRuntime.PthContents().Contains(@"Lib\site-packages"),
                "._pth enables site-packages");
        }

        private static async Task RuntimeDownloadHashAsync()
        {
            string dir = TempDir();
            string target = Path.Combine(dir, "python.zip");
            using (var server = new RangeServer(64 * 1024, int.MaxValue))
            {
                string reason = null;
                try
                {
                    await PrivateRuntime.DownloadAsync(server.Url("python.zip"), target, new string('0', 64), p => { }, l => { }, CancellationToken.None);
                }
                catch (InvalidOperationException error)
                {
                    reason = error.Message;
                }
                True(reason != null && reason.Contains("corrompido"), "wrong hash rejected");
                True(!File.Exists(target) && !File.Exists(target + ".partial"), "nothing left behind");
            }
            string unreachable = null;
            try
            {
                await PrivateRuntime.DownloadAsync("http://127.0.0.1:1/x.zip", target, new string('0', 64), p => { }, l => { }, CancellationToken.None);
            }
            catch (InvalidOperationException error)
            {
                unreachable = error.Message;
            }
            True(unreachable != null && unreachable.StartsWith("Sem acesso"), "offline gives a readable reason");
        }

        private static async Task PrivateRuntimeFromScratchAsync()
        {
            string dir = TempDir();
            var runtime = new PrivateRuntime(dir);
            True(!runtime.IsReady, "starts empty");
            var steps = new List<string>();
            string python = await runtime.EnsureAsync(steps.Add, l => { }, CancellationToken.None);
            True(runtime.IsReady && File.Exists(python), "runtime ready");
            True(steps.Any(s => s.StartsWith("Baixando o Python")) && steps.Any(s => s.StartsWith("Instalando o yt-dlp")), "progress reported");
            ProcessRunner.Result check = ProcessRunner.Run(python, PythonLocator.ReadyCheck, TimeSpan.FromSeconds(60));
            True(check.Ok, "websockets + yt-dlp import");
            True(!Directory.EnumerateFiles(Path.Combine(dir, "python", "downloads")).Any(), "downloads cleaned up");
            try { Directory.Delete(dir, true); } catch (IOException) { }
        }

        private sealed class NullLog : IModuleLog
        {
            public readonly List<string> Lines = new List<string>();
            public void Info(string message) => Lines.Add(message);
            public void Warn(string message) => Lines.Add(message);
            public void Error(string message, Exception exception) => Lines.Add(message);
        }

        private static void RecentLogWindow()
        {
            string data = TempDir();
            DateTime clock = new DateTime(2026, 11, 30, 10, 0, 0);
            var host = new NullLog();
            var log = new RecentLog(host, data, () => clock, autoFlush: false);
            log.Info("old line");
            clock = clock.AddMinutes(4);
            log.Record("backend", "pip: Collecting yt-dlp\nsecond line");
            log.Warn("recent warning");
            True(host.Lines.Count == 2 && host.Lines.Contains("old line"), "module log still reaches the host");
            True(log.Snapshot().Count == 4, "everything inside 5 minutes kept");

            clock = clock.AddMinutes(2); // "old line" is now 6 minutes old
            List<string> lines = log.Snapshot();
            True(lines.Count == 3 && !lines.Any(l => l.Contains("old line")), "older than 5 minutes dropped");
            True(lines.Any(l => l.Contains("[backend] second line")), "multi-line text split, source tagged");

            log.Flush();
            log.Dispose();
            var next = new RecentLog(host, data, () => clock, autoFlush: false); // restart (or after a crash)
            True(File.ReadAllText(next.PreviousFile).Contains("recent warning"), "previous session kept on disk");
            next.Record("state", "Stopped -> Preparing");

            File.WriteAllText(Path.Combine(data, "backend.log"), "[*] Cachalot · servidor em ws://127.0.0.1:1\n");
            string export = Path.Combine(data, "diag.txt");
            using (new FileStream(Path.Combine(data, "backend.log"), FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite))
            {
                next.Export(export, "Cachalot 2.7.1 · header", data); // backend.log open for writing, like a live backend
            }
            string text = File.ReadAllText(export);
            True(text.Contains("Cachalot 2.7.1 · header") && text.Contains("Stopped -> Preparing"), "header and current minutes");
            True(text.Contains("recent warning") && text.Contains("servidor em ws://"), "previous session and backend.log tail");
            next.Dispose();
        }

        // ── tiny harness ──

        private static void Run(string name, Action test)
        {
            try
            {
                test();
                _passed++;
                Console.WriteLine("PASS " + name);
            }
            catch (Exception error)
            {
                _failed++;
                Console.WriteLine("FAIL " + name + ": " + error.Message);
            }
        }

        private static void RunOnDispatcher(string name, Func<Task> test)
        {
            Dispatcher dispatcher = Dispatcher.CurrentDispatcher;
            dispatcher.BeginInvoke(new Action(async () =>
            {
                try
                {
                    await test();
                    _passed++;
                    Console.WriteLine("PASS " + name);
                }
                catch (Exception error)
                {
                    _failed++;
                    Console.WriteLine("FAIL " + name + ": " + error.Message);
                }
                finally
                {
                    dispatcher.BeginInvokeShutdown(DispatcherPriority.Background);
                }
            }));
            Dispatcher.Run();
        }

        private static void Equal<T>(T expected, T actual)
        {
            if (!EqualityComparer<T>.Default.Equals(expected, actual))
            {
                throw new Exception($"expected «{expected}», got «{actual}»");
            }
        }

        private static void True(bool condition, string what)
        {
            if (!condition)
            {
                throw new Exception(what);
            }
            Console.WriteLine("   ok " + what);
        }

        private static string TempDir()
        {
            string dir = Path.Combine(Path.GetTempPath(), "cachalot-test-" + Guid.NewGuid().ToString("N").Substring(0, 8));
            Directory.CreateDirectory(dir);
            return dir;
        }
    }

    internal sealed class ConsoleLog : IModuleLog
    {
        public void Info(string message) => Console.WriteLine("   [info] " + message);
        public void Warn(string message) => Console.WriteLine("   [warn] " + message);
        public void Error(string message, Exception exception = null) => Console.WriteLine("   [error] " + message + " " + exception?.Message);
    }

    internal sealed class TestContext : IModuleContext
    {
        public TestContext(string data)
        {
            DataDirectory = data;
            Dispatcher = Dispatcher.CurrentDispatcher;
        }

        public string ModuleId => "vd-get";
        public Version ModuleVersion => typeof(CachalotModule).Assembly.GetName().Version;
        public Version HostVersion => new Version(0, 5, 3);
        public string InstallDirectory => AppDomain.CurrentDomain.BaseDirectory;
        public string DataDirectory { get; }
        public Dispatcher Dispatcher { get; }
        public IModuleLog Log { get; } = new ConsoleLog();
        public void Notify(string message, NotificationKind kind = NotificationKind.Info) => Console.WriteLine($"   [toast {kind}] {message}");
        public void ShowModulePage() { }
    }
}
