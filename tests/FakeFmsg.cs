using System;
using System.IO;
using System.Text;
using System.Threading;

// A local, deterministic stand-in. It never contacts the network or sends messages.
public static class FakeFmsg
{
    static string state = Environment.GetEnvironmentVariable("FMSG_TEST_STATE");
    static void Save(string suffix, string value) { if (!String.IsNullOrEmpty(state)) File.WriteAllText(state + suffix, value, new UTF8Encoding(false)); }
    static string Read(string suffix, string fallback) { return !String.IsNullOrEmpty(state) && File.Exists(state + suffix) ? File.ReadAllText(state + suffix, Encoding.UTF8) : fallback; }
    static string Json(string value) { return "\"" + value.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n") + "\""; }
    public static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        Console.InputEncoding = new UTF8Encoding(false);
        string cmd = "";
        foreach (string arg in args)
            if (arg == "whoami" || arg == "list" || arg == "sent" || arg == "get" || arg == "get-data" || arg == "send" || arg == "watch" || arg == "draft" || arg == "update" || arg == "add-to") { cmd = arg; break; }
        string log = Environment.GetEnvironmentVariable("FMSG_TEST_LOG");
        bool hasBody = cmd == "send" || (cmd == "draft" && Array.IndexOf(args, "create") >= 0);
        string body = hasBody ? Console.In.ReadToEnd() : "";
        if (!String.IsNullOrEmpty(log)) {
            string entry = cmd + " " + String.Join(" | ", args) + (hasBody ? " BODY=" + body.Replace("\r", "\\r").Replace("\n", "\\n") : "") + Environment.NewLine;
            for (int attempt = 0; ; attempt++) {
                try { File.AppendAllText(log, entry, Encoding.UTF8); break; }
                catch (IOException) { if (attempt == 49) throw; Thread.Sleep(10); }
            }
        }

