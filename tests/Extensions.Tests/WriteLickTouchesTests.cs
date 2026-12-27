using System;
using System.IO;
using System.Linq;
using System.Reactive.Linq;
using System.Reactive.Subjects;
using Bonsai.Harp;
using Microsoft.VisualStudio.TestTools.UnitTesting;

// The water bridge check's recording (Preflight.cs WriteLickTouches): each lick detector's LickState events (register 32)
// for RecordSeconds, written whole at the end as the check's LickTouches.csv, the file the judge reads
// (coen_qc_preflight_rig.spout_touch).
[TestClass]
public class WriteLickTouchesTests
{
    static string Run(Action<Subject<HarpMessage>, Subject<HarpMessage>> send)
    {
        var file = Path.Combine(Path.GetTempPath(), "LickTouches-" + Guid.NewGuid().ToString("N") + ".csv");
        var left = new Subject<HarpMessage>();
        var right = new Subject<HarpMessage>();
        var writer = new WriteLickTouches { FileName = file, RecordSeconds = 0.3 };
        var done = writer.Process(left, right).ToList().Timeout(TimeSpan.FromSeconds(5));
        var result = done.Replay();
        result.Connect();
        send(left, right);
        CollectionAssert.AreEqual(new[] { file }, result.Wait().ToArray(), "the file name, then completed");
        var text = File.ReadAllText(file);
        File.Delete(file);
        return text;
    }

    [TestMethod]
    public void EachDetectorsLickStateEventsAreItsRowsOnTheBoardsClock()
    {
        var text = Run((left, right) =>
        {
            left.OnNext(HarpMessage.FromByte(32, 100.5, MessageType.Event, 1));
            right.OnNext(HarpMessage.FromByte(32, 100.500032, MessageType.Event, 1));
            left.OnNext(HarpMessage.FromByte(32, 100.6, MessageType.Event, 0));
            left.OnNext(HarpMessage.FromByte(8, 101, MessageType.Event, 0));  // a heartbeat: not a touch
            right.OnNext(HarpMessage.FromByte(32, 100.7, MessageType.Read, 1));  // a register read: not an event
            right.OnNext(HarpMessage.FromByte(32, MessageType.Event, 1));  // no board time: not judged, never a fault
            right.OnNext(HarpMessage.FromByte(32, 100.8, MessageType.Event, 0));
        });
        Assert.AreEqual("device,harpTime,value\nLicketySplit-Left,100.500000,1\nLicketySplit-Right,100.500032,1\n" +
                        "LicketySplit-Left,100.600000,0\nLicketySplit-Right,100.800000,0\n", text);
    }

    [TestMethod]
    public void NoTouchStillWritesTheHeader()
    {
        // The file is the part's report: with nothing touched the judge says the spout was not touched, never "not recorded".
        Assert.AreEqual("device,harpTime,value\n", Run((left, right) => { }));
    }

    [TestMethod]
    public void EventsAfterTheWindowAreLeftOut()
    {
        var text = Run((left, right) =>
        {
            left.OnNext(HarpMessage.FromByte(32, 1.0, MessageType.Event, 1));
            System.Threading.Thread.Sleep(600);
            left.OnNext(HarpMessage.FromByte(32, 2.0, MessageType.Event, 0));
        });
        Assert.AreEqual("device,harpTime,value\nLicketySplit-Left,1.000000,1\n", text);
    }
}
