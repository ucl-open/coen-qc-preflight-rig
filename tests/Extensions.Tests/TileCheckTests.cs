using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reactive.Linq;
using System.Reactive.Subjects;
using System.Runtime.InteropServices;
using CoenRigs.Core;
using CoenRigs.Devices;
using CoenRigs.Rigs;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OpenCV.Net;

// The LED arena's tile check (Preflight.cs TileCheck, CheckTiles) on a synthetic arena: a 40 x 30 grey image, background 10,
// each tile a 4 x 4 square at 200 where it sits, shown from the frame after its LED frame is sent.
[TestClass]
public class TileCheckTests
{
    const int Width = 40, Height = 30, Threshold = 100;

    static readonly Dictionary<string, int[]> Places = new Dictionary<string, int[]>
    {
        { "tile01", new[] { 2, 2 } }, { "tile02", new[] { 20, 2 } }, { "tile03", new[] { 2, 20 } },
    };

    static byte[] Image(string shown, Dictionary<string, int[]> places)
    {
        var gray = Enumerable.Repeat((byte)10, Width * Height).ToArray();
        int[] at;
        if (!string.IsNullOrEmpty(shown) && places.TryGetValue(shown, out at))
            for (int y = at[1]; y < at[1] + 4; y++) for (int x = at[0]; x < at[0] + 4; x++) gray[y * Width + x] = 200;
        return gray;
    }

    // Every step until the check is done, the arena showing the last state sent from the next frame on, a frame each 20 ms.
    static List<TileCheckStep> Run(TileCheck check, Dictionary<string, int[]> places)
    {
        var steps = new List<TileCheckStep>();
        string shown = null;
        for (long id = 0; !check.Done && id < 1000; id++)
        {
            var step = check.Step(Image(shown, places), Width, Height, Width, id * 0.02, id);
            steps.Add(step);
            if (step.Light != null) shown = step.Light;
        }
        return steps;
    }

    [TestMethod]
    public void EachTileIsLitInTurnBetweenOffsAndMeasuredWhereItSits()
    {
        var check = new TileCheck(new[] { "tile01", "tile02", "tile03" }, Threshold, 2);
        var steps = Run(check, Places);
        Assert.AreEqual((2 * 3 + 1) * 2 + 1, steps.Count, "(2 x tiles + 1) states, each 2 frames after its send, and the first frame");
        CollectionAssert.AreEqual(new[] { "", "tile01", "", "tile02", "", "tile03", "" }, steps.Where(s => s.Light != null).Select(s => s.Light).ToArray());
        var rows = steps.Where(s => s.Row != null).Select(s => s.Row).ToList();
        CollectionAssert.AreEqual(new[] { "off", "lit", "off", "lit", "off", "lit", "off" }, rows.Select(r => r.State).ToArray());
        CollectionAssert.AreEqual(new[] { "", "tile01", "", "tile02", "", "tile03", "" }, rows.Select(r => r.Tile).ToArray());
        foreach (var off in rows.Where(r => r.State == "off"))
        {
            Assert.AreEqual(0, off.PixelsAbove);
            Assert.AreEqual(10, off.MeanLevel, 1e-9);
            Assert.IsTrue(double.IsNaN(off.CentroidX) && off.Left == -1 && off.OverlapPixels == -1);
        }
        var lit = rows.Where(r => r.State == "lit").ToList();
        foreach (var row in lit)
        {
            var at = Places[row.Tile];
            Assert.AreEqual(16, row.PixelsAbove, row.Tile);
            Assert.AreEqual(at[0] + 1.5, row.CentroidX, 1e-9, row.Tile);
            Assert.AreEqual(at[1] + 1.5, row.CentroidY, 1e-9, row.Tile);
            CollectionAssert.AreEqual(new[] { at[0], at[1], at[0] + 3, at[1] + 3 }, new[] { row.Left, row.Top, row.Right, row.Bottom }, row.Tile);
            Assert.AreEqual(0, row.OverlapPixels, row.Tile);
            Assert.AreEqual(10 + 16 * 190.0 / (Width * Height), row.MeanLevel, 1e-9);
            Assert.AreEqual(row.SentHarpTime + 2 * 0.02, row.FrameHarpTime, 1e-9, "measured on the SettleFrames-th frame after its send");
        }
        Assert.AreEqual(3, check.Measured);
        CollectionAssert.AreEqual(new[] { "zone,tile01", "zone,tile02", "zone,tile03" }, check.Zones.Select(z => z.State + "," + z.Tile).ToArray());
        CollectionAssert.AreEqual(new[] { 16, 16, 16 }, check.Zones.Select(z => z.ZonePixels).ToArray(), "each 4 x 4 tile's hull");
    }

