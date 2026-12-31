using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reactive.Disposables;
using System.Reactive.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Bonsai;
using Bonsai.Harp;
using CoenRigs.Control;
using CoenRigs.Core;
using CoenRigs.Devices;
using CoenRigs.Rigs;
using CoenRigs.Video;
using Harp.Behavior;
using OpenCV.Net;

// What only the preflight does, beside the lab's pieces (the rig list) and its check (CoenRigs.Devices PreflightChecks):
// never a device opened here (Pip, 16 Nov 2026): the projector's timing recorded (the sync square's pattern sent into lib-coen-rigs' SyncSquare, and its frame rows and the photodiode's events written), the LED arena's tiles lit one by one for its camera (each frame sent into the arena piece's Commands, what the camera saw written), the spouts' touches written for the water bridge check, the masking light flashed for the Zapit camera, and the dome's by-hand commands (SyncSquare, WhiteField, PlaySpeakers, MaskingLight), each dropped while a check runs. C# 5: no interpolation, no ?. and no property initialisers. Bonsai measures: nothing here judges a device; coen_qc_preflight_rig.judge does.

static class Preflight
{
    public static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

    // A by-hand command not taken, said on stderr as the lib's PreflightChecks says a stray Check.
    public static void Drop(string command, string text, string why)
    {
        Console.Error.WriteLine("preflight: " + command + " '" + text + "' dropped: " + why);
    }
}

/// <summary>
/// A by-hand command (SyncSquare, WhiteField, PlaySpeakers, MaskingLight) passed on only while no check runs: the check metric's
/// latest state (CheckEvents, PreflightChecks') says running &lt;Id&gt; from a check's start until done &lt;Id&gt;. A command
/// while one runs is dropped with a stderr line, as a stray Check is, so nothing by hand ever changes what a check
/// measures.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("The command's texts while no check runs; one sent while a check runs is dropped with a stderr line. Inputs: the command (OnCommand), the checks' states (CheckEvents).")]
public class UnlessChecking
{
    [Description("The command's name, for the stderr line.")]
    public string Command { get; set; }

    public IObservable<string> Process(IObservable<string> commands, IObservable<CheckState> states)
    {
        return Observable.Create<string>(observer =>
        {
            var gate = new object();
            string running = null;
            var watched = states.Subscribe(s =>
            {
                var metric = s.Metric ?? string.Empty;
                lock (gate) running = metric.StartsWith("running ") ? metric.Split(' ')[1] : null;
            }, observer.OnError);
            var taken = commands.Subscribe(text =>
            {
                string id;
                lock (gate) id = running;
                if (id != null) Preflight.Drop(Command, text, "check " + id + " is running");
                else observer.OnNext(text);
            }, observer.OnError, observer.OnCompleted);
            return new CompositeDisposable(watched, taken);
        });
    }
}

/// <summary>
/// The SyncSquare command's level for lib-coen-rigs' SyncSquare: white true, black false, held until the next
/// SyncSquare or a check's pattern (ProjectorCode). Any other text is dropped with a stderr line. Never completes: a
/// multicast passes its source's completion to the subject, which would end SyncSquare.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Transform)]
[Description("The SyncSquare command's text as the square's level: white true, black false; any other text dropped with a stderr line. Never completes.")]
public class SyncSquareLevel
{
    public IObservable<bool> Process(IObservable<string> commands)
    {
        return Observable.Create<bool>(observer => commands.Subscribe(text =>
        {
            var level = (text ?? string.Empty).Trim();
            if (level == "white") observer.OnNext(true);
            else if (level == "black") observer.OnNext(false);
            else Preflight.Drop("SyncSquare", text, "give white or black");
        }, observer.OnError));
    }
}

/// <summary>
/// The frames the white field is drawn on: every frame while it is on. On from Start, as the projector check was
/// measured; the WhiteField command's on or off turns it on or off, any other text dropped with a stderr line; every
/// check (CheckStarted) turns it on.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("The frames while the white field is on: on from Start, the WhiteField command's on or off, every check turning it on. Inputs: the frames (DrawStimuli), the command (WhiteField), the checks (CheckStarted).")]
public class WhiteFieldFrames
{
    public IObservable<TFrame> Process<TFrame>(IObservable<TFrame> frames, IObservable<string> commands, IObservable<CheckStarted> checks)
    {
        return Observable.Create<TFrame>(observer =>
        {
            var gate = new object();
            var on = true;
            var set = commands.Subscribe(text =>
            {
                var state = (text ?? string.Empty).Trim();
                if (state == "on" || state == "off") { lock (gate) on = state == "on"; }
                else Preflight.Drop("WhiteField", text, "give on or off");
            }, observer.OnError);
            var started = checks.Subscribe(_ => { lock (gate) on = true; }, observer.OnError);
            var drawn = frames.Subscribe(frame =>
            {
                bool draw;
                lock (gate) draw = on;
                if (draw) observer.OnNext(frame);
            }, observer.OnError, observer.OnCompleted);
            return new CompositeDisposable(set, started, drawn);
        });
    }
}

/// <summary>
/// The PlaySpeakers command's sounds for the mixer (StimulusSounds): each speaker named, by rig.yml's names separated by
/// commas (each once, in the order given; empty for every speaker in rig.yml's order), as its check burst (TestSounds,
/// one 300 ms slot each, which the mixer plays one after another). A name rig.yml's speakers do not have drops the
/// whole command with a stderr line. Nothing is recorded or judged. Never completes, so StimulusSounds never does.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Each named speaker's check burst once, in the order given (empty: every speaker), for StimulusSounds; an unknown name drops the command with a stderr line. Never completes. Inputs: the command (PlaySpeakers), rig.yml's speaker names, the bursts in the same order (TestSounds).")]
public class PlaySpeakers
{
    public IObservable<TSound> Process<TSound>(IObservable<string> commands, IObservable<string[]> names, IObservable<IList<TSound>> sounds)
    {
        return Observable.Create<TSound>(observer =>
        {
            var gate = new object();
            string[] speakers = null;
            IList<TSound> bursts = null;
            var named = names.Subscribe(n => { lock (gate) speakers = n; }, observer.OnError, () => { });
            var made = sounds.Subscribe(s => { lock (gate) bursts = s; }, observer.OnError, () => { });
            var played = commands.Subscribe(text =>
            {
                string[] all;
                IList<TSound> each;
                lock (gate) { all = speakers; each = bursts; }
                if (all == null || each == null || each.Count != all.Length)
                {
                    Preflight.Drop("PlaySpeakers", text, "the speakers' bursts are not made yet");
                    return;
                }
                var chosen = (text ?? string.Empty).Split(',').Select(n => n.Trim()).Where(n => n.Length > 0).Distinct().ToList();
                if (chosen.Count == 0) chosen = all.ToList();
                var missing = chosen.Where(n => Array.IndexOf(all, n) < 0).ToArray();
                if (missing.Length > 0)
                {
                    Preflight.Drop("PlaySpeakers", text, "rig.yml has no speaker " + string.Join(", ", missing) + "; its speakers are " + string.Join(", ", all));
                    return;
                }
                foreach (var name in chosen) observer.OnNext(each[Array.IndexOf(all, name)]);
            }, observer.OnError);
            return new CompositeDisposable(named, made, played);
        });
    }
}

/// <summary>
/// The MaskingLight command's writes to the Behavior board: the masking light is lit by the ZapitTrigger line (DO3; seen
/// on BLUE-OPTO-2's Zapit camera, 30 Dec 2026). on: the line low, its pulse width OnMs, then high, so the board itself
/// puts the light out after OnMs whatever happens to this workflow; on again starts the time again. off, or a check
/// starting while it is on: the line low. The controller's stop on its way (OnStopping): the line low and no more flashes,
/// as nothing else puts it low before its time is up. At a check of the Zapit camera, the check's flashes (MaskingLightFlashes),
/// each write's pulse width two halves long, so the board ends one the workflow does not. Nothing here opens the Zapit card, so the line fires no laser. Any other
/// text, or a rig whose wiring has no ZapitTrigger, is dropped with a stderr line. A task sets the line's width for
/// itself at Start. Never completes, so the board's Commands never do.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("The MaskingLight command's writes to the Behavior board: on raises the ZapitTrigger line for OnMs, timed by the board; off, a check starting, or the controller's stop, lowers it; a check of the Zapit camera flashes it (MaskingLightFlashes). Never completes. Inputs: the command (MaskingLight), the line (ZapitTriggerLine), the checks (CheckStarted), the stop (OnStopping).")]
public class MaskingLightWrites
{
    public MaskingLightWrites()
    {
        OnMs = 60000;
    }

    [Description("How long the light stays on, in ms, timed by the board (1 to 65535).")]
    public int OnMs { get; set; }

