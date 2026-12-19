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
// each tile a 4 x 4 square where it sits, shown from the frame on which the arena says it showed its LED frame (its Bitmask
// shown line, TileCheck.Shown), its grey level growing with the brightness sent (Lit: 200 at rig.yml's brightness 10, 255
// from 13 up), so the search's dark level D is 10.
[TestClass]
public class TileCheckTests
{
    const int Width = 40, Height = 30, RigBrightness = 10;

    static readonly Dictionary<string, int[]> Places = new Dictionary<string, int[]>
    {
        { "tile01", new[] { 2, 2 } }, { "tile02", new[] { 20, 2 } }, { "tile03", new[] { 2, 20 } },
    };

    static readonly string[] Three = { "tile01", "tile02", "tile03" };

    // A tile's grey level at a brightness: 10 + gain x brightness, at most 255.
    static Func<string, int, int> Gains(params int[] gains)
    {
        return (tile, brightness) => Math.Min(255, 10 + gains[Array.IndexOf(Three, tile)] * brightness);
    }

    static readonly Func<string, int, int> Lit = Gains(19, 19, 19);

    static byte[] Image(string shown, int brightness, Dictionary<string, int[]> places, Func<string, int, int> level)
    {
        var gray = Enumerable.Repeat((byte)10, Width * Height).ToArray();
        int[] at;
        if (!string.IsNullOrEmpty(shown) && places.TryGetValue(shown, out at))
            for (int y = at[1]; y < at[1] + 4; y++) for (int x = at[0]; x < at[0] + 4; x++) gray[y * Width + x] = (byte)level(shown, brightness);
        return gray;
    }

    // The arena's number for the first state sent: the piece's frame numbers go on from frames shown before the check, and
    // the Bitmask shown line carries their low 16 bits, so the check's numbers wrap past 65535 to 0.
    const int First = 65530;

    // Every step until the check is done, a frame each 20 ms. A line for frame First - 1 comes before the first frame (a
    // frame shown before the check, no state's). The arena shows the last state sent at its brightness, and says so
    // (Shown, its next frame number), lag frames after the frame it was sent on, before the next frame's step: from the
    // next frame with lag 0; never with lag -1. With stale, a late repeat of the line for the frame before comes on the
    // frame after each send, before the send's own. patch, when given, marks each frame (a light with every tile off).
    static List<TileCheckStep> Run(TileCheck check, Dictionary<string, int[]> places, Func<string, int, int> level, Action<byte[]> patch, int lag, bool stale = false)
    {
        var steps = new List<TileCheckStep>();
        string shown = null, sent = null;
        int brightness = RigBrightness, sentBrightness = RigBrightness;
        long showAt = -1, staleAt = -1;
        var number = First - 1;
        check.Shown(number);
        for (long id = 0; !check.Done && id < 50000; id++)
        {
            if (id == staleAt) check.Shown(number);
            if (id == showAt)
            {
                shown = sent;
                brightness = sentBrightness;
                number = (number + 1) % TileCheck.FrameNumbers;
                check.Shown(number);
            }
            var gray = Image(shown, brightness, places, level);
            if (patch != null) patch(gray);
            var step = check.Step(gray, Width, Height, Width, id * 0.02, id);
            steps.Add(step);
            if (step.Light != null)
            {
                sent = step.Light;
                sentBrightness = step.Brightness;
                showAt = lag < 0 ? -1 : id + 1 + lag;
                staleAt = stale ? id + 1 : -1;
            }
        }
        return steps;
    }

    static List<TileCheckStep> Run(TileCheck check, Dictionary<string, int[]> places, Func<string, int, int> level, Action<byte[]> patch)
    {
        return Run(check, places, level, patch, 0);
    }

    static List<TileCheckStep> Run(TileCheck check, Dictionary<string, int[]> places)
    {
        return Run(check, places, Lit, null);
    }

    static List<TileCheckRow> Pass(IEnumerable<TileCheckStep> steps)
    {
        return steps.Where(s => s.Row != null && s.Row.State != "search").Select(s => s.Row).ToList();
    }

