using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reactive.Linq;
using System.Reactive.Subjects;
using Bonsai.Harp;
using Microsoft.VisualStudio.TestTools.UnitTesting;

// The water bridge check's recording (Preflight.cs WriteLickTouches): each lick detector's LickState events (register 32)
// until each has MinTouches contacts or for MaxSeconds, written whole at the end as the check's LickTouches.csv, the file
// the judge reads (coen_qc_preflight_rig.spout_touch), and each one's contacts so far as they come.
[TestClass]
public class WriteLickTouchesTests
{
    const string Rows = "device,harpTime,value\n";

    class Result
    {
        public string Text;
        public string[] Counts;
        public double Seconds;
    }

    static Result Run(double maxSeconds, Action<Subject<HarpMessage>, Subject<HarpMessage>> send)
    {
        var file = Path.Combine(Path.GetTempPath(), "LickTouches-" + Guid.NewGuid().ToString("N") + ".csv");
        var left = new Subject<HarpMessage>();
        var right = new Subject<HarpMessage>();
        var writer = new WriteLickTouches { FileName = file, MaxSeconds = maxSeconds };
        var clock = Stopwatch.StartNew();
        var result = writer.Process(left, right).ToList().Timeout(TimeSpan.FromSeconds(10)).Replay();
        result.Connect();
        send(left, right);
        var counts = result.Wait().ToArray();
        var seconds = clock.Elapsed.TotalSeconds;
        var text = File.ReadAllText(file);
        File.Delete(file);
        return new Result { Text = text, Counts = counts, Seconds = seconds };
    }

    static void Touch(Subject<HarpMessage> spout, double at)
    {
        spout.OnNext(HarpMessage.FromByte(32, at, MessageType.Event, 1));
        spout.OnNext(HarpMessage.FromByte(32, at + 0.1, MessageType.Event, 0));
    }

    [TestMethod]
    public void EachDetectorsLickStateEventsAreItsRowsOnTheBoardsClock()
    {
        var got = Run(0.3, (left, right) =>
        {
            left.OnNext(HarpMessage.FromByte(32, 100.5, MessageType.Event, 1));
            right.OnNext(HarpMessage.FromByte(32, 100.500032, MessageType.Event, 1));
            left.OnNext(HarpMessage.FromByte(32, 100.6, MessageType.Event, 0));
            left.OnNext(HarpMessage.FromByte(8, 101, MessageType.Event, 0));  // a heartbeat: not a touch
            right.OnNext(HarpMessage.FromByte(32, 100.7, MessageType.Read, 1));  // a register read: not an event
            right.OnNext(HarpMessage.FromByte(32, MessageType.Event, 1));  // no board time: not judged, never a fault
            right.OnNext(HarpMessage.FromByte(32, 100.8, MessageType.Event, 0));
        });
        Assert.AreEqual(Rows + "LicketySplit-Left,100.500000,1\nLicketySplit-Right,100.500032,1\n" +
                        "LicketySplit-Left,100.600000,0\nLicketySplit-Right,100.800000,0\n", got.Text);
    }

    [TestMethod]
    public void TheWaitEndsOnceEachSpoutHasItsTouchesAndSaysThemAsTheyCome()
    {
        var got = Run(8, (left, right) =>
        {
            for (var i = 0; i < 6; i++) Touch(left, 10 + i);  // a sixth is written, and counted no further
            for (var i = 0; i < 5; i++) Touch(right, 20 + i);
        });
        Assert.IsTrue(got.Seconds < 4, "it ended " + got.Seconds + " s in, not at MaxSeconds");
        CollectionAssert.AreEqual(new[] { "0/5,0/5", "1/5,0/5", "2/5,0/5", "3/5,0/5", "4/5,0/5", "5/5,0/5", "5/5,1/5", "5/5,2/5", "5/5,3/5", "5/5,4/5", "5/5,5/5" },
            got.Counts.Select(c => c.Replace("LicketySplit-Left ", "").Replace("LicketySplit-Right ", "")).ToArray());
        Assert.AreEqual("LicketySplit-Left 0/5,LicketySplit-Right 0/5", got.Counts[0], "the metric app-rig-control reads");
        Assert.AreEqual(22, got.Text.Split('\n').Count(r => r.StartsWith("LicketySplit-")));
    }