    [TestMethod]
    public void APatchBrightWithEveryTileOffIsLeftOutOfTheNextTileAsTheTaskLeavesItOut()
    {
        // A 2 x 2 status light at (30, 20) in every frame: counted on the off rows, no lit tile's (coen-av-arena TileMapping.Capture).
        var steps = new List<TileCheckStep>();
        var check = new TileCheck(new[] { "tile01", "tile02" }, Threshold, 1);
        string shown = null;
        for (long id = 0; !check.Done && id < 100; id++)
        {
            var gray = Image(shown, Places);
            for (int y = 20; y < 22; y++) for (int x = 30; x < 32; x++) gray[y * Width + x] = 200;
            var step = check.Step(gray, Width, Height, Width, id * 0.02, id);
            steps.Add(step);
            if (step.Light != null) shown = step.Light;
        }
        var rows = steps.Where(s => s.Row != null).Select(s => s.Row).ToList();
        CollectionAssert.AreEqual(new[] { 4, 16, 4, 16, 4 }, rows.Select(r => r.PixelsAbove).ToArray());
        var lit = rows.First(r => r.Tile == "tile01");
        Assert.AreEqual(3.5, lit.CentroidX, 1e-9);
        Assert.AreEqual(10 + 20 * 190.0 / (Width * Height), lit.MeanLevel, 1e-9, "the mean over the whole frame");
        CollectionAssert.AreEqual(new[] { 16, 16 }, check.Zones.Select(z => z.ZonePixels).ToArray());
    }

    [TestMethod]
    public void AZoneIsTheHullOfTheTilesPixelsAndALitPixelStaysItsOwnTiles()
    {
        // As coen-av-arena's TileMap: tile 1 a 4 x 4 ring, its dark middle in its zone but for the two pixels tile 3 lit
        // there; tile 2 a 3 x 3 square; tile 4 lit nothing.
        const int w = 12, h = 12;
        var labels = new int[w * h];
        for (int y = 1; y <= 4; y++) for (int x = 1; x <= 4; x++) if (x == 1 || x == 4 || y == 1 || y == 4) labels[y * w + x] = 1;
        for (int y = 6; y <= 8; y++) for (int x = 6; x <= 8; x++) labels[y * w + x] = 2;
        labels[2 * w + 2] = labels[3 * w + 3] = 3;
        CollectionAssert.AreEqual(new[] { 14, 9, 2, 0 }, TileCheck.ZoneCounts(labels, w, h, 4), "a tile with no pixel has no zone");
    }

    [TestMethod]
    public void ADarkTileHasNoPixelsAndATileWhereAnotherLitOverlapsIt()
    {
        var places = new Dictionary<string, int[]> { { "tile01", new[] { 2, 2 } }, { "tile03", new[] { 3, 3 } } };
        var rows = Run(new TileCheck(new[] { "tile01", "tile02", "tile03" }, Threshold, 1), places)
            .Where(s => s.Row != null && s.Row.State == "lit").ToDictionary(s => s.Row.Tile, s => s.Row);
        Assert.AreEqual(0, rows["tile02"].PixelsAbove);
        Assert.IsTrue(double.IsNaN(rows["tile02"].CentroidX));
        Assert.AreEqual(9, rows["tile03"].OverlapPixels, "the 3 x 3 pixels tile01 had");
        Assert.AreEqual("tile01", rows["tile03"].OverlapTile);
        var dark = rows["tile02"].ToCsv().Split(',');
        Assert.IsTrue(dark[8] == "0" && dark[9] == "" && dark[11] == "", "no centroid or box with no pixel: " + string.Join(",", dark));
    }

    [TestMethod]
    public void ARowHasTheHeadersColumnsAndAnErrorRowNoCommaOfItsOwn()
    {
        var columns = TileCheck.Header.Split(',').Length;
        var row = Run(new TileCheck(new[] { "tile01" }, Threshold, 1), Places).First(s => s.Row != null).Row;
        Assert.AreEqual(columns, row.ToCsv().Split(',').Length);
        var error = TileCheckRow.Error("a, b; c\nd").ToCsv();
        Assert.AreEqual(columns, error.Split(',').Length);
        StringAssert.StartsWith(error, "error,");
        StringAssert.EndsWith(error, ",a b c d");
    }

    [TestMethod]
    public void TheCheckRefusesWhatTheTaskWouldAndAFrameOfAnotherSize()
    {
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01", "tile01" }, Threshold, 1));
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01" }, 256, 1));
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01" }, Threshold, 0));
        var check = new TileCheck(new[] { "tile01" }, Threshold, 1);
        check.Step(Image(null, Places), Width, Height, Width, 0, 0);
        Assert.ThrowsException<InvalidOperationException>(() => check.Step(new byte[20 * 10], 20, 10, 20, 0.02, 1));
    }