    [TestMethod]
    public void TheSearchThenEachTileIsLitInTurnBetweenOffsAndMeasuredWhereItSits()
    {
        var check = new TileCheck(Three, RigBrightness, 2);
        var steps = Run(check, Places);
        Assert.AreEqual((1 + 2 * 3 + 2 * 3 + 1) * 2 + 1, steps.Count, "the search's 1 + 2 x tiles states, the pass's 2 x tiles + 1, each 2 frames after its send, and the first frame");
        var round = new[] { "tile01", "", "tile02", "", "tile03", "" };
        CollectionAssert.AreEqual(new[] { "" }.Concat(round).Concat(new[] { "" }).Concat(round).Concat(new[] { "" }).ToArray(),
                                  steps.Where(s => s.Light != null).Select(s => s.Light).ToArray(), "the search, every tile off, the pass, every tile off at rig.yml's brightness");
        CollectionAssert.AreEqual(new[] { "search", "search", "search", "search", "search", "search", "search" },
                                  steps.Where(s => s.Row != null).Take(7).Select(s => s.Row.State).ToArray());
        var rows = Pass(steps);
        CollectionAssert.AreEqual(new[] { "off", "lit", "off", "lit", "off", "lit", "off" }, rows.Select(r => r.State).ToArray());
        CollectionAssert.AreEqual(new[] { "", "tile01", "", "tile02", "", "tile03", "" }, rows.Select(r => r.Tile).ToArray());
        Assert.AreEqual(RigBrightness, check.Brightness, "every tile showed at rig.yml's brightness");
        Assert.AreEqual(105, check.Threshold, "halfway between D 10 and the dimmest peak 200");
        foreach (var off in rows.Where(r => r.State == "off"))
        {
            Assert.AreEqual(0, off.PixelsAbove);
            Assert.AreEqual(10, off.MeanLevel, 1e-9);
            Assert.IsTrue(double.IsNaN(off.CentroidX) && off.Left == -1 && off.OverlapPixels == -1 && off.Peak == -1);
            var csv = off.ToCsv().Split(',');
            var header = TileCheck.Header.Split(',').ToList();
            Assert.IsTrue(csv[header.IndexOf("pixelsAbove")] == "0" && csv[header.IndexOf("centroidX")] == "" && csv[header.IndexOf("left")] == "", "no centroid or box with no pixel: " + string.Join(",", csv));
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
            Assert.AreEqual(row.SentHarpTime + 0.02, row.ShownHarpTime, 1e-9, "the first frame after the arena said it showed it");
            Assert.AreEqual(row.ShownHarpTime + 0.02, row.FrameHarpTime, 1e-9, "measured on the SettleFrames-th frame from that one");
            CollectionAssert.AreEqual(new[] { 10, 105, 10, 200 }, new[] { row.Brightness, row.Threshold, row.DarkLevel, row.Peak }, row.Tile);
        }
        Assert.AreEqual(3, check.Measured);
        CollectionAssert.AreEqual(new[] { "zone,tile01", "zone,tile02", "zone,tile03" }, check.Closing.Select(z => z.State + "," + z.Tile).ToArray());
        CollectionAssert.AreEqual(new[] { 16, 16, 16 }, check.Closing.Select(z => z.ZonePixels).ToArray(), "each 4 x 4 tile's hull");
    }