    public IObservable<HarpMessage> Process(IObservable<string> commands, IObservable<DigitalOutputs> lines, IObservable<CheckStarted> checks, IObservable<ControlEvent> stops)
    {
        return Observable.Create<HarpMessage>(observer =>
        {
            var gate = new object();
            var line = DigitalOutputs.None;
            var on = false;
            var stopping = false;
            var wired = lines.Subscribe(l => { lock (gate) line = l; }, observer.OnError, () => { });
            var set = commands.Subscribe(text =>
            {
                var state = (text ?? string.Empty).Trim();
                lock (gate)
                {
                    if (stopping) return;
                    if (state != "on" && state != "off") Preflight.Drop("MaskingLight", text, "give on or off");
                    else if (line == DigitalOutputs.None) Preflight.Drop("MaskingLight", text, "rig.yml's wiring has no ZapitTrigger");
                    else
                    {
                        on = state == "on";
                        observer.OnNext(ZapitTriggerLineWrites.LineMessage(line, false));
                        if (!on) return;
                        observer.OnNext(PulseLines.WidthWrite(line, OnMs));
                        observer.OnNext(ZapitTriggerLineWrites.LineMessage(line, true));
                    }
                }
            }, observer.OnError);
            var flashes = new SerialDisposable();
            var started = checks.Subscribe(check =>
            {
                DigitalOutputs lit;
                lock (gate)
                {
                    if (on) observer.OnNext(ZapitTriggerLineWrites.LineMessage(line, false));
                    on = false;
                    lit = line;
                }
                if (!MaskingLightFlashes.At(check, lit)) return;
                flashes.Disposable = MaskingLightFlashes.Halves().Subscribe(half =>
                {
                    lock (gate)
                    {
                        if (stopping) return;
                        if (half == 0) observer.OnNext(PulseLines.WidthWrite(lit, (int)(2000 * MaskingLightFlashes.HalfSeconds)));
                        observer.OnNext(ZapitTriggerLineWrites.LineMessage(lit, MaskingLightFlashes.On(half)));
                    }
                }, observer.OnError);
            }, observer.OnError);
            var stopped = stops.Subscribe(_ =>
            {
                lock (gate)
                {
                    stopping = true;
                    on = false;
                    if (line != DigitalOutputs.None) observer.OnNext(ZapitTriggerLineWrites.LineMessage(line, false));
                }
            }, observer.OnError, () => { });
            return new CompositeDisposable(wired, set, started, flashes, stopped);
        });
    }
}

/// <summary>
/// The masking light's flashes at a check of the Zapit camera on a rig with a ZapitTrigger line (Pip, 30 Dec 2026):
/// after DelaySeconds, once the projector's part (3.2 s) has ended, as the light could reach the photodiode and the
/// projector's pattern the camera, Count flashes of HalfSeconds, with HalfSeconds dark before, between and after them.
/// </summary>
public static class MaskingLightFlashes
{
    public const string Camera = "Camera-Zapit";
    public const double DelaySeconds = 5;
    public const double HalfSeconds = 0.6;
    public const int Count = 5;
    public const int HalfCount = 2 * Count + 1;

    public static bool At(CheckStarted check, DigitalOutputs line)
    {
        return line != DigitalOutputs.None && check != null && check.Devices != null && check.Devices.Contains(Camera);
    }

    /// <summary>Lit in the halves between two dark ones: 1, 3, 5...</summary>
    public static bool On(long half)
    {
        return half % 2 == 1 && half < HalfCount;
    }

    /// <summary>Each half's index as it starts, the last of them dark.</summary>
    public static IObservable<long> Halves()
    {
        return Observable.Timer(TimeSpan.FromSeconds(DelaySeconds), TimeSpan.FromSeconds(HalfSeconds)).Take(HalfCount);
    }
}

/// <summary>
/// The Zapit camera's brightness while a check flashes the masking light, for its judge (coen_qc_preflight_rig.masking_light),
/// written whole at the end as FileName (Header: seconds since the flashes began, the half the frame came in, whether
/// the light was told to be on, the frame's mean grey level), then completes. Completes at once, no file written, at a
/// check of no Zapit camera or on a rig with no ZapitTrigger line. Bonsai measures.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Writes each Zapit camera frame's mean grey level while the check flashes the masking light (MaskingLightFlashes) to FileName, whole at the end, then completes; at once and with no file where the check flashes none. Inputs: the check, the frames, the line (ZapitTriggerLine).")]
public class WriteMaskingLight
{
    [Description("The file the rows are written to, replaced: the check's MaskingLight.csv.")]
    public string FileName { get; set; }

    public const string Header = "seconds,half,on,mean";

    public IObservable<int> Process(IObservable<CheckStarted> check, IObservable<IplImage> frames, IObservable<DigitalOutputs> lines)
    {
        return check.Take(1).CombineLatest(lines.Take(1).DefaultIfEmpty(), (c, line) => MaskingLightFlashes.At(c, line))
            .SelectMany(flashes => flashes ? Record(frames) : Observable.Empty<int>());
    }

    IObservable<int> Record(IObservable<IplImage> frames)
    {
        return Observable.Create<int>(observer =>
        {
            var gate = new object();
            var rows = new List<string>();
            var clock = new System.Diagnostics.Stopwatch();
            var half = -1L;
            var halves = MaskingLightFlashes.Halves().Subscribe(h => { lock (gate) { if (h == 0) clock.Start(); half = h; } }, observer.OnError);
            var taken = frames.Subscribe(frame =>
            {
                var mean = CV.Avg(frame).Val0;
                lock (gate)
                {
                    if (half < 0) return;
                    rows.Add(string.Join(",", clock.Elapsed.TotalSeconds.ToString("F4", Preflight.Invariant), half.ToString(Preflight.Invariant),
                                         MaskingLightFlashes.On(half) ? "1" : "0", mean.ToString("F4", Preflight.Invariant)));
                }
            }, observer.OnError, () => { });
            var last = TimeSpan.FromSeconds(MaskingLightFlashes.DelaySeconds + MaskingLightFlashes.HalfCount * MaskingLightFlashes.HalfSeconds);
            var end = Observable.Timer(last).Subscribe(_ =>
            {
                string[] all;
                lock (gate) all = rows.ToArray();
                try { File.WriteAllLines(FileName, new[] { Header }.Concat(all)); }
                catch (Exception error) { observer.OnError(error); return; }
                observer.OnNext(all.Length);
                observer.OnCompleted();
            }, observer.OnError);
            return new CompositeDisposable(halves, taken, end);
        });
    }
}

/// <summary>
/// The sync square's colour on each frame for the projector's closed loop (coen_qc_preflight_rig.projector_timing;
/// Pip, 13 Dec 2026): from each check of the projector (CheckStarted), whether the square is white on each frame the render loop draws, for
/// lib-coen-rigs' SyncSquare (ProjectorDisplay draws the square): white for LeadFrames (the judge learns the light's pulses from them), then one bit of a
/// 9-bit m-sequence a frame for CodeFrames (Pattern; 511 is the whole sequence, 2.1 s at 240 Hz), then white for
/// TailFrames, after which nothing until the next check, which starts the pattern again (one check at a time: a new
/// one ends the last's), and it never completes: a multicast passes its source's completion to the
/// subject, which would end SyncSquare. A bit a frame, never runs or a rhythm: a 120 Hz light cycle samples a 240 Hz
/// picture once or a few times a cycle, and only a pattern with no rhythm reads back unambiguously at any phase.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("The sync square's colour on each frame from each check: white for LeadFrames, an m-sequence bit a frame for CodeFrames, white for TailFrames. Inputs: the frames (DrawStimuli), the projector's checks. Gives white, true, or black, false, and never completes.")]
public class ProjectorCode
{
    public ProjectorCode()
    {
        LeadFrames = 120;
        CodeFrames = 511;
        TailFrames = 120;
    }

    [Description("White frames before the pattern, for the judge to learn the light's pulses.")]
    public int LeadFrames { get; set; }

    [Description("Frames of the pattern, one m-sequence bit each (511: the whole 9-bit sequence).")]
    public int CodeFrames { get; set; }

    [Description("White frames after the pattern, so the last pattern frames' light is read back.")]
    public int TailFrames { get; set; }

    /// <summary>
    /// The pattern, true white: a 9-bit Fibonacci LFSR (taps 9 and 5), seeded 1, its bit 0 each step, repeating
    /// every 511 (the tests' code() is the same).
    /// </summary>
    public static bool[] Pattern(int count)
    {
        var bits = new bool[count];
        var state = 1;
        for (var k = 0; k < count; k++)
        {
            bits[k] = (state & 1) == 1;
            state = (state >> 1) | (((state ^ (state >> 4)) & 1) << 8);
        }
        return bits;
    }

    public IObservable<bool> Process<TSource, TCheck>(IObservable<TSource> frames, IObservable<TCheck> checks)
    {
        return checks.Select(_ =>
        {
            var bits = Pattern(CodeFrames);
            var lead = LeadFrames;
            return frames.Take(LeadFrames + CodeFrames + TailFrames).Select((frame, k) =>
            {
                var code = k - lead;
                return code < 0 || code >= bits.Length || bits[code];
            });
        }).Switch().Concat(Observable.Never<bool>());
    }
}

