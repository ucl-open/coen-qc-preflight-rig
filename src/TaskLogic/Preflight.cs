using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reactive.Disposables;
using System.Reactive.Linq;
using System.Text;
using Bonsai;
using Bonsai.Harp;
using CoenRigs.Devices;

// What only the preflight does, beside the lab's pieces (the rig list) and its check (CoenRigs.Devices PreflightChecks):
// never a device opened here (Pip, 16 Nov 2026): the projector's timing recorded (the sync square's pattern sent into lib-coen-rigs' SyncSquare, and its frame rows and the photodiode's events written), and the dome's by-hand commands (SyncSquare, WhiteField, PlaySpeakers), each dropped while a check runs. C# 5: no interpolation, no ?. and no property initialisers. Bonsai measures: nothing here judges a device; coen_qc_preflight_rig.judge does.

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
/// A by-hand command (SyncSquare, WhiteField, PlaySpeakers) passed on only while no check runs: the check metric's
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