    [DataTestMethod]
    [DataRow(0, 2, false, DisplayName = "shown by the next frame")]
    [DataRow(3, 2, false, DisplayName = "shown 3 frames late, longer than settleFrames")]
    [DataRow(12, 5, false, DisplayName = "shown 12 frames late: a brightness packet, the frame and the show at 150 Hz")]
    [DataRow(3, 2, true, DisplayName = "shown 3 frames late, a late line for the frame before coming first: not this send's")]
    [DataRow(0, 2, true, DisplayName = "shown by the next frame, a late line for the frame before just ahead of it")]
    public void EachStateIsMeasuredSettleFramesAfterTheArenaSaysItShowedItNotAfterTheSend(int lag, int settle, bool stale)
    {
        // PINK-ACUTE, 18 Dec 2026: settleFrames counted from the send measured tile01, the first tile lit after the all-off
        // frame carrying a new brightness, before the arena showed it, so it read dim at every brightness. Only the line
        // naming the send's own frame (the one after the last heard) shows it: a line counted, whatever frame it named,
        // would let a late line for the frame before start the count before this frame was shown.
        var check = new TileCheck(Three, RigBrightness, settle);
        var steps = Run(check, Places, Gains(3, 3, 3), null, lag, stale);
        Assert.IsTrue(check.Done);
        Assert.AreEqual(16, check.Brightness, "every tile dim at 10 (peak 40), every tile seen at 16 (peak 58)");
        var search = steps.Where(s => s.Row != null && s.Row.State == "search" && s.Row.Tile != "").Select(s => s.Row).ToList();
        CollectionAssert.AreEqual(new[] { 40, 58, 58, 58 }, search.Select(r => r.Peak).ToArray(), "tile01 at 10, then each tile at 16");
        var rows = steps.Where(s => s.Row != null && s.Row.State != "zone").Select(s => s.Row).ToList();
        foreach (var row in rows)
        {
            Assert.AreEqual(row.SentHarpTime + (lag + 1) * 0.02, row.ShownHarpTime, 1e-9, row.State + " " + row.Tile);
            Assert.AreEqual(row.SentHarpTime + (lag + settle) * 0.02, row.FrameHarpTime, 1e-9, row.State + " " + row.Tile);
        }
        CollectionAssert.AreEqual(Enumerable.Range(0, rows.Count).Select(i => (First + i) % TileCheck.FrameNumbers).ToArray(), rows.Select(r => r.ShownFrame).ToArray(),
                                  "each row's own frame, one after the other, past 65535 to 0");
        CollectionAssert.AreEqual(new[] { 16, 16, 16 }, Pass(steps).Where(r => r.State == "lit").Select(r => r.PixelsAbove).ToArray());
    }

    [TestMethod]
    public void AStateTheArenaNeverSaysItShowedEndsTheCheckInAnErrorRowWithEveryTileOff()
    {
        // The arena's .Data not given to the check, or its lines lost: no state is measured unconfirmed. A line before the
        // first send (Run's, for frame First - 1) is no state's.
        var check = new TileCheck(Three, RigBrightness, 2) { Arena = "LedArena-Main", ShownSeconds = 1.01 };
        Assert.AreEqual(3, new TileCheck(Three, RigBrightness, 2).ShownSeconds, "longer than the piece's own 2 s wait for each answer");
        var steps = Run(check, Places, Lit, null, -1);
        Assert.IsTrue(check.Done);
        Assert.AreEqual(1 + 50 + 1, steps.Count, "the first frame's send, then 1 s of frames at 50 Hz waiting, then the one after");
        Assert.IsTrue(steps.All(s => s.Row == null), "nothing measured");
        var error = check.Closing.Single();
        Assert.AreEqual("error", error.State);
        Assert.AreEqual("LedArena-Main did not say it showed the frame sent at Harp time 0.000 within 1.01 s: no Bitmask shown line for frame 65530 (the one after frame 65529 the last it said it showed before the send) from its Arduino came on LedArena-Main.Data which each state waits for before its settleFrames are counted (the search at brightness 10 had reached tile 0 of 3) check that the workflow gives CheckTiles LedArena-Main.Data that nothing else sends LedArena-Main.Commands during the check and the arena's USB cable", error.Detail);
        CollectionAssert.AreEqual(new[] { "", "" }, steps.Where(s => s.Light != null).Select(s => s.Light).ToArray(), "every tile off, sent, then every tile off again");
        Assert.AreEqual(RigBrightness, steps.Last().Brightness);
    }