/// <summary>
/// The projector's timing rows for its judge (coen_qc_preflight_rig.projector_timing), written to FileName as
/// kind,harpTime,value,frame from the first frame for RecordSeconds, then the file closed and the output completed:
/// `frame` each of lib-coen-rigs' ProjectorFrames rows given (harpTime, frameNumber, syncSquareWhite: value 1 white,
/// 0 black; frame its frameNumber), and
/// `photodiode` each DigitalInputState event (register 32) of the board, by the board's own timestamp. Bonsai
/// measures: nothing here judges.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Writes the projector's timing rows (kind,harpTime,value,frame: frame, photodiode) to FileName from the first frame for RecordSeconds. Inputs: the frame rows (Harp seconds, frame number, white), and the Behavior board's messages.")]
public class WriteProjectorTiming
{
    public WriteProjectorTiming()
    {
        RecordSeconds = 3.5;
    }

    [Description("The file the rows are written to, replaced: the check's ProjectorTiming.csv.")]
    public string FileName { get; set; }

    [Description("Seconds of rows from the first frame: the pattern's frames at 240 Hz (3.1 s) and its light after.")]
    public double RecordSeconds { get; set; }

    const int DigitalInputState = 32;

    public IObservable<string> Process(IObservable<Tuple<double, long, bool>> frames,
                                               IObservable<Bonsai.Harp.HarpMessage> board)
    {
        return Observable.Create<string>(observer =>
        {
            var gate = new object();
            StreamWriter writer = null;
            var ended = false;
            var end = new SerialDisposable();
            Action<string> write = line =>
            {
                lock (gate)
                {
                    if (writer == null || ended) return;
                    writer.WriteLine(line);
                }
                observer.OnNext(line);
            };
            Action close = () =>
            {
                lock (gate)
                {
                    if (ended) return;
                    ended = true;
                    if (writer != null) writer.Dispose();
                }
                observer.OnCompleted();
            };
            var drawn = frames.Subscribe(f =>
            {
                lock (gate)
                {
                    if (writer == null && !ended)
                    {
                        writer = new StreamWriter(FileName, false, new UTF8Encoding(false));
                        writer.WriteLine("kind,harpTime,value,frame");
                        end.Disposable = Observable.Timer(TimeSpan.FromSeconds(RecordSeconds)).Subscribe(x => close());
                    }
                }
                write("frame," + f.Item1.ToString("F6", Preflight.Invariant) + "," + (f.Item3 ? "1" : "0") + "," +
                      f.Item2.ToString(Preflight.Invariant));
            }, observer.OnError);
            var light = board.Subscribe(m =>
            {
                if (m.Address == DigitalInputState && m.MessageType == Bonsai.Harp.MessageType.Event && !m.Error)
                {
                    write("photodiode," + m.GetTimestamp().ToString("F6", Preflight.Invariant) + "," +
                          m.GetPayloadByte().ToString(Preflight.Invariant) + ",");
                }
            }, observer.OnError);
            return new CompositeDisposable(drawn, light, end, Disposable.Create(() =>
            {
                lock (gate)
                {
                    ended = true;
                    if (writer != null) writer.Dispose();
                }
            }));
        });
    }
}

/// <summary>
/// The source's items from subscription for as long as the first duration given, then completes: a check's recording
/// whose length the workflow works out at Start (the speakers' slots from rig.yml's speaker count).
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("The source's items for the first duration given (Source2), from subscription; then completes.")]
public class TakeFor
{
    public IObservable<TSource> Process<TSource>(IObservable<TSource> source, IObservable<TimeSpan> duration)
    {
        return duration.Take(1).SelectMany(d => source.TakeUntil(Observable.Timer(d)));
    }
}

/// <summary>
/// The spouts' touches for the water bridge check, waited for: every LickState event (register 32) of each lick detector
/// from subscription until each has MinTouches contacts and SettleSeconds more, or for MaxSeconds, written whole at the
/// end as FileName (Header: device,harpTime,value, the board's own timestamp and the payload, any channel's bit set while
/// touched), the header alone when nothing touched a spout; then completes. Meanwhile gives each detector's contacts so
/// far as text, "LicketySplit-Left 1/5,LicketySplit-Right 0/5", at subscription and at each contact up to MinTouches: the
/// touches metric, by which the Preflight page asks for those still owed. The person at the rig touches each spout in
/// turn: a touch on one that also registers on the other is water or a wire bridging them. A contact here is
/// spout_touch's (a detector's bits from all clear to any set, MinTouchGapMs or more after the
/// last contact ended, a garbled timestamp aside; tests\fixtures\touch-counts.txt holds both to one count), a bridged one among them: which came with one on the other spout is the judge's (coen_qc_preflight_rig.spout_touch). Bonsai measures.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Writes each lick detector's LickState events (device,harpTime,value) to FileName, whole at the end, once each has MinTouches contacts or after MaxSeconds, then completes; gives each one's contacts so far as text meanwhile. Inputs: the left detector's messages, the right's.")]
public class WriteLickTouches
{
    public WriteLickTouches()
    {
        MinTouches = 5;
        MinTouchGapMs = 100;
        MaxSeconds = 55;
        LeftName = "LicketySplit-Left";
        RightName = "LicketySplit-Right";
    }

    [Description("The file the rows are written to, replaced: the check's LickTouches.csv.")]
    public string FileName { get; set; }

    [Description("The contacts each detector needs for the wait to end: config\\thresholds.yml's spoutTouch minTouches, which the judge holds each spout to.")]
    public int MinTouches { get; set; }

    [Description("A contact counts only if it starts at least this long after the last one on its spout ended, ms, so one touch chattering, or bouncing at release, is one: config\\thresholds.yml's spoutTouch minTouchGapMs, by which the judge counts too.")]
    public double MinTouchGapMs { get; set; }

    [Description("The longest wait for them, seconds from the check's start; inside the check's 60 s part deadline, so what came is still written and judged.")]
    public double MaxSeconds { get; set; }

    [Description("The left detector's name in the rows (Source1's).")]
    public string LeftName { get; set; }

    [Description("The right detector's name in the rows (Source2's).")]
    public string RightName { get; set; }

    public const string Header = "device,harpTime,value";
    /// <summary>Recorded on after the last contact needed, so its echo through a bridge (up to 15 ms later on BLUE-OPTO-2) is in the file.</summary>
    public const double SettleSeconds = 0.5;
    const int LickState = 32;
    const double HalfTick = 16e-6;  // of the Harp clock: a gap of MinTouchGapMs to the tick counts, however its float falls

    class Spout
    {
        public string Name;
        public int Contacts;
        readonly List<double> times = new List<double>();  // every event's, in the order the board sent them
        readonly List<bool> touched = new List<bool>();
        readonly List<int> ends = new List<int>();  // ends[k]: the event of the least last time of k + 1 in time order
        readonly List<int> before = new List<int>();  // each event's one before in that order, -1 for none

        /// <summary>One LickState event taken: true when Contacts changed (down when a time it was counted on proves garbled).</summary>
        public bool Take(bool touch, double at, double gap, int needed)
        {
            int low = 0, high = ends.Count;
            while (low < high)
            {
                var middle = (low + high) / 2;
                if (times[ends[middle]] <= at) low = middle + 1; else high = middle;
            }
            before.Add(low > 0 ? ends[low - 1] : -1);
            if (low < ends.Count) ends[low] = times.Count; else ends.Add(times.Count);
            times.Add(at);
            touched.Add(touch);
            var was = Contacts;
            Contacts = Math.Min(Count(gap), needed);
            return Contacts != was;
        }

        /// <summary>The touches in the events so far, as spout_touch counts them: an event out of time order (not in the
        /// longest run of times that never go back, lick_crosstalk.in_time_order) is garbled, late or early, and taken at
        /// the next in order's time (the last's after it); a contact ending no sooner than the next starts has its gap
        /// from its onset.</summary>
        int Count(double gap)
        {
            var at = new double[times.Count];
            var kept = ends[ends.Count - 1];
            var time = times[kept];
            for (var i = at.Length - 1; i >= 0; i--)
            {
                if (i == kept) { time = times[i]; kept = before[i]; }
                at[i] = time;
            }
            var count = 0;
            var touching = false;
            double on = double.NegativeInfinity, off = double.NegativeInfinity;
            for (var i = 0; i < at.Length; i++)
            {
                if (touched[i] && !touching)
                {
                    if (at[i] - (off < at[i] ? off : on) >= gap) count++;
                    on = at[i];
                }
                else if (!touched[i] && touching) off = at[i];
                touching = touched[i];
            }
            return count;
        }
    }

