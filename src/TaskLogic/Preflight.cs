using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reactive.Disposables;
using System.Reactive.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Bonsai;
using Bonsai.Harp;
using CoenRigs.Core;
using CoenRigs.Devices;
using CoenRigs.Rigs;
using CoenRigs.Video;
using OpenCV.Net;

// What only the preflight does, beside the lab's pieces (the rig list) and its check (CoenRigs.Devices PreflightChecks):
// never a device opened here (Pip, 16 Nov 2026): the projector's timing recorded (the sync square's pattern sent into lib-coen-rigs' SyncSquare, and its frame rows and the photodiode's events written), the LED arena's tiles lit one by one for its camera (each frame sent into the arena piece's Commands, what the camera saw written), and the dome's by-hand commands (SyncSquare, WhiteField, PlaySpeakers), each dropped while a check runs. C# 5: no interpolation, no ?. and no property initialisers. Bonsai measures: nothing here judges a device; coen_qc_preflight_rig.judge does.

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

/// <summary>
/// One camera frame the LED arena's tile check measured, a row of the check's LedArena-&lt;Entry&gt;.csv (TileCheck.Header):
/// State off (every tile off) or lit (Tile lit white), or error (Detail says why, nothing measured). Raw numbers only:
/// coen_qc_preflight_rig.led_arena judges them.
/// </summary>
public class TileCheckRow
{
    public string State { get; set; }
    public string Tile { get; set; }
    /// <summary>The Harp time of the frame on which the state's LED frame was sent.</summary>
    public double SentHarpTime { get; set; }
    /// <summary>The Harp time of the frame measured, SettleFrames frames after the send.</summary>
    public double FrameHarpTime { get; set; }
    public long FrameId { get; set; }
    public int Width { get; set; }
    public int Height { get; set; }
    /// <summary>The image's mean grey level, 0 to 255.</summary>
    public double MeanLevel { get; set; }
    /// <summary>Pixels above rig.yml's tileMapping.threshold, as the task's tile mapper takes a lit tile's pixels.</summary>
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
    public string Detail { get; set; }

    /// <summary>An error row: nothing measured, why in Detail.</summary>
    public static TileCheckRow Error(string why)
    {
        return new TileCheckRow { State = "error", Tile = string.Empty, SentHarpTime = double.NaN, FrameHarpTime = double.NaN, FrameId = -1,
                                  Width = -1, Height = -1, MeanLevel = double.NaN, PixelsAbove = -1, CentroidX = double.NaN, CentroidY = double.NaN,
                                  Left = -1, Top = -1, Right = -1, Bottom = -1, OverlapPixels = -1, OverlapTile = string.Empty,
                                  Detail = Regex.Replace(why ?? string.Empty, "[,;\"\\s]+", " ").Trim() };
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
            State, Tile, Number(SentHarpTime, "F6"), Number(FrameHarpTime, "F6"), Count(FrameId), Count(Width), Count(Height),
            Number(MeanLevel, "0.###"), Count(PixelsAbove), Number(CentroidX, "0.###"), Number(CentroidY, "0.###"),
            Count(Left), Count(Top), Count(Right), Count(Bottom), Count(OverlapPixels), OverlapTile, Detail,
        });
    }
}

/// <summary>One step of the tile check: the arena's state to send now (null for none, empty for every tile off, else the tile
/// lit white) and the row of the frame just measured (null for none).</summary>
public class TileCheckStep
{
    public string Light { get; set; }
    public TileCheckRow Row { get; set; }
}

/// <summary>
/// The LED arena's tile check, apart from Bonsai so a test can run it, one grey camera frame at a time, as the task's tile
/// mapper lights the tiles (coen-av-arena TileMapping): every tile off, then each tile in rig.yml's order lit white, then
/// off, each state measured on the SettleFrames-th frame after it is sent; done after the last tile's off is measured.
/// So 2 x tiles + 1 states, (2 x tiles + 1) x SettleFrames + 1 frames: 25 tiles at 5 frames each is 256 frames, 5.1 s at
/// 50 frames a second. It measures only (Bonsai measures): each frame's mean level, its pixels above Threshold with their
/// centroid and bounding box, and on a lit frame the pixels an earlier tile already had.
/// </summary>
public class TileCheck
{
    /// <summary>The check's file's header, TileCheckRow.ToCsv's columns.</summary>
    public const string Header = "state,tile,sentHarpTime,frameHarpTime,frameId,width,height,meanLevel,pixelsAbove,centroidX,centroidY,left,top,right,bottom,overlapPixels,overlapTile,detail";

    readonly string[] tiles;
    readonly int threshold;
    readonly int settleFrames;
    int[] labels;       // each pixel's first lit tile, 1-based; 0 for none
    int width, height;
    int next;           // the tile lit, or to light next
    bool lit;
    bool started;
    bool done;
    int frames;         // frames since the last send
    double sentAt;      // the Harp time of the frame the last send was made on