    [DataTestMethod]
    [DataRow(19, 19, 19, 10, 105, 3, DisplayName = "every tile at rig.yml's brightness")]
    [DataRow(3, 3, 3, 16, 34, 4, DisplayName = "every tile dim at 10, each peaking 58 at 16")]
    [DataRow(19, 2, 19, 32, 42, 7, DisplayName = "tile02 dim at 10 and 16, peaking 74 at 32")]
    public void TheSearchRaisesTheBrightnessAtTheFirstDimTileAndTheThresholdIsHalfwayToTheDimmestPeak(int gain1, int gain2, int gain3, int brightness, int threshold, int searchLit)
    {
        // The task's TileMapping: a tile under D + PeakMargin (50) starts the tiles again at the next of 1, 2, 4 ... 255 above
        // rig.yml's; T is halfway between D and the dimmest tile's peak.
        var level = Gains(gain1, gain2, gain3);
        var check = new TileCheck(Three, RigBrightness, 1);
        var steps = Run(check, Places, level, null);
        Assert.AreEqual(brightness, check.Brightness);
        Assert.AreEqual(threshold, check.Threshold);
        Assert.AreEqual(10, check.DarkLevel);
        var search = steps.Where(s => s.Row != null && s.Row.State == "search" && s.Row.Tile != "").Select(s => s.Row).ToList();
        Assert.AreEqual(searchLit, search.Count, "each tile lit in the search, at every brightness tried");
        foreach (var row in search) Assert.AreEqual(level(row.Tile, row.Brightness), row.Peak, row.Tile + " at " + row.Brightness);
        Assert.IsTrue(search.Where(r => r.Peak < 50).All(r => r.Detail.Contains("again at brightness")), "a dim tile says the search goes on");
        var lit = Pass(steps).Where(r => r.State == "lit").ToList();
        CollectionAssert.AreEqual(Three, lit.Select(r => r.Tile).ToArray());
        foreach (var row in lit)
        {
            Assert.AreEqual(16, row.PixelsAbove, row.Tile);
            CollectionAssert.AreEqual(new[] { brightness, threshold, 10, level(row.Tile, brightness) }, new[] { row.Brightness, row.Threshold, row.DarkLevel, row.Peak }, row.Tile);
        }
        var sent = steps.Where(s => s.Light != null).ToList();
        Assert.IsTrue(sent.Where(s => s.Light != "").Skip(searchLit).All(s => s.Brightness == brightness), "the pass lights every tile at the brightness found");
        Assert.AreEqual(RigBrightness, sent[1].Brightness, "the search starts at rig.yml's brightness");
        Assert.AreEqual("", sent.Last().Light);
        Assert.AreEqual(RigBrightness, sent.Last().Brightness, "the last command puts rig.yml's brightness back");
    }

    [DataTestMethod]
    [DataRow(0, 0, 0, "the camera sees no tile even at brightness 255: each tile alone needs a peak grey level of 50 or more (the dark level 10 plus PeakMargin 40) and tile01 (peak 0) tile02 (peak 0) tile03 (peak 0) did not: check the camera's infrared filter and lens cap and exposure and that the LEDs light", DisplayName = "no tile")]
    [DataRow(19, 0, 19, "at brightness 255 the other tiles showed but tile02 (peak 0) peaked under 50 (the dark level 10 plus PeakMargin 40): check those tiles' LEDs and wiring", DisplayName = "tile02")]
    public void TilesStillDimAt255EndTheCheckInAnErrorRowNamingThem(int gain1, int gain2, int gain3, string why)
    {
        // As the task stops its mapping: every brightness to 255 tried, every tile lit at 255, the dim ones named.
        var check = new TileCheck(Three, RigBrightness, 1);
        var steps = Run(check, Places, Gains(gain1, gain2, gain3), null);
        Assert.IsTrue(check.Done);
        Assert.AreEqual(0, Pass(steps).Count, "no tile measured at a threshold");
        var error = check.Closing.Single();
        Assert.AreEqual("error", error.State);
        Assert.AreEqual(why, error.Detail);
        CollectionAssert.AreEqual(new[] { 255, -1, 10 }, new[] { error.Brightness, error.Threshold, error.DarkLevel });
        var at255 = steps.Where(s => s.Row != null && s.Row.Tile != "" && s.Row.Brightness == 255).Select(s => s.Row.Tile).ToArray();
        CollectionAssert.AreEqual(Three, at255, "every tile lit at 255");
        CollectionAssert.AreEqual(new[] { 10, 16, 32, 64, 128, 255 }, steps.Where(s => s.Light != null && s.Light != "").Select(s => s.Brightness).Distinct().ToArray());
        Assert.AreEqual("", steps.Last().Light);
        Assert.AreEqual(RigBrightness, steps.Last().Brightness, "every tile off at rig.yml's brightness");
    }

    [TestMethod]
    public void AFrameTooBrightWithEveryTileOffForAnyTileToShowEndsTheCheckSayingSo()
    {
        var check = new TileCheck(Three, RigBrightness, 1);
        var steps = Run(check, Places, Lit, gray => { for (int i = 0; i < gray.Length; i++) gray[i] = 230; });
        Assert.IsTrue(check.Done);
        Assert.AreEqual(2, steps.Count, "stopped at the first all-off frame");
        StringAssert.StartsWith(check.Closing.Single().Detail, "with every tile off the camera sees a spot of 3 pixels or more up to grey level 230 so no tile can show 40 grey levels above it");
        Assert.AreEqual(RigBrightness, steps.Last().Brightness);
    }