    public IObservable<string> Process(IObservable<Bonsai.Harp.HarpMessage> left, IObservable<Bonsai.Harp.HarpMessage> right)
    {
        return Observable.Create<string>(observer =>
        {
            var gate = new object();
            var rows = new List<string>();
            var needed = MinTouches;
            var gap = MinTouchGapMs / 1000 - HalfTick;
            var spouts = new[] { new Spout { Name = LeftName }, new Spout { Name = RightName } };
            var ended = false;
            var end = new SerialDisposable();
            Action<long> finish = _ =>
            {
                string[] taken;
                lock (gate)
                {
                    if (ended) return;
                    ended = true;
                    taken = rows.ToArray();
                }
                try { Write(FileName, taken); }
                catch (Exception error) { observer.OnError(error); return; }
                observer.OnCompleted();
            };
            Action report = () => observer.OnNext(string.Join(",", spouts.Select(s => s.Name + " " + s.Contacts.ToString(Preflight.Invariant) + "/" + needed.ToString(Preflight.Invariant))));
            Func<Spout, Action<Bonsai.Harp.HarpMessage>> take = spout => m =>
            {
                if (m.Address != LickState || m.MessageType != Bonsai.Harp.MessageType.Event || m.Error || !m.IsTimestamped) return;
                var value = m.GetPayloadByte();
                var at = m.GetTimestamp();
                var row = Row(spout.Name, at, value);
                lock (gate)
                {
                    if (ended) return;
                    rows.Add(row);
                    if (!spout.Take(value != 0, at, gap, needed)) return;
                    report();
                    if (spouts.All(s => s.Contacts >= needed))  // in place of the longest wait
                        end.Disposable = Observable.Timer(TimeSpan.FromSeconds(SettleSeconds)).Subscribe(finish);
                }
            };
            lock (gate) report();
            end.Disposable = Observable.Timer(TimeSpan.FromSeconds(MaxSeconds)).Subscribe(finish);
            return new CompositeDisposable(left.Subscribe(take(spouts[0]), observer.OnError),
                                           right.Subscribe(take(spouts[1]), observer.OnError), end);
        });
    }

    public static string Row(string device, double seconds, byte value)
    {
        return device + "," + seconds.ToString("F6", Preflight.Invariant) + "," + value.ToString(Preflight.Invariant);
    }

    /// <summary>The header and the rows into fileName, replacing it, through a temporary file beside it.</summary>
    public static void Write(string fileName, IEnumerable<string> rows)
    {
        var temporary = fileName + ".tmp";
        File.WriteAllText(temporary, Header + "\n" + string.Concat(rows.Select(r => r + "\n")), new UTF8Encoding(false));
        if (File.Exists(fileName)) File.Delete(fileName);
        File.Move(temporary, fileName);
    }
}

/// <summary>
/// One camera frame the LED arena's tile check measured, a row of the check's LedArena-&lt;Entry&gt;.csv (TileCheck.Header):
/// first the search's rows, State search (Tile empty with every tile off, else that tile lit white alone; Brightness the
/// brightness shown, DarkLevel and a lit tile's Peak, nothing counted above a threshold); then the pass at the brightness
/// and threshold found, State off (every tile off) or lit (Tile lit white), each with Brightness, Threshold, DarkLevel and a
/// lit tile's search Peak; after the last off row, one zone row a tile (ZonePixels, nothing else measured); or error (Detail
/// says why, nothing measured). Raw numbers only: coen_qc_preflight_rig.led_arena judges them.
/// </summary>
public class TileCheckRow
{
    public string State { get; set; }
    public string Tile { get; set; }
    /// <summary>The Harp time of the frame on which the state's LED frame was sent.</summary>
    public double SentHarpTime { get; set; }
    /// <summary>The Harp time of the first frame after the arena said it had shown the state's LED frame (its Arduino's
    /// Bitmask shown line on the arena's .Data), from which SettleFrames are counted.</summary>
    public double ShownHarpTime { get; set; }
    /// <summary>The arena's number for the state's LED frame as its Bitmask shown line echoed it (the LedArena piece's
    /// frame number, low 16 bits: 0 to 65535), the one confirmation paired with the send (TileCheck.Shown); -1 for none.</summary>
    public int ShownFrame { get; set; }
    /// <summary>The Harp time of the frame measured, the SettleFrames-th from ShownHarpTime's.</summary>
    public double FrameHarpTime { get; set; }
    public long FrameId { get; set; }
    public int Width { get; set; }
    public int Height { get; set; }
    /// <summary>The image's mean grey level, 0 to 255.</summary>
    public double MeanLevel { get; set; }
    /// <summary>Pixels above the threshold the search found (Threshold); on a lit row only those not already above it on
    /// the off row before, as the task's tile mapper takes a lit tile's pixels; -1 on a search row.</summary>
    public int PixelsAbove { get; set; }
    /// <summary>Those pixels' centroid, in pixels; NaN with none.</summary>
    public double CentroidX { get; set; }
    public double CentroidY { get; set; }
    /// <summary>Those pixels' bounding box, inclusive; -1 with none.</summary>
    public int Left { get; set; }
    public int Top { get; set; }
    public int Right { get; set; }
    public int Bottom { get; set; }
    /// <summary>A lit row's pixels above the threshold that an earlier lit tile already had, which stops the task's tile mapper; -1 on an off row.</summary>
    public int OverlapPixels { get; set; }
    /// <summary>The earlier tile that had most of them; empty with none.</summary>
    public string OverlapTile { get; set; }
    /// <summary>A zone row's pixels in the tile's zone as the task's TileMap makes it (TileCheck.ZoneCounts); -1 on any other row.</summary>
    public int ZonePixels { get; set; }
    /// <summary>The brightness (1 to 255) the arena showed the row's state at: a search row's rung, the pass's brightness
    /// found; -1 on a zone row.</summary>
    public int Brightness { get; set; }
    /// <summary>The grey level the pass counted pixels above (T: halfway between DarkLevel and the dimmest tile's peak, at
    /// most 254); -1 on a search or zone row.</summary>
    public int Threshold { get; set; }
    /// <summary>The first all-off frame's dark level D (TileCheckSpots.DarkLevel); -1 before it is measured and on a zone row.</summary>
    public int DarkLevel { get; set; }
    /// <summary>A lit tile's peak grey level above DarkLevel, its off frame's pixels above DarkLevel left out (0 with no
    /// spot): a search row's at its brightness, a pass row's the search's at the brightness found; -1 on any other row.</summary>
    public int Peak { get; set; }
    public string Detail { get; set; }

    /// <summary>An error row: nothing measured, why in Detail.</summary>
    public static TileCheckRow Error(string why)
    {
        var row = Empty("error");
        row.Detail = Regex.Replace(why ?? string.Empty, "[,;\"\\s]+", " ").Trim();
        return row;
    }

    /// <summary>A search row: the frame's mean level and the brightness shown; DarkLevel and Peak the search sets.</summary>
    public static TileCheckRow Search(string tile, double sentHarpTime, double shownHarpTime, int shownFrame, double frameHarpTime, long frameId, int width, int height, double meanLevel, int brightness)
    {
        var row = Empty("search");
        row.Tile = tile ?? string.Empty;
        row.SentHarpTime = sentHarpTime;
        row.ShownHarpTime = shownHarpTime;
        row.ShownFrame = shownFrame;
        row.FrameHarpTime = frameHarpTime;
        row.FrameId = frameId;
        row.Width = width;
        row.Height = height;
        row.MeanLevel = meanLevel;
        row.Brightness = brightness;
        return row;
    }

    /// <summary>A zone row: the tile's zone pixels, nothing else measured.</summary>
    public static TileCheckRow Zone(string tile, int pixels)
    {
        var row = Empty("zone");
        row.Tile = tile;
        row.ZonePixels = pixels;
        return row;
    }

    static TileCheckRow Empty(string state)
    {
        return new TileCheckRow { State = state, Tile = string.Empty, SentHarpTime = double.NaN, ShownHarpTime = double.NaN, ShownFrame = -1, FrameHarpTime = double.NaN, FrameId = -1,
                                  Width = -1, Height = -1, MeanLevel = double.NaN, PixelsAbove = -1, CentroidX = double.NaN, CentroidY = double.NaN,
                                  Left = -1, Top = -1, Right = -1, Bottom = -1, OverlapPixels = -1, OverlapTile = string.Empty, ZonePixels = -1,
                                  Brightness = -1, Threshold = -1, DarkLevel = -1, Peak = -1, Detail = string.Empty };
    }

    static string Number(double value, string format)
    {
        return double.IsNaN(value) ? string.Empty : value.ToString(format, Preflight.Invariant);
    }

    static string Count(long value)
    {
        return value < 0 ? string.Empty : value.ToString(Preflight.Invariant);
    }

    /// <summary>The row as CSV, in TileCheck.Header's order; an unknown number is empty.</summary>
    public string ToCsv()
    {
        return string.Join(",", new[]
        {
            State, Tile, Number(SentHarpTime, "F6"), Number(ShownHarpTime, "F6"), Count(ShownFrame), Number(FrameHarpTime, "F6"), Count(FrameId), Count(Width), Count(Height),
            Number(MeanLevel, "0.###"), Count(PixelsAbove), Number(CentroidX, "0.###"), Number(CentroidY, "0.###"),
            Count(Left), Count(Top), Count(Right), Count(Bottom), Count(OverlapPixels), OverlapTile, Count(ZonePixels),
            Count(Brightness), Count(Threshold), Count(DarkLevel), Count(Peak), Detail,
        });
    }
}

