using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reactive.Linq;
using System.Reactive.Subjects;
using Bonsai.Harp;
using CoenRigs.Control;
using CoenRigs.Devices;
using Harp.Behavior;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OpenCV.Net;

// The MaskingLight command (Preflight.cs MaskingLightWrites): the ZapitTrigger line's writes, as register:value.
[TestClass]
public class MaskingLightWritesTests
{
    const string Low = "35:8192";
    const string Width = "59:60000";
    const string High = "34:8192";

    static string[] Run(DigitalOutputs line, Action<Subject<string>, Subject<CheckStarted>> send, double stopAfter = -1)
    {
        var stops = new Subject<ControlEvent>();
        var commands = new Subject<string>();
        var checks = new Subject<CheckStarted>();
        var writes = new List<string>();
        var completed = false;
        using (new MaskingLightWrites().Process(commands, Observable.Return(line), checks, stops)
            .Subscribe(m => writes.Add(m.Address + ":" + m.GetPayloadUInt16()), () => completed = true))
        {
            send(commands, checks);
            if (stopAfter >= 0)
            {
                System.Threading.Thread.Sleep(TimeSpan.FromSeconds(stopAfter));
                stops.OnNext(new ControlEvent { Kind = ControlEventKind.Stopping });
                commands.OnNext("on"); // after the stop: never lit again
                System.Threading.Thread.Sleep(TimeSpan.FromSeconds(2 * MaskingLightFlashes.HalfSeconds));
            }
            commands.OnCompleted();
        }
        Assert.IsFalse(completed, "the board's Commands would end with it");
        return writes.ToArray();
    }

    [TestMethod]
    public void OnRaisesTheLineForAMinuteTheBoardTimes()
    {
        CollectionAssert.AreEqual(new[] { Low, Width, High }, Run(DigitalOutputs.DO3, (c, k) => c.OnNext("on")));
    }

    [TestMethod]
    public void OffLowersTheLine()
    {
        CollectionAssert.AreEqual(new[] { Low, Width, High, Low }, Run(DigitalOutputs.DO3, (c, k) => { c.OnNext("on"); c.OnNext(" off "); }));
    }

    [TestMethod]
    public void TheStopPutsALitLightOutAndARigWithoutTheLineWritesNothing()
    {
        CollectionAssert.AreEqual(new[] { Low, Width, High, Low }, Run(DigitalOutputs.DO3, (c, k) => c.OnNext("on"), 0));
        Assert.AreEqual(0, Run(DigitalOutputs.None, (c, k) => { }, 0).Length);
    }

    [TestMethod]
    public void TheStopEndsACheckSFlashes()
    {
        var writes = Run(DigitalOutputs.DO3, (c, k) => k.OnNext(new CheckStarted { Devices = new[] { "Camera-Zapit" } }),
            MaskingLightFlashes.DelaySeconds + 1.5 * MaskingLightFlashes.HalfSeconds);
        CollectionAssert.AreEqual(new[] { "59:1200", Low, High, Low }, writes);
    }

    [TestMethod]
    public void ACheckPutsALitLightOutOnce()
    {
        CollectionAssert.AreEqual(new[] { Low, Width, High, Low },
            Run(DigitalOutputs.DO3, (c, k) => { k.OnNext(null); c.OnNext("on"); k.OnNext(null); k.OnNext(null); }));
    }

    [TestMethod]
    public void ACheckOfTheZapitCameraFlashesTheLightAndLeavesItOff()
    {
        var wait = TimeSpan.FromSeconds(MaskingLightFlashes.DelaySeconds + MaskingLightFlashes.HalfCount * MaskingLightFlashes.HalfSeconds + 0.5);
        var writes = Run(DigitalOutputs.DO3, (c, k) =>
        {
            k.OnNext(new CheckStarted { Devices = new[] { "Camera-Zapit", "Projector" } });
            System.Threading.Thread.Sleep(wait);
        });
        CollectionAssert.AreEqual(new[] { "59:1200", Low }.Concat(Enumerable.Repeat(new[] { High, Low }, 5).SelectMany(p => p)).ToArray(), writes);
    }

    [TestMethod]
    public void TheFramesOfTheFlashesAreWrittenByHalfAndNoneWhereNoneAreFlashed()
    {
        var file = Path.Combine(Path.GetTempPath(), "MaskingLight-" + Guid.NewGuid().ToString("N") + ".csv");
        var check = Observable.Return(new CheckStarted { Devices = new[] { "Camera-Zapit" } });
        var frame = new IplImage(new Size(8, 8), IplDepth.U8, 1);
        frame.Set(Scalar.All(7));
        var frames = Observable.Interval(TimeSpan.FromMilliseconds(50)).Select(_ => frame);
        var writer = new WriteMaskingLight { FileName = file };
        foreach (var none in new[] { writer.Process(check, frames, Observable.Return(DigitalOutputs.None)),
                                     writer.Process(Observable.Return(new CheckStarted { Devices = new[] { "Camera-Face" } }), frames, Observable.Return(DigitalOutputs.DO3)) })
            Assert.AreEqual(0, none.ToList().Timeout(TimeSpan.FromSeconds(2)).Wait().Count);
        Assert.IsFalse(File.Exists(file));
        writer.Process(check, frames, Observable.Return(DigitalOutputs.DO3)).Timeout(TimeSpan.FromSeconds(20)).Wait();
        var rows = File.ReadAllLines(file);
        File.Delete(file);
        Assert.AreEqual("seconds,half,on,mean", rows[0]);
        var cells = rows.Skip(1).Select(r => r.Split(',')).ToArray();
        CollectionAssert.AreEqual(Enumerable.Range(0, 11).Select(n => n + ":" + n % 2).ToArray(), cells.Select(c => c[1] + ":" + c[2]).Distinct().ToArray());
        Assert.IsTrue(cells.All(c => c[3] == "7.0000"));
    }

    [TestMethod]
    public void OtherTextAndARigWithNoZapitTriggerWriteNothing()
    {
        Assert.AreEqual(0, Run(DigitalOutputs.DO3, (c, k) => { c.OnNext("On"); c.OnNext(""); c.OnNext(null); }).Length);
        Assert.AreEqual(0, Run(DigitalOutputs.None, (c, k) => { c.OnNext("on"); c.OnNext("off"); k.OnNext(null); }).Length);
    }
}