        switch (cmd)
        {
            case "whoami":
                if (Environment.GetEnvironmentVariable("FMSG_TEST_FAIL") == "whoami") { Console.Error.WriteLine("fake identity failure"); return 1; }
                Console.WriteLine("{\"address\":\"@me@example.com\",\"api_url\":\"http://example.invalid\"}"); return 0;
            case "list": Console.WriteLine("[{\"id\":123,\"pid\":100,\"from\":\"@alice@example.com\",\"to\":[\"@me@example.com\",\"@carol@example.com\",\"@ALICE@example.com\"],\"add_to\":[{\"to\":[\"@dave@example.com\",\"@me@example.com\"]}],\"topic\":\"Test topic\",\"type\":\"text/plain\",\"time\":1700000000},{\"id\":122,\"from\":\"@bob@example.com\",\"to\":[\"@me@example.com\"],\"topic\":\"No reply\",\"type\":\"text/plain\",\"no_reply\":true,\"time\":1700000000},{\"id\":121,\"pid\":100,\"from\":\"@eve@example.com\",\"to\":[\"@me@example.com\"],\"add_to\":[{\"to\":[\"@frank@example.com\"]}],\"topic\":\"Sibling branch\",\"type\":\"text/plain\",\"time\":1700000000},{\"id\":100,\"from\":\"@gina@example.com\",\"to\":[\"@me@example.com\"],\"topic\":\"Thread root\",\"type\":\"text/plain\",\"time\":1700000000}]"); return 0;
            case "sent":
                string pid = Read(".pid", "");
                string sentExtra = Read(".sent", "") == "yes" ? "{\"id\":456,\"from\":\"@me@example.com\",\"to\":[" + String.Join(",", Array.ConvertAll(Read(".to", "@alice@example.com").Split('\n'), Json)) + "]," + (pid == "" ? "" : "\"pid\":" + pid + ",") + "\"topic\":" + Json(Read(".topic", "")) + ",\"type\":\"text/plain\",\"time\":1700000001}," : "";
                Console.WriteLine("[" + sentExtra + "{\"id\":120,\"pid\":100,\"from\":\"@me@example.com\",\"to\":[\"@heidi@example.com\"],\"topic\":\"Sent sibling\",\"type\":\"text/plain\",\"time\":1700000000}]"); return 0;
            case "get":
                bool noReply = Array.IndexOf(args, "122") >= 0;
                Console.WriteLine(noReply ? "{\"id\":122,\"from\":\"@bob@example.com\",\"to\":[\"@me@example.com\"],\"topic\":\"No reply\",\"type\":\"text/plain\",\"no_reply\":true}" : "{\"id\":123,\"from\":\"@alice@example.com\",\"to\":[\"@me@example.com\",\"@carol@example.com\",\"@ALICE@example.com\"],\"add_to\":[{\"to\":[\"@dave@example.com\",\"@me@example.com\"]}],\"topic\":\"Test topic\",\"type\":\"text/plain\",\"short_text\":\"A shortened message\",\"attachments\":[]}"); return 0;
            case "get-data": Console.Write(Array.IndexOf(args, "456") >= 0 ? Read(".body", "missing test state") : "Full text from the mock server.\nSecond line."); return 0;
            case "send":
                if (Environment.GetEnvironmentVariable("FMSG_TEST_FAIL") == "send") { Console.Error.WriteLine("fake send failure"); return 1; }
                Save(".body", body); Save(".to", args[args.Length - 2]); Save(".sent", "yes");
                int sendPid = Array.IndexOf(args, "--pid"); Save(".pid", sendPid >= 0 ? args[sendPid + 1] : "");
                int topic = Array.IndexOf(args, "--topic"); Save(".topic", topic >= 0 ? args[topic + 1] : "");
                Console.WriteLine("{\"id\":456,\"time\":1700000000}"); return 0;
            case "draft":
                bool create = Array.IndexOf(args, "create") >= 0;
                if (Environment.GetEnvironmentVariable("FMSG_TEST_FAIL") == (create ? "draft-create" : "draft-send")) { Console.Error.WriteLine("fake draft failure"); return 1; }
                if (create) { Save(".body", body); Save(".to", args[args.Length - 2]); Save(".sent", "no"); int parentIndex = Array.IndexOf(args, "--pid"); Save(".pid", parentIndex >= 0 ? args[parentIndex + 1] : ""); Save(".topic", ""); }
                else Save(".sent", "yes");
                Console.WriteLine(create ? "{\"id\":456}" : "{\"id\":456,\"time\":1700000000}"); return 0;
            case "update":
                if (Environment.GetEnvironmentVariable("FMSG_TEST_FAIL") == "update") { Console.Error.WriteLine("fake update failure"); return 1; }
                var recipients = new System.Collections.Generic.List<string>();
                for (int i = 0; i < args.Length - 1; i++) if (args[i] == "--to") recipients.AddRange(args[++i].Split(','));
                if (recipients.Count > 0) Save(".to", String.Join("\n", recipients.ToArray()));
                Console.WriteLine("{\"id\":456}"); return 0;
            case "add-to":
                if (Environment.GetEnvironmentVariable("FMSG_TEST_FAIL") == "add-to") { Console.Error.WriteLine("fake add-to failure"); return 1; }
                int target = Array.IndexOf(args, "456");
                if (target >= 0 && target < args.Length - 1) {
                    var extra = new string[args.Length - target - 1]; Array.Copy(args, target + 1, extra, 0, extra.Length);
                    Save(".to", Read(".to", "") + "\n" + String.Join("\n", extra));
                }
                Console.WriteLine("{\"id\":456,\"added\":2}"); return 0;
            case "watch":
                Console.WriteLine("{\"type\":\"ready\"}"); Console.Out.Flush();
                string signal = Environment.GetEnvironmentVariable("FMSG_TEST_EVENT");
                while (true) {
                    if (!String.IsNullOrEmpty(signal) && File.Exists(signal)) {
                        File.Delete(signal);
                        Console.WriteLine("{\"type\":\"new_msg\",\"data\":{\"id\":124,\"from\":\"@charlie@example.com\"}}"); Console.Out.Flush();
                    }
                    Thread.Sleep(100);
                }
            default: Console.Error.WriteLine("Unknown command: " + String.Join(" ", args)); return 1;
        }
    }
}