/// <summary>One step of the tile check: the arena's state to send now (null for none, empty for every tile off, else the tile
/// lit white) at Brightness (1 to 255, LedFrame.WithBrightness), and the row of the frame just measured (null for none).</summary>
public class TileCheckStep
{
    public string Light { get; set; }
    public int Brightness { get; set; }
    public TileCheckRow Row { get; set; }
}

/// <summary>The lit spots in an 8-bit grey frame, as the task's tile mapper finds them (coen-arena-localization TileMapper.cs
/// LitSpots, itself the LED map calibration's; the two must move together): runs of 8-connected pixels above a grey level, a
/// run under a smallest size (a hot pixel) not counted.</summary>
public static class TileCheckSpots
{
    /// <summary>The brightest pixel of any spot of at least <paramref name="minPixels"/> pixels above <paramref name="level"/>;
    /// 0 with none. The frame is <paramref name="width"/> bytes a row.</summary>
    public static int Peak(byte[] gray, int width, int height, int level, int minPixels)
    {
        var seen = new bool[width * height];
        var stack = new Stack<int>();
        int best = 0;
        for (int start = 0; start < width * height; start++)
        {
            if (seen[start] || gray[start] <= level) continue;
            int count = 0, peak = 0;
            seen[start] = true;
            stack.Push(start);
            while (stack.Count > 0)
            {
                int at = stack.Pop(), x = at % width, y = at / width;
                count++;
                peak = Math.Max(peak, gray[at]);
                for (int ny = Math.Max(0, y - 1); ny <= Math.Min(height - 1, y + 1); ny++)
                {
                    for (int nx = Math.Max(0, x - 1); nx <= Math.Min(width - 1, x + 1); nx++)
                    {
                        int next = ny * width + nx;
                        if (seen[next] || gray[next] <= level) continue;
                        seen[next] = true;
                        stack.Push(next);
                    }
                }
            }
            if (count >= minPixels) best = Math.Max(best, peak);
        }
        return best;
    }

    /// <summary>The frame's dark level: the lowest grey level, 0 to 254, with no spot of <paramref name="minPixels"/> or more
    /// above it, so a few hot pixels do not count; 255 when there is one at every level.</summary>
    public static int DarkLevel(byte[] gray, int width, int height, int minPixels)
    {
        // A spot above a level lies inside one above any lower level, so the levels with none are one run up to 254.
        if (Peak(gray, width, height, 254, minPixels) > 0) return 255;
        int low = 0, high = 254;
        while (low < high)
        {
            int mid = (low + high) / 2;
            if (Peak(gray, width, height, mid, minPixels) > 0) low = mid + 1;
            else high = mid;
        }
        return low;
    }
}

/// <summary>
/// The LED arena's tile check, apart from Bonsai so a test can run it, one grey camera frame at a time, as the task's tile
/// mapper lights the tiles (coen-arena-localization TileMapper.cs TileMapping; the two must move together), each state
/// measured on the SettleFrames-th frame from the first after the arena said it showed it (Shown: its Arduino's Bitmask
/// shown line, which comes once the brightness packet a new brightness needs, the frame and the LEDs' update are all done,
/// about 20 ms after the send and more at a new brightness; paired with the send by its frame number, see Shown), so
/// SettleFrames covers only the camera's own delay; a state
/// the arena has not said it showed within ShownSeconds of camera time stops the check (Closing then holds one error row,
/// its last command every tile off at rig.yml's brightness). First the task's search for a brightness and threshold: every
/// tile off, its dark level D (TileCheckSpots.DarkLevel: the lowest grey level with no spot of MinSpotPixels above it); then
/// each tile lit white alone at rig.yml's brightness, every tile off between, its peak the brightest pixel of its spots above
/// D (TileCheckSpots.Peak), the off frame before it leaving out every pixel already above D; the first tile peaking under
/// D + PeakMargin starts the tiles again at the next brightness of Ladder above rig.yml's, and at 255 every tile is lit and
/// any still dim stops the check, naming them (Closing then holds one error row). Once every tile peaks PeakMargin above D,
/// the threshold T is halfway between D and the dimmest tile's peak, at most 254 (rig.yml's tileMapping.threshold is not
/// read). Then the pass at that brightness and T: every tile off, each tile lit white, then off; done after the last tile's
/// off is measured, its last command every tile off at rig.yml's brightness. The pass is 2 x tiles + 1 states and the search
/// 1 + 2 x tiles for each brightness it tries through to its last tile (fewer when a tile is dim sooner), each the arena's
/// confirmation and SettleFrames frames. It measures only (Bonsai measures), with lib-coen-rigs' LitRegion: each frame's mean level, its pixels above T
/// with their centroid and bounding box, on a lit frame leaving out the pixels already above it on the off frame before and
/// counting those an earlier tile already had (LitLabels), and once done each tile's zone (ZoneCounts), all as the task's
/// TileMapping takes them, so the judge can apply the task's own rules.
/// </summary>
public class TileCheck
{
    /// <summary>The check's file's header, TileCheckRow.ToCsv's columns.</summary>
    public const string Header = "state,tile,sentHarpTime,shownHarpTime,shownFrame,frameHarpTime,frameId,width,height,meanLevel,pixelsAbove,centroidX,centroidY,left,top,right,bottom,overlapPixels,overlapTile,zonePixels,brightness,threshold,darkLevel,peak,detail";

    /// <summary>The brightnesses the search may light the tiles at, dimmest first, as the task's TileMapping.Ladder; it starts
    /// at rig.yml's and takes only those above it.</summary>
    public static readonly int[] Ladder = { 1, 2, 4, 8, 16, 32, 64, 128, 255 };

    /// <summary>How far above D every tile's peak must be, the task's TileMapper.PeakMargin.</summary>
    public const int DefaultPeakMargin = 40;

    /// <summary>The smallest run of pixels counted as a spot, the task's TileMapper.MinSpotPixels.</summary>
    public const int DefaultMinSpotPixels = 3;

    /// <summary>How long, in seconds of camera time from a send, the arena may take to say it showed the frame: longer than
    /// the LedArena piece waits for each answer (its ReplySeconds, 2 s), which stops the workflow itself on a board that
    /// does not answer, so this ends only a check that does not hear the answers (its .Data not given to CheckTiles).</summary>
    public const double DefaultShownSeconds = 3;

    /// <summary>How many frame numbers a Bitmask shown line can carry: the piece's frame number's low 16 bits.</summary>
    public const int FrameNumbers = 65536;

    readonly string[] tiles;
    readonly int rigBrightness;
    readonly int settleFrames;
    readonly int peakMargin;
    readonly int minSpotPixels;
    readonly int[] rungs;
    readonly int[] peaks;  // each tile's peak at the rung searched
    readonly List<int> dim = new List<int>();   // at 255, the tiles that peaked too low
    int rung;
    int darkLevel = -1;
    int threshold = -1;    // T, once the search is done
    bool searching = true;
    int searched = -1;     // the search's tile lit (or last lit) at this rung, -1 before the first
    byte[] searchOff;      // the search's all-off frame before the tile lit, packed
    LitLabels labels;   // each pixel's first lit tile, 1-based; 0 for none
    LitRegion background;   // the pixels above the threshold on the last off frame, left out of the next lit tile's
    TileCheckRow[] closing;
    int width, height;
    int next;           // the tile lit, or to light next
    bool lit;
    bool started;
    bool done;
    int frames;         // frames since the arena said it showed the last send
    double sentAt;      // the Harp time of the frame the last send was made on
    bool awaiting;      // the last send not yet said shown by the arena
    double shownAt = double.NaN;    // the Harp time of the first frame after the arena said so
    int heard = -1;     // the frame number of the last Bitmask shown line heard, -1 before the first
    int awaited = -1;   // the frame number the last send waits for, -1 for any (no line heard before it)
    int shownFrame = -1;    // the frame number that confirmed the last send, -1 before

    /// <summary>The check of <paramref name="tiles"/>, its search starting at rig.yml's <paramref name="rigBrightness"/>, with the
    /// task's PeakMargin and MinSpotPixels.</summary>
    public TileCheck(IList<string> tiles, int rigBrightness, int settleFrames)
        : this(tiles, rigBrightness, settleFrames, DefaultPeakMargin, DefaultMinSpotPixels)
    {
    }

