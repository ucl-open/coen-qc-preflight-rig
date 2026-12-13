using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reactive.Disposables;
using System.Reactive.Linq;
using System.Text;
using Bonsai;
using Bonsai.Harp;
using CoenRigs.Devices;
using CoenRigs.Rigs;

// What only the preflight does, beside the lab's pieces (the rig list) and its check (CoenRigs.Devices PreflightChecks):
// never a device opened here (Pip, 16 Nov 2026): the speakers' test sounds counted, and the projector's timing
// recorded (the sync square's pattern on each frame and each photodiode event, Harp-stamped). C# 5: no interpolation, no ?. and no property initialisers. Bonsai measures: nothing here judges a device; coen_qc_preflight_rig.judge does.

static class Preflight
{
    public static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;
}

/// <summary>
/// The speakers' bursts sent, for the live devices metric (whether each was heard is the judge's, from the microphone's
/// recording; Pip, 13 Dec 2026): each sound the mixer is sent (SpeakerMixer's MixerStimulusSounds, past its
/// CheckMixerStarted, on its way to AppendBuffer) counted for every rig.yml speaker whose channel carries sound in it,
/// one line on stderr each. Gives the counts at once with every speaker at 0, then after each sound; into
/// PreflightChecks' SpeakerSounds.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Counts the sounds sent to the mixer for each rig.yml speaker, by the channels that carry sound; one stderr line each. Inputs: the mixer's sounds, RigConfigs.")]
public class CountSpeakerSounds
{
    /// <summary>The counts, at once with every speaker at 0, then after each sound with sound on a speaker's channel.</summary>
    public IObservable<SpeakerSounds> Process(IObservable<OpenCV.Net.Mat> sounds, IObservable<LabRig> rig)
    {
        return Observable.Create<SpeakerSounds>(observer =>
        {
            var gate = new object();
            string[] names = null;
            int[] channels = null, counts = null;
            var listed = rig.Take(1).Subscribe(r =>
            {
                var speakers = r.SpeakerArray == null || r.SpeakerArray.Speakers == null ? new Dictionary<string, Speaker>() : r.SpeakerArray.Speakers;
                SpeakerSounds first;
                lock (gate)
                {
                    names = speakers.Keys.ToArray();
                    channels = speakers.Values.Select(s => s == null ? -1 : s.Channel).ToArray();
                    counts = new int[names.Length];
                    first = Snapshot(names, counts);
                }
                observer.OnNext(first);
            }, observer.OnError);
            var heard = sounds.Subscribe(sound =>
            {
                SpeakerSounds now;
                lock (gate)
                {
                    if (names == null || sound == null) return;
                    var any = false;
                    for (var i = 0; i < names.Length; i++)
                    {
                        if (channels[i] < 0 || channels[i] >= sound.Rows) continue;
                        using (var row = sound.GetRow(channels[i]))
                        {
                            if (OpenCV.Net.CV.CountNonZero(row) == 0) continue;
                        }
                        counts[i]++;
                        any = true;
                        Console.Error.WriteLine("preflight: SpeakerArray " + names[i] + " test sound " + counts[i].ToString(Preflight.Invariant) + " sent to the mixer");
                    }
                    if (!any) return;
                    now = Snapshot(names, counts);
                }
                observer.OnNext(now);
            }, observer.OnError);
            return new CompositeDisposable(listed, heard);
        });
    }

    static SpeakerSounds Snapshot(string[] names, int[] counts)
    {
        return new SpeakerSounds { Names = (string[])names.Clone(), Counts = (int[])counts.Clone() };
    }
}