    [DataTestMethod]
    [DataRow(1, 250, 2, 10, 105, DisplayName = "a 2-pixel hot spot, above T on every off frame")]
    [DataRow(2, 200, 0, 16, 228, DisplayName = "a 4-pixel status light, which raises D and so T over it")]
    public void APatchBrightWithEveryTileOffIsLeftOutOfTheNextTileAsTheTaskLeavesItOut(int rows, int level, int offPixels, int brightness, int threshold)
    {
        // A 2-pixel-wide patch at (30, 20) in every frame: a hot spot under MinSpotPixels leaves D at 10 and is counted on
        // the off rows, no lit tile's (the task's TileMapping.Own); a status light of 3 pixels or more raises D to its level,
        // so the tiles need a brighter rung and T is above it.
        Action<byte[]> patch = gray => { for (int y = 20; y < 20 + rows; y++) for (int x = 30; x < 32; x++) gray[y * Width + x] = (byte)level; };
        var check = new TileCheck(new[] { "tile01", "tile02" }, RigBrightness, 1);
        var pass = Pass(Run(check, Places, Lit, patch));
        Assert.AreEqual(brightness, check.Brightness);
        Assert.AreEqual(threshold, check.Threshold);
        CollectionAssert.AreEqual(new[] { offPixels, 16, offPixels, 16, offPixels }, pass.Select(r => r.PixelsAbove).ToArray());
        var lit = pass.First(r => r.Tile == "tile01");
        Assert.AreEqual(3.5, lit.CentroidX, 1e-9);
        var tile = Lit("tile01", brightness);
        Assert.AreEqual(10 + (16 * (tile - 10) + 2 * rows * (level - 10)) / (double)(Width * Height), lit.MeanLevel, 1e-9, "the mean over the whole frame");
        CollectionAssert.AreEqual(new[] { 16, 16 }, check.Closing.Select(z => z.ZonePixels).ToArray());
    }

    [TestMethod]
    public void TheSpotsAreTheTasksRunsOfPixelsAboveALevelAHotPixelNotCounted()
    {
        // coen-arena-localization TileMapper.cs LitSpots: 8-connected runs, under MinSpotPixels not counted.
        const int w = 8, h = 6;
        var gray = new byte[w * h];
        gray[0] = 250;                                                        // a hot pixel
        gray[2 * w + 2] = 90; gray[3 * w + 3] = 120; gray[4 * w + 4] = 100;  // a diagonal spot of 3
        Assert.AreEqual(120, TileCheckSpots.Peak(gray, w, h, 50, 3));
        Assert.AreEqual(0, TileCheckSpots.Peak(gray, w, h, 95, 3), "two pixels above 95 are no spot");
        Assert.AreEqual(250, TileCheckSpots.Peak(gray, w, h, 50, 1));
        Assert.AreEqual(90, TileCheckSpots.DarkLevel(gray, w, h, 3), "the lowest level with no spot of 3 above it");
    }

    [TestMethod]
    public void AZoneIsTheHullOfTheTilesPixelsAndALitPixelStaysItsOwnTiles()
    {
        // As coen-arena-localization's TileMap: tile 1 a 4 x 4 ring, its dark middle in its zone but for the two pixels tile
        // 3 lit there; tile 2 a 3 x 3 square; tile 4 lit nothing.
        const int w = 12, h = 12;
        var labels = new int[w * h];
        for (int y = 1; y <= 4; y++) for (int x = 1; x <= 4; x++) if (x == 1 || x == 4 || y == 1 || y == 4) labels[y * w + x] = 1;
        for (int y = 6; y <= 8; y++) for (int x = 6; x <= 8; x++) labels[y * w + x] = 2;
        labels[2 * w + 2] = labels[3 * w + 3] = 3;
        CollectionAssert.AreEqual(new[] { 14, 9, 2, 0 }, TileCheck.ZoneCounts(labels, w, h, 4), "a tile with no pixel has no zone");
    }