    [TestMethod]
    public void OneSpoutTouchedIsNotEnough()
    {
        var got = Run(1.2, (left, right) => { for (var i = 0; i < 8; i++) Touch(left, 10 + i); });
        Assert.IsTrue(got.Seconds >= 1.1, "it waited to MaxSeconds for the other spout, not " + got.Seconds + " s");
        Assert.AreEqual("LicketySplit-Left 5/5,LicketySplit-Right 0/5", got.Counts.Last());
    }

    [TestMethod]
    public void AContactIsTheBitsFromAllClearToAnySetHoweverManyEventsItHolds()
    {
        var got = Run(0.3, (left, right) =>
        {
            left.OnNext(HarpMessage.FromByte(32, 1.0, MessageType.Event, 0));  // already low: no contact
            left.OnNext(HarpMessage.FromByte(32, 1.1, MessageType.Event, 1));
            left.OnNext(HarpMessage.FromByte(32, 1.2, MessageType.Event, 3));
            left.OnNext(HarpMessage.FromByte(32, 1.3, MessageType.Event, 2));
            left.OnNext(HarpMessage.FromByte(32, 1.4, MessageType.Event, 0));
        });
        Assert.AreEqual("LicketySplit-Left 1/5,LicketySplit-Right 0/5", got.Counts.Last());
    }

    [TestMethod]
    public void OneContactBouncingIsOneTouchAndDoesNotEndTheWait()
    {
        var got = Run(1.2, (left, right) =>
        {
            for (var i = 0; i < 5; i++) Touch(right, 10 + i);
            for (var i = 0; i < 5; i++)  // 4 ms apart
            {
                left.OnNext(HarpMessage.FromByte(32, 20 + 0.004 * i, MessageType.Event, 1));
                left.OnNext(HarpMessage.FromByte(32, 20.002 + 0.004 * i, MessageType.Event, 0));
            }
        });
        Assert.IsTrue(got.Seconds >= 1.1, "it waited to MaxSeconds for the left's other touches, not " + got.Seconds + " s");
        Assert.AreEqual("LicketySplit-Left 1/5,LicketySplit-Right 5/5", got.Counts.Last());
        Assert.AreEqual(20, got.Text.Split('\n').Count(r => r.StartsWith("LicketySplit-")), "every bounce is still written");
    }

    [TestMethod]
    public void TheGapIsFromTheLastCountedContactAndOneToTheTickCounts()
    {
        var got = Run(0.3, (left, right) =>
        {
            foreach (var at in new[] { 1000.0, 1000.06, 1000.1, 1000.16, 1000.2 })  // 100 ms: 3125 ticks
            {
                left.OnNext(HarpMessage.FromByte(32, at, MessageType.Event, 1));
                left.OnNext(HarpMessage.FromByte(32, at + 0.01, MessageType.Event, 0));
            }
        });
        Assert.AreEqual("LicketySplit-Left 3/5,LicketySplit-Right 0/5", got.Counts.Last());
    }

    [TestMethod]
    public void TheLastTouchsEchoThroughABridgeIsStillWritten()
    {
        // The right touched first, so the last contact needed is a left one: its echo on the right comes after it
        var got = Run(8, (left, right) =>
        {
            for (var i = 0; i < 5; i++) Touch(right, 10 + i);
            for (var i = 0; i < 5; i++) Touch(left, 20 + i);
            System.Threading.Thread.Sleep(50);
            right.OnNext(HarpMessage.FromByte(32, 24.5, MessageType.Event, 1));
        });
        StringAssert.Contains(got.Text, "LicketySplit-Right,24.500000,1\n");
    }

    [TestMethod]
    public void NoTouchStillWritesTheHeader()
    {
        // The file is the part's report: with nothing touched the judge says the spout was not touched, never "not recorded".
        Assert.AreEqual(Rows, Run(0.3, (left, right) => { }).Text);
    }

    [TestMethod]
    public void EventsAfterTheWaitAreLeftOut()
    {
        var got = Run(0.3, (left, right) =>
        {
            left.OnNext(HarpMessage.FromByte(32, 1.0, MessageType.Event, 1));
            System.Threading.Thread.Sleep(600);
            left.OnNext(HarpMessage.FromByte(32, 2.0, MessageType.Event, 0));
        });
        Assert.AreEqual(Rows + "LicketySplit-Left,1.000000,1\n", got.Text);
    }
}