    static LedArena Arena(string camera)
    {
        return new LedArena
        {
            PortName = "COM11", LedCount = 48, Camera = camera,
            TileMapping = new ArenaTileMapping { Threshold = Threshold, SettleFrames = 2 },
            Tiles = new Dictionary<string, LedTile>
            {
                { "tile01", new LedTile { FirstLed = 0, LedCount = 16 } },
                { "tile02", new LedTile { FirstLed = 16, LedCount = 16 } },
                { "tile03", new LedTile { FirstLed = 32, LedCount = 16 } },
            },
        };
    }

    static IplImage Frame(string shown)
    {
        var image = new IplImage(new Size(Width, Height), IplDepth.U8, 1);
        var gray = Image(shown, Places);
        for (int y = 0; y < Height; y++) Marshal.Copy(gray, y * Width, image.ImageData + y * image.WidthStep, Width);
        return image;
    }

    // The part as the workflow runs it: the arena's frames for its Commands, the tile its first LED names shown from the
    // next camera frame; every row in the check's LedArena-Main.csv, then every tile off and the end.
    static string[] RunPart(string camera, out List<LedFrame> sent, out bool completed)
    {
        var folder = Path.Combine(Path.GetTempPath(), "TileCheckTests", Guid.NewGuid().ToString("N")) + Path.DirectorySeparatorChar;
        Directory.CreateDirectory(folder);
        var arena = Arena(camera);
        var frames = new Subject<Tuple<IplImage, double, long>>();
        var shown = (string)null;
        var commands = new List<LedFrame>();
        var done = false;
        var check = new CheckStarted { Id = "20261216-120000", Folder = folder, Devices = new[] { "LedArena-Main" }, Kinds = new[] { "ledArena" } };
        using (new CheckTiles().Process(frames, Observable.Return(new NamedDevice<LedArena>("LedArena-Main", arena)), Observable.Return(check))
            .Subscribe(f =>
            {
                commands.Add(f);
                shown = f.On.Count == 0 ? "" : arena.Tiles.First(t => f.On[t.Value.FirstLed]).Key;
            }, () => done = true))
        {
            for (long id = 0; !done && id < 1000; id++) frames.OnNext(Tuple.Create(Frame(shown), id * 0.02, id));
        }
        sent = commands;
        completed = done;
        var lines = File.ReadAllLines(CheckTiles.FilePath(check, "LedArena-Main"));
        Directory.Delete(folder, true);
        return lines;
    }

    [TestMethod]
    public void ThePartLightsEachTileWritesItsRowsAndEndsWithEveryTileOff()
    {
        List<LedFrame> sent;
        bool completed;
        var lines = RunPart("Camera-Overhead", out sent, out completed);
        Assert.IsTrue(completed);
        Assert.AreEqual(TileCheck.Header, lines[0]);
        CollectionAssert.AreEqual(new[] { "off", "lit", "off", "lit", "off", "lit", "off", "zone", "zone", "zone" }, lines.Skip(1).Select(l => l.Split(',')[0]).ToArray());
        CollectionAssert.AreEqual(new[] { "16", "16", "16" }, lines.Skip(8).Select(l => l.Split(',')[17]).ToArray(), "each tile's zone pixels");
        CollectionAssert.AreEqual(new[] { "16", "16", "16" }, lines.Skip(1).Where(l => l.StartsWith("lit,")).Select(l => l.Split(',')[8]).ToArray());
        Assert.AreEqual(7, sent.Count);
        Assert.AreEqual(0, sent.Last().On.Count, "every tile off at the end");
        Assert.IsTrue(sent[1].On.Take(16).All(on => on) && !sent[1].On.Skip(16).Any(on => on), "tile01 alone");
        Assert.IsTrue(sent[1].Red == 255 && sent[1].Green == 255 && sent[1].Blue == 255, "white");
    }

    [TestMethod]
    public void AnArenaWatchedByAnotherCameraIsAnErrorRowAndLightsNothing()
    {
        List<LedFrame> sent;
        bool completed;
        var lines = RunPart("Camera-Face", out sent, out completed);
        Assert.IsTrue(completed);
        Assert.AreEqual(2, lines.Length);
        StringAssert.StartsWith(lines[1], "error,");
        StringAssert.Contains(lines[1], "LedArena-Main's camera is Camera-Face in rig.yml and the preflight measures Camera-Overhead's frames");
        Assert.AreEqual(0, sent.Count);
    }
}