    [TestMethod]
    public void ATileWhereAnotherLitOverlapsIt()
    {
        var places = new Dictionary<string, int[]> { { "tile01", new[] { 2, 2 } }, { "tile02", new[] { 20, 2 } }, { "tile03", new[] { 3, 3 } } };
        var rows = Pass(Run(new TileCheck(Three, RigBrightness, 1), places)).Where(r => r.State == "lit").ToDictionary(r => r.Tile);
        Assert.AreEqual(9, rows["tile03"].OverlapPixels, "the 3 x 3 pixels tile01 had");
        Assert.AreEqual("tile01", rows["tile03"].OverlapTile);
        Assert.AreEqual(0, rows["tile02"].OverlapPixels);
    }

    [TestMethod]
    public void ARowHasTheHeadersColumnsAndAnErrorRowNoCommaOfItsOwn()
    {
        var columns = TileCheck.Header.Split(',').Length;
        var steps = Run(new TileCheck(new[] { "tile01" }, RigBrightness, 1), Places);
        foreach (var row in steps.Where(s => s.Row != null).Select(s => s.Row)) Assert.AreEqual(columns, row.ToCsv().Split(',').Length, row.State);
        var error = TileCheckRow.Error("a, b; c\nd").ToCsv();
        Assert.AreEqual(columns, error.Split(',').Length);
        StringAssert.StartsWith(error, "error,");
        StringAssert.EndsWith(error, ",a b c d");
    }