    public TileCheck(IList<string> tiles, int rigBrightness, int settleFrames, int peakMargin, int minSpotPixels)
    {
        if (tiles == null) throw new ArgumentNullException("tiles");
        if (tiles.Count == 0) throw new ArgumentException("TileCheck: rig.yml's arena has no tiles to light.");
        if (tiles.Any(string.IsNullOrEmpty) || tiles.Distinct().Count() != tiles.Count) throw new ArgumentException("TileCheck: every tile needs its own name.");
        if (rigBrightness < 1 || rigBrightness > 255) throw new ArgumentException("TileCheck: rig.yml's brightness " + rigBrightness + " is not 1 to 255.");
        if (settleFrames < 1) throw new ArgumentException("TileCheck: SettleFrames " + settleFrames + " must be 1 or more.");
        if (peakMargin < 1 || peakMargin > 255) throw new ArgumentException("TileCheck: PeakMargin " + peakMargin + " is not 1 to 255.");
        if (minSpotPixels < 1) throw new ArgumentException("TileCheck: MinSpotPixels " + minSpotPixels + " must be 1 or more.");
        this.tiles = tiles.ToArray();
        this.rigBrightness = rigBrightness;
        this.settleFrames = settleFrames;
        this.peakMargin = peakMargin;
        this.minSpotPixels = minSpotPixels;
        rungs = new[] { rigBrightness }.Concat(Ladder.Where(b => b > rigBrightness)).ToArray();
        peaks = new int[this.tiles.Length];
        ShownSeconds = DefaultShownSeconds;
        Arena = "the LED arena";
    }

    /// <summary>Gets or sets how long, in seconds of camera time from a send, the arena may take to say it showed the frame
    /// (DefaultShownSeconds) before the check stops.</summary>
    public double ShownSeconds { get; set; }

    /// <summary>Gets or sets the arena's name, for the error of a frame never said shown (LedArena-Main).</summary>
    public string Arena { get; set; }

    /// <summary>Gets whether the last state sent waits for the arena to say it showed it.</summary>
    public bool Awaiting { get { return awaiting; } }

    /// <summary>Gets the frame number the last send waits for (0 to 65535), or -1 when it takes the first line heard.</summary>
    public int Awaited { get { return awaited; } }

    /// <summary>
    /// The arena said it showed frame <paramref name="frame"/> (its Arduino's Bitmask shown line, the number it echoes,
    /// 0 to 65535). Only the line for the frame the last send became shows it, and its SettleFrames count from the next
    /// camera frame; any other line is ignored (a line before the first send, a late or repeated line for an earlier
    /// frame, or one for a frame something else sent). The send's frame is the one after the last line heard before it:
    /// the LedArena piece numbers every frame it writes one after the other (lib-coen-rigs LedArenaLink.WriteFrame),
    /// writes one packet at a time (a keep-alive or brightness packet carries no frame number), stops the workflow on an
    /// answer out of order, and this check sends a state only once the one before was shown, so the next frame the piece
    /// writes is this send's while nothing else sends the arena's Commands during the check (src\arena.bonsai: nothing
    /// does; a frame that did would be missed here and the check stops at ShownSeconds naming the frame it waited for).
    /// A send with no line heard before it (a check's first, as a rule) takes the first line heard after it.
    /// </summary>
    public void Shown(int frame)
    {
        if (frame < 0 || frame >= FrameNumbers) throw new ArgumentOutOfRangeException("frame", frame, "TileCheck: a Bitmask shown line's frame number is 0 to 65535.");
        var paired = awaiting && !done && (awaited < 0 || frame == awaited);
        heard = frame;
        if (!paired) return;
        awaiting = false;
        frames = 0;
        shownFrame = frame;
    }

    /// <summary>Gets whether every state has been measured, or the search stopped.</summary>
    public bool Done { get { return done; } }

    /// <summary>Gets whether the search for the brightness and threshold is still running.</summary>
    public bool Searching { get { return searching; } }

    /// <summary>Gets the brightness the tiles are lit at now: the search's rung, then the brightness found.</summary>
    public int Brightness { get { return rungs[rung]; } }

    /// <summary>Gets the threshold T the search found; -1 before.</summary>
    public int Threshold { get { return threshold; } }

    /// <summary>Gets the first all-off frame's dark level D; -1 before.</summary>
    public int DarkLevel { get { return darkLevel; } }

    /// <summary>Gets how many tiles the pass has had their lit frame measured.</summary>
    public int Measured { get { return searching ? 0 : lit ? next : Math.Min(next, tiles.Length); } }

    /// <summary>Gets how many tiles the check lights.</summary>
    public int Count { get { return tiles.Length; } }

    /// <summary>Gets where the check has got to, for a check stopped by its time limit.</summary>
    public string Progress
    {
        get
        {
            if (!searching) return Measured + " of " + tiles.Length + " tiles measured at brightness " + Brightness + " and threshold " + threshold;
            return "the search at brightness " + Brightness + " had reached tile " + (searched + 1) + " of " + tiles.Length;
        }
    }

    /// <summary>Gets the rows that close the file once done: one zone row a tile, in the tiles' order, or the error row of a
    /// search that found no brightness; empty before.</summary>
    public IList<TileCheckRow> Closing { get { return closing ?? new TileCheckRow[0]; } }

    /// <summary>The step after one 8-bit grey frame (<paramref name="stride"/> bytes a row) taken at Harp time
    /// <paramref name="harpTime"/>; the first frame turns every tile off.</summary>
    public TileCheckStep Step(byte[] gray, int width, int height, int stride, double harpTime, long frameId)
    {
        if (done) throw new InvalidOperationException("TileCheck: the check is done.");
        if (gray == null || width < 1 || height < 1 || stride < width || gray.Length < stride * (height - 1) + width)
            throw new ArgumentException("TileCheck: the frame's size does not match its pixels.");
        if (!started)
        {
            started = true;
            this.width = width;
            this.height = height;
            labels = new LitLabels(width, height);
            return Send(null, string.Empty, Brightness, harpTime);
        }
        if (width != this.width || height != this.height)
            throw new InvalidOperationException(string.Format("TileCheck: the camera's frame is {0}x{1}, not {2}x{3} as the first.", width, height, this.width, this.height));
        if (awaiting)
        {
            if (harpTime - sentAt <= ShownSeconds) return new TileCheckStep();
            var which = awaited < 0 ? string.Empty : string.Format(Preflight.Invariant, " for frame {0} (the one after frame {1}, the last it said it showed before the send)", awaited, (awaited + FrameNumbers - 1) % FrameNumbers);
            return Stop(null, harpTime, string.Format(Preflight.Invariant,
                "{0} did not say it showed the frame sent at Harp time {1:F3} within {2:0.###} s: no Bitmask shown line{4} from its Arduino came on {0}.Data, which each state waits for before its settleFrames are counted ({3}); check that the workflow gives CheckTiles {0}.Data, that nothing else sends {0}.Commands during the check, and the arena's USB cable",
                Arena, sentAt, ShownSeconds, Progress, which));
        }
        if (frames == 0) shownAt = harpTime;
        if (++frames < settleFrames) return new TileCheckStep();
        frames = 0;
        if (searching) return Search(gray, stride, harpTime, frameId);
        var row = Measure(gray, stride, harpTime, frameId);
        if (lit)
        {
            lit = false;
            next++;
            return Send(row, string.Empty, Brightness, harpTime);
        }
        if (next < tiles.Length)
        {
            lit = true;
            return Send(row, tiles[next], Brightness, harpTime);
        }
        done = true;
        var counts = ZoneCounts(labels.ToArray(), width, height, tiles.Length);
        closing = tiles.Select((t, i) => TileCheckRow.Zone(t, counts[i])).ToArray();
        // The last command: every tile off at rig.yml's brightness, as the task's mapping ends.
        return Send(row, string.Empty, rigBrightness, harpTime);
    }

    TileCheckStep Send(TileCheckRow row, string light, int brightness, double harpTime)
    {
        sentAt = harpTime;
        shownAt = double.NaN;
        shownFrame = -1;
        frames = 0;
        awaiting = !done;
        awaited = heard < 0 ? -1 : (heard + 1) % FrameNumbers;
        return new TileCheckStep { Light = light, Brightness = brightness, Row = row };
    }

    // One search frame, as the task's TileMapping.Step and Measure: an all-off frame gives the dark level (the first) and the
    // next tile's background; a lit one its tile's peak, under D + PeakMargin starting the tiles again at the next rung.
    TileCheckStep Search(byte[] gray, int stride, double harpTime, long frameId)
    {
        var frame = Packed(gray, stride);
        long sum = 0;
        foreach (var level in frame) sum += level;
        var row = TileCheckRow.Search(lit ? tiles[searched] : string.Empty, sentAt, shownAt, shownFrame, harpTime, frameId, width, height, (double)sum / frame.Length, Brightness);
        if (lit)
        {
            lit = false;
            var peak = peaks[searched] = TileCheckSpots.Peak(Own(frame, searchOff, darkLevel), width, height, darkLevel, minSpotPixels);
            row.DarkLevel = darkLevel;
            row.Peak = peak;
            if (peak < darkLevel + peakMargin)
            {
                if (rung + 1 < rungs.Length)
                {
                    row.Detail = "under " + (darkLevel + peakMargin) + ": the tiles again at brightness " + rungs[rung + 1];
                    rung++;
                    searched = -1;
                }
                else dim.Add(searched);
            }
            // Every tile off, at the brightness the next tile is lit at, so a new rung's brightness is in force before it.
            return Send(row, string.Empty, Brightness, harpTime);
        }
        if (darkLevel < 0)
        {
            darkLevel = TileCheckSpots.DarkLevel(frame, width, height, minSpotPixels);
            if (darkLevel + peakMargin > 255)
            {
                row.DarkLevel = darkLevel;
                return Stop(row, harpTime, string.Format("with every tile off the camera sees a spot of {0} pixels or more up to grey level {1} so no tile can show {2} grey levels above it: take the light or reflection (a status light or the room's lights) out of the camera's view and check again", minSpotPixels, darkLevel, peakMargin));
            }
        }
        row.DarkLevel = darkLevel;
        if (searched + 1 < tiles.Length)
        {
            searched++;
            searchOff = frame;
            lit = true;
            return Send(row, tiles[searched], Brightness, harpTime);
        }
        if (dim.Count > 0) return Stop(row, harpTime, Dim());
        threshold = Math.Min(254, (int)Math.Round((darkLevel + peaks.Min()) / 2.0, MidpointRounding.AwayFromZero));
        searching = false;
        // The pass from its own all-off frame, at the brightness found.
        return Send(row, string.Empty, Brightness, harpTime);
    }