    public TileCheck(IList<string> tiles, int threshold, int settleFrames)
    {
        if (tiles == null) throw new ArgumentNullException("tiles");
        if (tiles.Any(string.IsNullOrEmpty) || tiles.Distinct().Count() != tiles.Count) throw new ArgumentException("TileCheck: every tile needs its own name.");
        if (threshold < 0 || threshold > 255) throw new ArgumentException("TileCheck: Threshold " + threshold + " is not 0 to 255.");
        if (settleFrames < 1) throw new ArgumentException("TileCheck: SettleFrames " + settleFrames + " must be 1 or more.");
        this.tiles = tiles.ToArray();
        this.threshold = threshold;
        this.settleFrames = settleFrames;
    }

    /// <summary>Gets whether every state has been measured.</summary>
    public bool Done { get { return done; } }

    /// <summary>Gets how many tiles have had their lit frame measured.</summary>
    public int Measured { get { return lit ? next : Math.Min(next, tiles.Length); } }

    /// <summary>Gets how many tiles the check lights.</summary>
    public int Count { get { return tiles.Length; } }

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
            labels = new int[width * height];
            sentAt = harpTime;
            return new TileCheckStep { Light = string.Empty };
        }
        if (width != this.width || height != this.height)
            throw new InvalidOperationException(string.Format("TileCheck: the camera's frame is {0}x{1}, not {2}x{3} as the first.", width, height, this.width, this.height));
        if (++frames < settleFrames) return new TileCheckStep();
        frames = 0;
        var row = Measure(gray, stride, harpTime, frameId);
        string light;
        if (lit)
        {
            lit = false;
            next++;
            light = string.Empty;
        }
        else if (next < tiles.Length)
        {
            lit = true;
            light = tiles[next];
        }
        else
        {
            done = true;
            light = null;
        }
        if (light != null) sentAt = harpTime;
        return new TileCheckStep { Light = light, Row = row };
    }

    TileCheckRow Measure(byte[] gray, int stride, double harpTime, long frameId)
    {
        long sum = 0, sumX = 0, sumY = 0;
        int count = 0, left = -1, top = -1, right = -1, bottom = -1;
        var overlaps = new int[tiles.Length + 1];
        var label = lit ? next + 1 : 0;
        for (int y = 0; y < height; y++)
        {
            for (int x = 0; x < width; x++)
            {
                int level = gray[y * stride + x];
                sum += level;
                if (level <= threshold) continue;
                count++;
                sumX += x;
                sumY += y;
                if (left < 0 || x < left) left = x;
                if (right < x) right = x;
                if (top < 0) top = y;
                bottom = y;
                if (label == 0) continue;
                var at = y * width + x;
                if (labels[at] == 0) labels[at] = label;
                else overlaps[labels[at]]++;
            }
        }
        var first = 0;
        for (int k = 1; k < overlaps.Length; k++) if (overlaps[k] > overlaps[first]) first = k;
        return new TileCheckRow
        {
            State = lit ? "lit" : "off",
            Tile = lit ? tiles[next] : string.Empty,
            SentHarpTime = sentAt,
            FrameHarpTime = harpTime,
            FrameId = frameId,
            Width = width,
            Height = height,
            MeanLevel = (double)sum / (width * height),
            PixelsAbove = count,
            CentroidX = count > 0 ? (double)sumX / count : double.NaN,
            CentroidY = count > 0 ? (double)sumY / count : double.NaN,
            Left = left,
            Top = top,
            Right = right,
            Bottom = bottom,
            OverlapPixels = lit ? overlaps.Sum() : -1,
            OverlapTile = lit && first > 0 ? tiles[first - 1] : string.Empty,
            Detail = string.Empty,
        };
    }

    /// <summary>The image's grey pixels, <paramref name="stride"/> bytes a row; an 8-bit grey or BGR image only.</summary>
    public static byte[] Gray(IplImage image, out int width, out int height, out int stride)
    {
        if (image == null) throw new ArgumentNullException("image");
        if (image.Depth != IplDepth.U8 || (image.Channels != 1 && image.Channels != 3))
            throw new InvalidOperationException("the camera's frames are " + image.Depth + " with " + image.Channels + " channels, and the tile check reads 8-bit grey or BGR");
        var gray = image;
        if (image.Channels == 3)
        {
            gray = new IplImage(image.Size, IplDepth.U8, 1);
            CV.CvtColor(image, gray, ColorConversion.Bgr2Gray);
        }
        width = gray.Width;
        height = gray.Height;
        stride = gray.WidthStep;
        var pixels = new byte[stride * height];
        Marshal.Copy(gray.ImageData, pixels, 0, pixels.Length);
        if (!ReferenceEquals(gray, image)) gray.Dispose();
        return pixels;
    }
}