    [TestMethod]
    public void TheCheckRefusesWhatTheTaskWouldAndAFrameOfAnotherSize()
    {
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01", "tile01" }, RigBrightness, 1));
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new string[0], RigBrightness, 1));
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01" }, 0, 1));
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01" }, 256, 1));
        Assert.ThrowsException<ArgumentException>(() => new TileCheck(new[] { "tile01" }, RigBrightness, 0));
        var check = new TileCheck(new[] { "tile01" }, RigBrightness, 1);
        check.Step(Image(null, RigBrightness, Places, Lit), Width, Height, Width, 0, 0);
        Assert.ThrowsException<InvalidOperationException>(() => check.Step(new byte[20 * 10], 20, 10, 20, 0.02, 1));
    }

    static LedArena Arena(string camera)
    {
        return new LedArena
        {
            PortName = "COM11", LedCount = 48, Camera = camera, Brightness = RigBrightness,
            TileMapping = new ArenaTileMapping { Threshold = 128, SettleFrames = 2 },
            Tiles = new Dictionary<string, LedTile>
            {
                { "tile01", new LedTile { FirstLed = 0, LedCount = 16 } },
                { "tile02", new LedTile { FirstLed = 16, LedCount = 16 } },
                { "tile03", new LedTile { FirstLed = 32, LedCount = 16 } },
            },
        };
    }

    static IplImage Frame(string shown, int brightness, Func<string, int, int> level)
    {
        var image = new IplImage(new Size(Width, Height), IplDepth.U8, 1);
        var gray = Image(shown, brightness, Places, level);
        for (int y = 0; y < Height; y++) Marshal.Copy(gray, y * Width, image.ImageData + y * image.WidthStep, Width);
        return image;
    }

    // The part as the workflow runs it: the arena's frames for its Commands, the tile its first LED names shown at the
    // brightness in force (a frame's own, 0 keeping it) from the camera frame on which its Arduino's Bitmask shown, frame N
    // line on LedArena-Main.Data says so, lag frames after the one it was sent on (never when confirm is false), N going on
    // from frame 7, shown before the check; a new brightness's answer, Brightness B, a frame before it, as the piece passes
    // both on; with stale, a late repeat of the line for the frame before on the frame after each send; every row in the
    // check's LedArena-Main.csv, then every tile off and the end.
    static string[] RunPart(string camera, Func<string, int, int> level, out List<LedFrame> sent, out bool completed, int lag, bool confirm, bool stale = false)
    {
        var folder = Path.Combine(Path.GetTempPath(), "TileCheckTests", Guid.NewGuid().ToString("N")) + Path.DirectorySeparatorChar;
        Directory.CreateDirectory(folder);
        var arena = Arena(camera);
        var frames = new Subject<Tuple<IplImage, double, long>>();
        var lines = new Subject<string>();
        string shown = null, held = null;
        int brightness = RigBrightness, heldBrightness = RigBrightness;
        long showAt = -1, staleAt = -1, number = 7, at = 0;
        var commands = new List<LedFrame>();
        var done = false;
        var check = new CheckStarted { Id = "20261216-120000", Folder = folder, Devices = new[] { "LedArena-Main" }, Kinds = new[] { "ledArena" } };
        using (new CheckTiles().Process(frames, Observable.Return(new NamedDevice<LedArena>("LedArena-Main", arena)), Observable.Return(check), lines)
            .Subscribe(f =>
            {
                commands.Add(f);
                held = f.On.Count == 0 ? "" : arena.Tiles.First(t => f.On[t.Value.FirstLed]).Key;
                if (f.Brightness != 0) heldBrightness = f.Brightness;
                showAt = confirm ? at + 1 + lag : -1;
                staleAt = stale ? at + 1 : -1;
            }, () => done = true))
        {
            lines.OnNext("ARDUINO :: MSG - Bitmask shown, frame " + number);  // a frame shown before the check: no state's
            for (at = 0; !done && at < 5000; at++)
            {
                if (at == staleAt) lines.OnNext("ARDUINO :: MSG - Bitmask shown, frame " + number);
                if (at == showAt - 1 && heldBrightness != brightness) lines.OnNext("ARDUINO :: MSG - Brightness " + heldBrightness);
                if (at == showAt)
                {
                    shown = held;
                    brightness = heldBrightness;
                    lines.OnNext("ARDUINO :: MSG - Bitmask shown, frame " + ++number);
                }
                frames.OnNext(Tuple.Create(Frame(shown, brightness, level), at * 0.02, at));
            }
        }
        sent = commands;
        completed = done;
        var written = File.ReadAllLines(CheckTiles.FilePath(check, "LedArena-Main"));
        Directory.Delete(folder, true);
        return written;
    }

    static string Column(string line, string name)
    {
        return line.Split(',')[Array.IndexOf(TileCheck.Header.Split(','), name)];
    }

    [DataTestMethod]
    [DataRow(false, DisplayName = "each frame's line once")]
    [DataRow(true, DisplayName = "a late line for the frame before after each send: not the send's")]
    public void ThePartSearchesLightsEachTileWritesItsRowsAndEndsWithEveryTileOffAtRigYmlsBrightness(bool stale)
    {
        // Every tile dim at rig.yml's 10 (peak 40), so the search goes on to 16 (peak 58): T 34.
        List<LedFrame> sent;
        bool completed;
        var lines = RunPart("Camera-Overhead", Gains(3, 3, 3), out sent, out completed, 3, true, stale);
        Assert.IsTrue(completed);
        Assert.AreEqual(TileCheck.Header, lines[0]);
        var states = lines.Skip(1).Select(l => l.Split(',')[0]).ToArray();
        CollectionAssert.AreEqual(Enumerable.Repeat("search", 9).Concat(new[] { "off", "lit", "off", "lit", "off", "lit", "off", "zone", "zone", "zone" }).ToArray(), states);
        var pass = lines.Skip(1).Where(l => l.StartsWith("lit,")).ToList();
        CollectionAssert.AreEqual(new[] { "16", "16", "16" }, pass.Select(l => Column(l, "pixelsAbove")).ToArray());
        CollectionAssert.AreEqual(new[] { "16,34,10,58" }, pass.Select(l => string.Join(",", new[] { "brightness", "threshold", "darkLevel", "peak" }.Select(c => Column(l, c)))).Distinct().ToArray());
        CollectionAssert.AreEqual(new[] { "16", "16", "16" }, lines.Where(l => l.StartsWith("zone,")).Select(l => Column(l, "zonePixels")).ToArray(), "each tile's zone pixels");
        foreach (var line in lines.Skip(1).Where(l => !l.StartsWith("zone,")))
        {
            var sentAt = double.Parse(Column(line, "sentHarpTime"), System.Globalization.CultureInfo.InvariantCulture);
            Assert.AreEqual(sentAt + 4 * 0.02, double.Parse(Column(line, "shownHarpTime"), System.Globalization.CultureInfo.InvariantCulture), 1e-6, "shown 3 frames late: " + line);
            Assert.AreEqual(sentAt + 5 * 0.02, double.Parse(Column(line, "frameHarpTime"), System.Globalization.CultureInfo.InvariantCulture), 1e-6, "the 2nd frame from it: " + line);
        }
        var measured = lines.Skip(1).Where(l => !l.StartsWith("zone,")).ToList();
        CollectionAssert.AreEqual(Enumerable.Range(8, measured.Count).Select(n => n.ToString()).ToArray(), measured.Select(l => Column(l, "shownFrame")).ToArray(),
                                  "each row's own frame, on from frame 7 before the check");
        Assert.IsTrue(lines.Where(l => l.StartsWith("zone,")).All(l => Column(l, "shownFrame") == ""), "a zone row's is empty");
        Assert.AreEqual("40", Column(lines[2], "peak"), "tile01 at rig.yml's brightness");
        Assert.AreEqual("10", Column(lines[2], "brightness"));
        Assert.AreEqual(1 + 1 + 1 + 2 * 3 + 1 + 2 * 3 + 1, sent.Count, "every tile off, tile01 at 10, every tile off at 16, the search at 16, every tile off, the pass, every tile off at 10");
        Assert.IsTrue(sent[1].On.Take(16).All(on => on) && !sent[1].On.Skip(16).Any(on => on), "tile01 alone");
        Assert.IsTrue(sent[1].Red == 255 && sent[1].Green == 255 && sent[1].Blue == 255, "white");
        CollectionAssert.AreEqual(new byte[] { 10, 10, 16 }, sent.Take(3).Select(f => f.Brightness).ToArray(), "the next rung's brightness sent with every tile off before it");
        Assert.AreEqual(0, sent.Last().On.Count, "every tile off at the end");
        Assert.AreEqual(RigBrightness, (int)sent.Last().Brightness, "at rig.yml's brightness");
    }

    [TestMethod]
    public void ThePartEndsInAnErrorRowNamingTheTilesTheCameraNeverSaw()
    {
        List<LedFrame> sent;
        bool completed;
        var lines = RunPart("Camera-Overhead", Gains(19, 0, 0), out sent, out completed, 0, true);
        Assert.IsTrue(completed);
        Assert.IsTrue(lines.Skip(1).Take(lines.Length - 2).All(l => l.StartsWith("search,")), "the search's rows, then the error");
        StringAssert.StartsWith(lines.Last(), "error,");
        StringAssert.Contains(Column(lines.Last(), "detail"), "tile02 (peak 0) tile03 (peak 0) peaked under 50");
        Assert.AreEqual("255", Column(lines.Last(), "brightness"));
        Assert.AreEqual("10", Column(lines.Last(), "darkLevel"));
        Assert.AreEqual(0, sent.Last().On.Count);
        Assert.AreEqual(RigBrightness, (int)sent.Last().Brightness);
    }

    [TestMethod]
    public void ThePartWhoseArenaNeverSaysItShowedAFrameEndsInAnErrorRowWithEveryTileOff()
    {
        List<LedFrame> sent;
        bool completed;
        var lines = RunPart("Camera-Overhead", Lit, out sent, out completed, 0, false);
        Assert.IsTrue(completed);
        Assert.AreEqual(2, lines.Length, "the header and the error: nothing measured unconfirmed");
        StringAssert.StartsWith(lines[1], "error,");
        StringAssert.Contains(Column(lines[1], "detail"), "LedArena-Main did not say it showed the frame sent at Harp time 0.000 within 3 s");
        Assert.AreEqual(2, sent.Count, "every tile off, then every tile off again at the end");
        Assert.IsTrue(sent.All(f => f.On.Count == 0));
        Assert.AreEqual(RigBrightness, (int)sent.Last().Brightness);
    }

    [TestMethod]
    public void AnArenaWatchedByAnotherCameraIsAnErrorRowAndLightsNothing()
    {
        List<LedFrame> sent;
        bool completed;
        var lines = RunPart("Camera-Face", Lit, out sent, out completed, 0, true);
        Assert.IsTrue(completed);
        Assert.AreEqual(2, lines.Length);
        StringAssert.StartsWith(lines[1], "error,");
        StringAssert.Contains(lines[1], "LedArena-Main's camera is Camera-Face in rig.yml and the preflight measures Camera-Overhead's frames");
        Assert.AreEqual(0, sent.Count);
    }
}