    // The search stopped: done, the error row to close the file, every tile off at rig.yml's brightness.
    TileCheckStep Stop(TileCheckRow row, double harpTime, string why)
    {
        done = true;
        var error = TileCheckRow.Error(why);
        error.Brightness = Brightness;
        error.DarkLevel = darkLevel;
        closing = new[] { error };
        return Send(row, string.Empty, rigBrightness, harpTime);
    }

    // As the task's TileMapping.Dim, naming each tile still dim at 255.
    string Dim()
    {
        var why = string.Format("(the dark level {0} plus PeakMargin {1})", darkLevel, peakMargin);
        var named = string.Join(" ", dim.Select(i => tiles[i] + " (peak " + peaks[i] + ")"));
        if (dim.Count == tiles.Length)
            return "the camera sees no tile even at brightness 255: each tile alone needs a peak grey level of " + (darkLevel + peakMargin) + " or more " + why + " and " + named + " did not: check the camera's infrared filter and lens cap and exposure and that the LEDs light";
        return "at brightness 255 the other tiles showed but " + named + " peaked under " + (darkLevel + peakMargin) + " " + why + ": check those tiles' LEDs and wiring";
    }

    // The frame's pixels with the padding dropped, width bytes a row.
    byte[] Packed(byte[] gray, int stride)
    {
        var packed = new byte[width * height];
        for (int y = 0; y < height; y++) Array.Copy(gray, y * stride, packed, y * width, width);
        return packed;
    }

    // The lit frame with every pixel above the level in the all-off frame before it set to 0 (the task's TileMapping.Own).
    static byte[] Own(byte[] lit, byte[] off, int level)
    {
        var own = (byte[])lit.Clone();
        for (int i = 0; i < own.Length; i++) if (off[i] > level) own[i] = 0;
        return own;
    }

    TileCheckRow Measure(byte[] gray, int stride, double harpTime, long frameId)
    {
        var all = LitRegion.Above(gray, width, height, stride, threshold);
        var region = all;
        if (lit)
        {
            // As the task's TileMapping.Map: a pixel already above the threshold on the off frame before is no tile's.
            var own = (byte[])gray.Clone();
            for (int y = 0; y < height; y++) for (int x = 0; x < width; x++) if (background.IsLit(x, y)) own[y * stride + x] = 0;
            region = LitRegion.Above(own, width, height, stride, threshold);
        }
        else background = all;
        var overlap = lit ? labels.Add(region, next + 1) : null;
        return new TileCheckRow
        {
            State = lit ? "lit" : "off",
            Tile = lit ? tiles[next] : string.Empty,
            SentHarpTime = sentAt,
            ShownHarpTime = shownAt,
            ShownFrame = shownFrame,
            FrameHarpTime = harpTime,
            FrameId = frameId,
            Width = width,
            Height = height,
            MeanLevel = all.MeanLevel,
            PixelsAbove = region.PixelCount,
            CentroidX = region.CentroidX,
            CentroidY = region.CentroidY,
            Left = region.Left,
            Top = region.Top,
            Right = region.Right,
            Bottom = region.Bottom,
            OverlapPixels = lit ? overlap.Pixels : -1,
            OverlapTile = lit && overlap.MostLabel > 0 ? tiles[overlap.MostLabel - 1] : string.Empty,
            ZonePixels = -1,
            Brightness = Brightness,
            Threshold = threshold,
            DarkLevel = darkLevel,
            Peak = lit ? peaks[next] : -1,
            Detail = string.Empty,
        };
    }
    /// <summary>
    /// Each tile's zone pixel count, as coen-arena-localization's TileMap makes its zones (TileMap's constructor and Zones; the two
    /// must move together): a tile's zone is the convex hull of the pixels it took (label i + 1), a taken pixel staying its
    /// tile's and an untaken one in two hulls going to the tile whose taken pixels' centroid is nearer, the earlier on a tie;
    /// 0 for a tile that took no pixel.
    /// </summary>
    public static int[] ZoneCounts(int[] labels, int width, int height, int count)
    {
        var edges = new List<long[]>[count];
        var sumX = new double[count];
        var sumY = new double[count];
        var pixels = new int[count];
        var box = new int[count][];   // left, top, right, bottom
        for (int i = 0; i < count; i++) edges[i] = new List<long[]>();
        for (int y = 0; y < height; y++)
        {
            var first = new int[count];
            var last = new int[count];
            for (int x = 0; x < width; x++)
            {
                int label = labels[y * width + x];
                if (label == 0) continue;
                int i = label - 1;
                if (box[i] == null) box[i] = new[] { x, y, x, y };
                pixels[i]++;
                sumX[i] += x;
                sumY[i] += y;
                box[i][0] = Math.Min(box[i][0], x);
                box[i][1] = Math.Min(box[i][1], y);
                box[i][2] = Math.Max(box[i][2], x);
                box[i][3] = Math.Max(box[i][3], y);
                if (last[i] == 0) first[i] = x + 1;
                last[i] = x + 1;
            }
            for (int i = 0; i < count; i++)
            {
                if (last[i] == 0) continue;
                edges[i].Add(new long[] { first[i] - 1, y });
                if (last[i] != first[i]) edges[i].Add(new long[] { last[i] - 1, y });
            }
        }
        var cx = new double[count];
        var cy = new double[count];
        for (int i = 0; i < count; i++) if (pixels[i] > 0) { cx[i] = sumX[i] / pixels[i]; cy[i] = sumY[i] / pixels[i]; }
        Func<int, int, int, double> distance = (i, x, y) => (x - cx[i]) * (x - cx[i]) + (y - cy[i]) * (y - cy[i]);
        var zone = (int[])labels.Clone();
        for (int i = 0; i < count; i++)
        {
            if (box[i] == null) continue;
            var hull = Hull(edges[i]);
            for (int y = box[i][1]; y <= box[i][3]; y++)
            {
                for (int x = box[i][0]; x <= box[i][2]; x++)
                {
                    int at = y * width + x;
                    if (labels[at] != 0 || !Inside(hull, x, y)) continue;
                    int owner = zone[at];
                    if (owner == 0 || distance(i, x, y) < distance(owner - 1, x, y)) zone[at] = i + 1;
                }
            }
        }
        var counts = new int[count];
        foreach (var label in zone) if (label > 0) counts[label - 1]++;
        return counts;
    }

    static long Cross(long[] o, long[] a, long x, long y)
    {
        return (a[0] - o[0]) * (y - o[1]) - (a[1] - o[1]) * (x - o[0]);
    }

    // The convex hull (Andrew's monotone chain), as TileMap.Hull.
    static List<long[]> Hull(List<long[]> points)
    {
        var sorted = points.OrderBy(p => p[0]).ThenBy(p => p[1]).ToList();
        if (sorted.Count < 3) return sorted;
        var hull = new List<long[]>();
        foreach (var pass in new[] { sorted, Enumerable.Reverse(sorted).ToList() })
        {
            int start = hull.Count;
            foreach (var p in pass)
            {
                while (hull.Count >= start + 2 && Cross(hull[hull.Count - 2], hull[hull.Count - 1], p[0], p[1]) <= 0) hull.RemoveAt(hull.Count - 1);
                hull.Add(p);
            }
            hull.RemoveAt(hull.Count - 1);
        }
        return hull;
    }

    // On or inside the hull, as TileMap.Inside.
    static bool Inside(List<long[]> hull, long x, long y)
    {
        for (int k = 0; k < hull.Count; k++)
        {
            if (Cross(hull[k], hull[(k + 1) % hull.Count], x, y) < 0) return false;
        }
        return true;
    }
}