/// <summary>
/// The LED arena's part of a check (coen_qc_preflight_rig.led_arena judges it): proves each rig.yml tile lights, as the
/// arena's camera sees it. From the check's start, the arena's frames (LedFrame.FromTiles against its entry, each tile
/// white; LedFrame.Off) for its Commands, in TileCheck's order, each state measured SettleFrames (rig.yml's
/// tileMapping.settleFrames) camera frames after it is sent, against rig.yml's tileMapping.threshold; every row written
/// to the check's &lt;arena&gt;.csv (LedArena-Main.csv, TileCheck.Header), then the file closed and the output completed with
/// every tile off. Its file holds one error row, and the output completes, when rig.yml's arena watches another camera
/// than Camera, when a frame cannot be read, or at LimitSeconds (55, inside the check's 60 s part deadline) with every tile
/// off. Bonsai measures: nothing here judges a tile.
/// </summary>
[Combinator]
[WorkflowElementCategory(ElementCategory.Combinator)]
[Description("Lights each rig.yml tile of the LED arena in turn for its camera and writes what the camera saw to the check's <arena>.csv; gives the arena's frames for its Commands, then completes with every tile off. Inputs: the camera's frames, the arena (LedArena-Main), the check.")]
public class CheckTiles
{
    public CheckTiles()
    {
        Camera = "Camera-Overhead";
        LimitSeconds = 55;
    }

    [Description("The camera whose frames come in: rig.yml's ledArena entry must name it as its camera (ArenaHardware's Camera-Overhead).")]
    public string Camera { get; set; }

    [Description("Seconds from the check's start after which the part ends with an error row and every tile off: inside the check's 60 s part deadline.")]
    public double LimitSeconds { get; set; }

    /// <summary>The check's file: the arena's name and .csv in the check's folder.</summary>
    public static string FilePath(CheckStarted check, string arena)
    {
        return Path.Combine(check.Folder, arena + ".csv");
    }

    public IObservable<LedFrame> Process(IObservable<Timestamped<VideoDataFrame>> frames, IObservable<NamedDevice<LedArena>> arena, IObservable<CheckStarted> check)
    {
        return Process(frames.Select(f => Tuple.Create(f.Value.Image, f.Seconds, f.Value.ChunkData.FrameID)), arena, check);
    }

    /// <summary>The same from each frame's image, Harp time and frame id.</summary>
    public IObservable<LedFrame> Process(IObservable<Tuple<IplImage, double, long>> frames, IObservable<NamedDevice<LedArena>> arena, IObservable<CheckStarted> check)
    {
        var camera = Camera;
        var limit = TimeSpan.FromSeconds(LimitSeconds);
        return arena.Take(1).Zip(check.Take(1), Tuple.Create).SelectMany(pair => Observable.Create<LedFrame>(observer =>
        {
            var gate = new object();
            var device = pair.Item1;
            var settings = device.Settings;
            var writer = new StreamWriter(FilePath(pair.Item2, device.Name), false, new UTF8Encoding(false));
            writer.WriteLine(TileCheck.Header);
            var ended = false;
            TileCheck core = null;
            Action finish = () =>
            {
                lock (gate)
                {
                    if (ended) return;
                    ended = true;
                    writer.Dispose();
                }
                observer.OnCompleted();
            };
            // An error row and the end, every tile off first when the check may have lit one.
            Action<string, bool> fail = (why, off) =>
            {
                lock (gate)
                {
                    if (ended) return;
                    writer.WriteLine(TileCheckRow.Error(why).ToCsv());
                }
                if (off) observer.OnNext(LedFrame.Off);
                finish();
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
            try { core = new TileCheck(tiles, settings.TileMapping.Threshold, settings.TileMapping.SettleFrames); }
            catch (ArgumentException error)
            {
                fail(error.Message, false);
                return Disposable.Empty;
            }
            var timer = Observable.Timer(limit).Subscribe(_ =>
            {
                int measured;
                lock (gate) measured = core.Measured;
                fail("not done in " + limit.TotalSeconds.ToString(Preflight.Invariant) + " s: " + measured + " of " + core.Count + " tiles measured", true);
            });
            var watched = frames.Subscribe(frame =>
            {
                TileCheckStep step = null;
                string why = null;
                lock (gate)
                {
                    if (ended) return;
                    try
                    {
                        int width, height, stride;
                        var gray = TileCheck.Gray(frame.Item1, out width, out height, out stride);
                        step = core.Step(gray, width, height, stride, frame.Item2, frame.Item3);
                        if (step.Row != null) writer.WriteLine(step.Row.ToCsv());
                    }
                    catch (Exception error) { why = error.Message; }
                }
                if (why != null)
                {
                    fail(camera + "'s frame was not measured: " + why, true);
                    return;
                }
                if (step.Light != null)
                    observer.OnNext(step.Light.Length == 0 ? LedFrame.Off : LedFrame.FromTiles(settings, step.Light, 255, 255, 255));
                if (core.Done) finish();
            }, observer.OnError, () => fail(camera + "'s frames ended", true));
            return new CompositeDisposable(watched, timer, Disposable.Create(() =>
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
