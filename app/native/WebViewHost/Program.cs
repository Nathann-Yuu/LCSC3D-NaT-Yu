// Minimal WebView2 child-window host for the LCSC3D preview pages.
// Protocol: UTF-8 JSON lines on stdin/stdout. One host process hosts one page.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Lcsc3dWebViewHost
{
    static class NativeMethods
    {
        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr SetParent(IntPtr child, IntPtr parent);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("user32.dll")]
        public static extern bool IsWindow(IntPtr hwnd);

        public static readonly IntPtr DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = new IntPtr(-4);
    }

    sealed class HostForm : Form
    {
        private readonly IntPtr parentHandle;
        private readonly string userDataFolder;
        private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue, RecursionLimit = 256 };
        private readonly object outputLock = new object();
        private WebView2 view;
        private CoreWebView2Environment environment;
        private CoreWebView2 core;
        private bool initialized;
        private bool initStarted;
        private bool shuttingDown;
        private string lastHtml;
        private int pendingNavigation;
        private readonly StreamWriter output;
        private readonly StreamReader input;
        private Thread reader;
        private readonly ManualResetEventSlim stopReader = new ManualResetEventSlim(false);

        public HostForm(IntPtr parent, string userDataFolder, StreamReader input, StreamWriter output)
        {
            this.parentHandle = parent;
            this.userDataFolder = userDataFolder;
            this.input = input;
            this.output = output;
            AutoScaleMode = AutoScaleMode.None;
            TopLevel = false;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            Location = new Point(0, 0);
            Size = new Size(320, 240);
            BackColor = Color.FromArgb(243, 246, 250);
            view = new WebView2();
            view.Dock = DockStyle.Fill;
            view.DefaultBackgroundColor = Color.FromArgb(243, 246, 250);
            Controls.Add(view);
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            if (parentHandle != IntPtr.Zero)
            {
                NativeMethods.SetParent(Handle, parentHandle);
            }
            StartReader();
            StartInitialization();
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            shuttingDown = true;
            stopReader.Set();
            DetachFromParent();
            try { if (view != null) view.Dispose(); } catch (Exception) { }
            base.OnFormClosed(e);
        }

        private void DetachFromParent()
        {
            try { if (Handle != IntPtr.Zero && parentHandle != IntPtr.Zero) NativeMethods.SetParent(Handle, IntPtr.Zero); }
            catch (Exception) { }
        }

        private void StartReader()
        {
            if (reader != null) return;
            reader = new Thread(ReadCommands);
            reader.IsBackground = true;
            reader.Name = "stdin-reader";
            reader.Start();
        }

        private void ReadCommands()
        {
            try
            {
                while (!stopReader.IsSet)
                {
                    string line = input.ReadLine();
                    if (line == null) break;
                    if (line.Trim().Length == 0) continue;
                    string command = line;
                    try
                    {
                        if (IsHandleCreated && !IsDisposed)
                        {
                            BeginInvoke((MethodInvoker)delegate { HandleCommand(command); });
                        }
                    }
                    catch (Exception)
                    {
                        break;
                    }
                }
            }
            catch (Exception) { }
            try
            {
                if (IsHandleCreated && !IsDisposed)
                {
                    BeginInvoke((MethodInvoker)delegate { Close(); });
                }
            }
            catch (Exception) { }
        }

        private void Emit(Dictionary<string, object> payload)
        {
            string line = json.Serialize(payload);
            lock (outputLock)
            {
                try
                {
                    output.WriteLine(line);
                    output.Flush();
                }
                catch (Exception) { }
            }
        }

        private void EmitError(string op, string message)
        {
            var payload = new Dictionary<string, object>();
            payload["event"] = "error";
            payload["op"] = op;
            payload["detail"] = message ?? "";
            Emit(payload);
        }

        private async void StartInitialization()
        {
            if (initStarted) return;
            initStarted = true;
            try
            {
                string version = CoreWebView2Environment.GetAvailableBrowserVersionString(null);
                string arguments = "--ignore-gpu-blocklist --enable-unsafe-swiftshader --disable-background-timer-throttling";
                CoreWebView2EnvironmentOptions options = new CoreWebView2EnvironmentOptions(arguments);
                environment = await CoreWebView2Environment.CreateAsync(null, userDataFolder, options);
                await view.EnsureCoreWebView2Async(environment);
                core = view.CoreWebView2;
                Configure(core);
                initialized = true;
                var ready = new Dictionary<string, object>();
                ready["event"] = "ready";
                ready["version"] = version ?? "";
                ready["runtime"] = core.Environment.BrowserVersionString ?? "";
                ready["hwnd"] = Handle.ToInt64();
                Emit(ready);
            }
            catch (Exception exc)
            {
                bool missing = exc is WebView2RuntimeNotFoundException;
                var fatal = new Dictionary<string, object>();
                fatal["event"] = "fatal";
                fatal["error"] = missing ? "webview2_missing" : "webview2_start_failed";
                fatal["detail"] = exc.Message ?? exc.GetType().Name;
                Emit(fatal);
            }
        }

        private void Configure(CoreWebView2 webview)
        {
            CoreWebView2Settings settings = webview.Settings;
            settings.AreDefaultContextMenusEnabled = false;
            settings.AreDevToolsEnabled = false;
            settings.IsStatusBarEnabled = false;
            settings.AreDefaultScriptDialogsEnabled = false;
            settings.IsWebMessageEnabled = true;
            settings.IsZoomControlEnabled = false;
            settings.IsBuiltInErrorPageEnabled = false;
            settings.IsPasswordAutosaveEnabled = false;
            settings.IsGeneralAutofillEnabled = false;
            webview.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs args)
            {
                args.Handled = true;
            };
            webview.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs args)
            {
                string uri = args.Uri ?? "";
                bool allowed = uri.Length == 0 || uri == "about:blank" || uri.StartsWith("data:", StringComparison.OrdinalIgnoreCase);
                if (!allowed)
                {
                    args.Cancel = true;
                    var blocked = new Dictionary<string, object>();
                    blocked["event"] = "navigation_blocked";
                    Emit(blocked);
                }
            };
            webview.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args)
            {
                var payload = new Dictionary<string, object>();
                payload["event"] = "loaded";
                payload["ok"] = args.IsSuccess;
                payload["id"] = Interlocked.Exchange(ref pendingNavigation, 0);
                if (!args.IsSuccess)
                {
                    payload["error"] = args.WebErrorStatus.ToString();
                }
                Emit(payload);
            };
            webview.WebMessageReceived += delegate(object sender, CoreWebView2WebMessageReceivedEventArgs args)
            {
                string text;
                try { text = args.TryGetWebMessageAsString(); }
                catch (Exception) { return; }
                if (text == null) return;
                var payload = new Dictionary<string, object>();
                payload["event"] = "message";
                payload["message"] = text;
                Emit(payload);
            };
            webview.ProcessFailed += delegate(object sender, CoreWebView2ProcessFailedEventArgs args)
            {
                var payload = new Dictionary<string, object>();
                payload["event"] = "process_failed";
                payload["kind"] = args.ProcessFailedKind.ToString();
                try { payload["reason"] = args.Reason.ToString(); } catch (Exception) { payload["reason"] = ""; }
                try { payload["exit_code"] = args.ExitCode; } catch (Exception) { payload["exit_code"] = 0; }
                Emit(payload);
            };
            string shim = @"(function(){
  if (window.__lcsc3dBridgeInstalled) return;
  window.__lcsc3dBridgeInstalled = true;
  function send(level, args) {
    try {
      var parts = [];
      for (var i = 0; i < args.length; i++) {
        var value = args[i];
        if (typeof value === 'string') parts.push(value);
        else if (value === null || value === undefined) parts.push(String(value));
        else if (typeof value === 'object') { try { parts.push(JSON.stringify(value)); } catch (e) { parts.push(String(value)); } }
        else parts.push(String(value));
      }
      window.chrome.webview.postMessage(JSON.stringify({kind: 'console', level: level, message: parts.join(' ')}));
    } catch (e) {}
  }
  var names = ['log', 'info', 'warn', 'error', 'debug'];
  for (var n = 0; n < names.length; n++) {
    (function(name){
      var original = console[name];
      console[name] = function(){ send(name, arguments); try { if (original) original.apply(console, arguments); } catch (e) {} };
    })(names[n]);
  }
  window.addEventListener('error', function(event){
    var message = String(event && event.message || 'script error');
    try { window.chrome.webview.postMessage(JSON.stringify({kind: 'console', level: 'error', message: 'LCSC3D_UNCAUGHT: ' + message, line: event && event.lineno || 0, source: event && event.filename || ''})); } catch (e) {}
  });
})();";
            var ignored = webview.AddScriptToExecuteOnDocumentCreatedAsync(shim);
        }

        private void HandleCommand(string line)
        {
            Dictionary<string, object> command;
            try
            {
                command = json.Deserialize<Dictionary<string, object>>(line);
            }
            catch (Exception)
            {
                return;
            }
            if (command == null) return;
            string op = command.ContainsKey("op") ? Convert.ToString(command["op"]) : "";
            if (op == "shutdown")
            {
                DetachFromParent();
                Close();
                return;
            }
            if (op == "resize")
            {
                try
                {
                    int width = Math.Max(1, Convert.ToInt32(command["width"]));
                    int height = Math.Max(1, Convert.ToInt32(command["height"]));
                    Size = new Size(width, height);
                }
                catch (Exception) { }
                return;
            }
            if (!initialized || core == null)
            {
                if (op == "ping") { Emit(new Dictionary<string, object> { { "event", "pong" } }); }
                return;
            }
            if (op == "load_html")
            {
                string html = command.ContainsKey("html") ? Convert.ToString(command["html"]) : "";
                lastHtml = html;
                Interlocked.Increment(ref pendingNavigation);
                if (lastHtml.Length == 0)
                {
                    var payload = new Dictionary<string, object>();
                    payload["event"] = "loaded";
                    payload["ok"] = true;
                    payload["id"] = Interlocked.Exchange(ref pendingNavigation, 0);
                    Emit(payload);
                }
                else
                {
                    core.NavigateToString(lastHtml);
                }
            }
            else if (op == "reload_last")
            {
                if (!string.IsNullOrEmpty(lastHtml))
                {
                    Interlocked.Increment(ref pendingNavigation);
                    core.NavigateToString(lastHtml);
                }
            }
            else if (op == "background")
            {
                try
                {
                    string color = Convert.ToString(command["color"]);
                    view.DefaultBackgroundColor = ColorTranslator.FromHtml(color);
                    BackColor = ColorTranslator.FromHtml(color);
                }
                catch (Exception) { }
            }
            else if (op == "eval")
            {
                int id = Convert.ToInt32(command["id"]);
                string script = Convert.ToString(command["script"]);
                Eval(id, script);
            }
            else if (op == "capture")
            {
                int id = Convert.ToInt32(command["id"]);
                CapturePage(id);
            }
        }

        private async void Eval(int id, string script)
        {
            var payload = new Dictionary<string, object>();
            payload["event"] = "eval";
            payload["id"] = id;
            try
            {
                string result = await core.ExecuteScriptAsync(script);
                payload["result"] = result;
            }
            catch (Exception exc)
            {
                payload["error"] = exc.Message ?? exc.GetType().Name;
            }
            Emit(payload);
        }

        private async void CapturePage(int id)
        {
            var payload = new Dictionary<string, object>();
            payload["event"] = "capture";
            payload["id"] = id;
            try
            {
                using (var stream = new MemoryStream())
                {
                    await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
                    payload["png"] = Convert.ToBase64String(stream.ToArray());
                }
            }
            catch (Exception exc)
            {
                payload["error"] = exc.Message ?? exc.GetType().Name;
            }
            Emit(payload);
        }
    }

    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            IntPtr parent = IntPtr.Zero;
            string userData = Path.Combine(Path.GetTempPath(), "LCSC3D-WebView2");
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--parent" && i + 1 < args.Length)
                {
                    long value;
                    if (long.TryParse(args[i + 1], out value)) parent = new IntPtr(value);
                    i++;
                }
                else if (args[i] == "--user-data" && i + 1 < args.Length)
                {
                    userData = args[i + 1];
                    i++;
                }
            }
            try { NativeMethods.SetProcessDpiAwarenessContext(NativeMethods.DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2); }
            catch (Exception) { }
            Directory.CreateDirectory(userData);
            Stream input = Console.OpenStandardInput();
            Stream output = Console.OpenStandardOutput();
            var reader = new StreamReader(input, new UTF8Encoding(false));
            var writer = new StreamWriter(output, new UTF8Encoding(false));
            Application.SetCompatibleTextRenderingDefault(false);
            Application.EnableVisualStyles();
            var form = new HostForm(parent, userData, reader, writer);
            Application.Run(form);
            return 0;
        }
    }
}