/// <summary>
/// Each input stamped with the Harp clock's time as it comes (Pip, 13 Dec 2026: the projector's timing): the clock's
/// last tick (Timestamp, the generator's 1 kHz timer in Harp seconds) plus the time since that tick on this PC's
/// Stopwatch. The tick reaches the PC a little after the generator stamped it, so a time is that little early, the
/// same for every input. Nothing is given before the clock's first tick.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Each input stamped with the Harp clock's time as it comes: its last tick plus the time since on the PC's Stopwatch. Inputs: the values, the Harp clock in seconds (Timestamp).")]
public class HarpNow
{
    public IObservable<Timestamped<TSource>> Process<TSource>(IObservable<TSource> source, IObservable<double> clock)
    {
        return Observable.Create<Timestamped<TSource>>(observer =>
        {
            var gate = new object();
            var watch = Stopwatch.StartNew();
            var tick = double.NaN;
            var at = 0L;
            var ticks = clock.Subscribe(seconds =>
            {
                lock (gate)
                {
                    tick = seconds;
                    at = watch.ElapsedTicks;
                }
            }, observer.OnError);
            var values = source.Subscribe(value =>
            {
                double now;
                lock (gate)
                {
                    if (double.IsNaN(tick)) return;
                    now = tick + (double)(watch.ElapsedTicks - at) / Stopwatch.Frequency;
                }
                observer.OnNext(Timestamped.Create(value, now));
            }, observer.OnError, observer.OnCompleted);
            return new CompositeDisposable(ticks, values);
        });
    }
}

/// <summary>
/// The sync square's colour on each frame for the projector's closed loop (coen_qc_preflight_rig.projector_timing;
/// Pip, 13 Dec 2026): from the first Go, each frame the render loop draws with its number from Go and whether the
/// square is white on it: white for LeadFrames (the judge learns the light's pulses from them), then one bit of a
/// 9-bit m-sequence a frame for CodeFrames (Pattern; 511 is the whole sequence, 2.1 s at 240 Hz), then white for
/// TailFrames, after which nothing. A bit a frame, never runs or a rhythm: a 120 Hz light cycle samples a 240 Hz
/// picture once or a few times a cycle, and only a pattern with no rhythm reads back unambiguously at any phase.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("The sync square's colour on each frame from Go: white for LeadFrames, an m-sequence bit a frame for CodeFrames, white for TailFrames. Inputs: the frames (DrawStimuli), Go. Gives (frame, its number from Go, white).")]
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

    public IObservable<Tuple<TSource, int, bool>> Process<TSource, TGo>(IObservable<TSource> frames, IObservable<TGo> go)
    {
        return go.Take(1).SelectMany(_ =>
        {
            var bits = Pattern(CodeFrames);
            var lead = LeadFrames;
            return frames.Take(LeadFrames + CodeFrames + TailFrames).Select((frame, k) =>
            {
                var code = k - lead;
                return Tuple.Create(frame, k, code < 0 || code >= bits.Length || bits[code]);
            });
        });
    }
}

/// <summary>
/// The projector's timing rows for its judge (coen_qc_preflight_rig.projector_timing), written to FileName as
/// kind,harpTime,value,frame from the first frame for RecordSeconds, then the file closed and the output completed:
/// `frame` each frame ProjectorCode gives (value 1 white, 0 black; frame its number from Go), stamped by HarpNow, and
/// `photodiode` each DigitalInputState event (register 32) of the board, by the board's own timestamp. Bonsai
/// measures: nothing here judges.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Writes the projector's timing rows (kind,harpTime,value,frame: frame, photodiode) to FileName from the first frame for RecordSeconds. Inputs: ProjectorCode's frames, Harp-stamped, and the Behavior board's messages.")]
public class WriteProjectorTiming
{
    public WriteProjectorTiming()
    {
        RecordSeconds = 3.5;
    }

    [Description("The file the rows are written to, replaced: beside RawFile, <RawFile stem>-ProjectorTiming.csv.")]
    public string FileName { get; set; }

    [Description("Seconds of rows from the first frame: the pattern's frames at 240 Hz (3.1 s) and its light after.")]
    public double RecordSeconds { get; set; }

    const int DigitalInputState = 32;

    public IObservable<string> Process<TFrame>(IObservable<Timestamped<Tuple<TFrame, int, bool>>> frames,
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
                write("frame," + f.Seconds.ToString("F6", Preflight.Invariant) + "," + (f.Value.Item3 ? "1" : "0") + "," +
                      f.Value.Item2.ToString(Preflight.Invariant));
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