/// <summary>
/// The LED arena's part of a check (coen_qc_preflight_rig.led_arena judges it): proves each rig.yml tile lights, as the
/// arena's camera sees it and as the task maps it. From the check's start, the arena's frames (LedFrame.FromTiles against
/// its entry, each tile white; LedFrame.Off; each with LedFrame.WithBrightness) for its Commands, in TileCheck's order: the
/// task's search for a brightness (rig.yml's ledArena brightness, raised along TileCheck.Ladder only while a tile is too dim)
/// and a threshold (halfway between the dark level and the dimmest tile's peak; rig.yml's tileMapping.threshold is not
/// read), then each tile measured at them; each state measured on the SettleFrames-th (rig.yml's tileMapping.settleFrames)
/// camera frame from the first after the arena said it showed it (each line its Arduino sends, on the arena's .Data: the
/// Bitmask shown line, LedArenaLink.FrameShown, paired with the send by the frame number it echoes, TileCheck.Shown,
/// recorded as shownFrame), not from the send, as the LED map calibration (coen-qc-calibrate-led-map
/// LedSweep) waits; every row written to the check's &lt;arena&gt;.csv (LedArena-Main.csv, TileCheck.Header), the
/// search's first, each tile's zone row last, then the file closed and the output completed with every tile off at rig.yml's
/// brightness. Its file ends in one error row, and the output completes, when no brightness shows every tile (the tiles
/// still dim at 255 named), when rig.yml's arena watches another camera than Camera, when a frame cannot be read, when the
/// arena has not said it showed a state within ShownSeconds of camera time (3 s), or at LimitSeconds (55, inside the
/// check's 60 s part deadline), every tile off at rig.yml's brightness. Bonsai measures:
/// nothing here judges a tile.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Lights each rig.yml tile of the LED arena in turn for its camera and writes what the camera saw to the check's <arena>.csv, each state measured settleFrames camera frames after the arena says it showed it; gives the arena's frames for its Commands, then completes with every tile off. Inputs: the camera's frames, the arena (LedArena-Main), the check, the lines the arena's Arduino sends (LedArena-Main.Data).")]
public class CheckTiles
{
    public CheckTiles()
    {
        Camera = "Camera-Overhead";
        LimitSeconds = 55;
        PeakMargin = TileCheck.DefaultPeakMargin;
        MinSpotPixels = TileCheck.DefaultMinSpotPixels;
        ShownSeconds = TileCheck.DefaultShownSeconds;
    }

    [Description("The camera whose frames come in: rig.yml's ledArena entry must name it as its camera (ArenaHardware's Camera-Overhead).")]
    public string Camera { get; set; }

    [Description("Seconds from the check's start after which the part ends with an error row and every tile off: inside the check's 60 s part deadline.")]
    public double LimitSeconds { get; set; }

    [Description("How many grey levels above the all-off frame's dark level every tile's brightest pixel must be before the tiles are measured at that brightness: the task's TileMapper.PeakMargin (40).")]
    public int PeakMargin { get; set; }

    [Description("The smallest run of pixels counted as a spot, for the dark level and each tile's peak: the task's TileMapper.MinSpotPixels (3).")]
    public int MinSpotPixels { get; set; }

    [Description("Seconds of camera time from a send after which a state the arena has not said it showed (no Bitmask shown line on its .Data) ends the part with an error row and every tile off: longer than the LedArena piece's own 2 s wait for each answer.")]
    public double ShownSeconds { get; set; }

    /// <summary>The check's file: the arena's name and .csv in the check's folder.</summary>
    public static string FilePath(CheckStarted check, string arena)
    {
        return Path.Combine(check.Folder, arena + ".csv");
    }

    public IObservable<LedFrame> Process(IObservable<Timestamped<VideoDataFrame>> frames, IObservable<NamedDevice<LedArena>> arena, IObservable<CheckStarted> check, IObservable<string> lines)
    {
        return Process(frames.Select(f => Tuple.Create(f.Value.Image, f.Seconds, f.Value.ChunkData.FrameID)), arena, check, lines);
    }

    /// <summary>The same from each frame's image, Harp time and frame id.</summary>
    public IObservable<LedFrame> Process(IObservable<Tuple<IplImage, double, long>> frames, IObservable<NamedDevice<LedArena>> arena, IObservable<CheckStarted> check, IObservable<string> lines)
    {
        var camera = Camera;
        var limit = TimeSpan.FromSeconds(LimitSeconds);
        var peakMargin = PeakMargin;
        var minSpotPixels = MinSpotPixels;
        var shownSeconds = ShownSeconds;
        return arena.Take(1).Zip(check.Take(1), Tuple.Create).SelectMany(pair => Observable.Create<LedFrame>(observer =>
        {
            var gate = new object();
            var device = pair.Item1;
            var settings = device.Settings;
            var writer = new StreamWriter(FilePath(pair.Item2, device.Name), false, new UTF8Encoding(false));
            writer.WriteLine(TileCheck.Header);
            var ended = false;
            TileCheck core = null;
            // Every tile off, rig.yml's brightness put back when it is one the arena takes (TileCheck refuses any other).
            var off = settings != null && settings.Brightness >= 1 && settings.Brightness <= 255 ? LedFrame.Off.WithBrightness((byte)settings.Brightness) : LedFrame.Off;
            // Every frame is sent under the gate and only before the end, so a late timer's every-tile-off can never be
            // followed by a tile a frame lit, and the output never has two senders at once.
            // An error row and the end, every tile off first when the check may have lit one.
            Action<string, bool> fail = (why, lit) =>
            {
                lock (gate)
                {
                    if (ended) return;
                    writer.WriteLine(TileCheckRow.Error(why).ToCsv());
                    if (lit) observer.OnNext(off);
                    ended = true;
                    writer.Dispose();
                }
                observer.OnCompleted();
            };
            if (settings == null || settings.TileMapping == null)
            {
                fail(device.Name + " has no rig.yml entry with its tileMapping", false);
                return Disposable.Empty;
            }
            if (settings.Camera != camera)
            {
                fail(device.Name + "'s camera is " + settings.Camera + " in rig.yml and the preflight measures " + camera + "'s frames", false);
                return Disposable.Empty;
            }
            var tiles = settings.Tiles == null ? new List<string>() : settings.Tiles.Keys.ToList();
            try { core = new TileCheck(tiles, settings.Brightness, settings.TileMapping.SettleFrames, peakMargin, minSpotPixels) { ShownSeconds = shownSeconds, Arena = device.Name }; }
            catch (ArgumentException error)
            {
                fail(error.Message, false);
                return Disposable.Empty;
            }
            // The frame numbers of the arena's Bitmask shown lines, queued without the gate (ConcurrentQueue takes no lock):
            // the piece sends each line under its own lock, and a frame is sent into it (its lock taken) under the gate, so
            // taking the gate here could deadlock the two. Each camera frame hands the core the numbers come since the last,
            // in order, before its step; the core pairs them with its sends (TileCheck.Shown).
            var shownFrames = new ConcurrentQueue<int>();
            var replies = lines.Subscribe(line =>
            {
                int number;
                if (line != null && line.StartsWith(LedArenaLink.FrameShown, StringComparison.Ordinal) &&
                    int.TryParse(line.Substring(LedArenaLink.FrameShown.Length), NumberStyles.None, Preflight.Invariant, out number) &&
                    number < TileCheck.FrameNumbers)
                    shownFrames.Enqueue(number);
            }, error => fail(device.Name + ".Data failed: " + error.Message, true));
            var timer = Observable.Timer(limit).Subscribe(_ =>
            {
                string progress;
                lock (gate) progress = core.Progress;
                fail("not done in " + limit.TotalSeconds.ToString(Preflight.Invariant) + " s: " + progress, true);
            });
            var watched = frames.Subscribe(frame =>
            {
                TileCheckStep step = null;
                string why = null;
                var end = false;
                lock (gate)
                {
                    if (ended) return;
                    try
                    {
                        int number;
                        while (shownFrames.TryDequeue(out number)) core.Shown(number);
                        int width, height, stride;
                        var gray = LitRegion.Gray(frame.Item1, out width, out height, out stride);
                        step = core.Step(gray, width, height, stride, frame.Item2, frame.Item3);
                        if (step.Row != null) writer.WriteLine(step.Row.ToCsv());
                        foreach (var closing in core.Closing) writer.WriteLine(closing.ToCsv());
                    }
                    catch (Exception error) { why = error.Message; }
                    if (why == null)
                    {
                        if (step.Light != null)
                        {
                            var shown = step.Light.Length == 0 ? LedFrame.Off : LedFrame.FromTiles(settings, step.Light, 255, 255, 255);
                            observer.OnNext(shown.WithBrightness((byte)step.Brightness));
                        }
                        if (core.Done)
                        {
                            ended = end = true;
                            writer.Dispose();
                        }
                    }
                }
                if (why != null) fail(camera + "'s frame was not measured: " + why, true);
                else if (end) observer.OnCompleted();
            }, observer.OnError, () => fail(camera + "'s frames ended", true));
            return new CompositeDisposable(watched, replies, timer, Disposable.Create(() =>
            {
                lock (gate)
                {
                    ended = true;
                    writer.Dispose();
                }
            }));
        }));
    }
}
