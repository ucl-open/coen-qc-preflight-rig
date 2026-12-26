"""coen-qc-preflight-rig plan <rig.yml> | judge <rig.yml> <check folder> <out.json> --rig NAME [--commit SHA]
[--only A,B --previous <last.json>] | licks <experiment folder> <out.json>."""

import argparse
import json
import sys
from pathlib import Path

import yaml

from coen_qc_preflight_rig import judge, lick_crosstalk, plan, plots, reduced, rig

REPO = Path(__file__).resolve().parents[2]
THRESHOLDS = REPO / "config" / "thresholds.yml"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="coen-qc-preflight-rig")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("plan", help="list the devices a rig.yml's check covers")
    sp.add_argument("rig_yml", type=Path)
    sj = sub.add_parser("judge", help="judge one check's folder and write the pass record")
    sj.add_argument("rig_yml", type=Path)
    sj.add_argument("check", type=Path, help="the check's folder: raw.csv and the parts' files")
    sj.add_argument("out", type=Path)
    sj.add_argument("--rig", required=True)
    sj.add_argument("--commit", default=None,
                    help="the check's version; by default the last commit that changed src or config, as app-rig-control reads it")
    sj.add_argument("--thresholds", type=Path, default=THRESHOLDS)
    sj.add_argument("--only", default=None, help="a retest: the devices judged, by rig.yml name separated by commas")
    sj.add_argument("--previous", type=Path, default=None, help="a retest: the record whose entries it replaces")
    sl = sub.add_parser("licks", help="judge a run's lick files for crosstalk between the spouts")
    sl.add_argument("experiment", type=Path, help="the run's experiment folder: its LicketySplit-* folders")
    sl.add_argument("out", type=Path)
    sl.add_argument("--thresholds", type=Path, default=THRESHOLDS)
    a = p.parse_args(argv)
    if a.cmd == "judge" and (a.only is None) != (a.previous is None):
        p.error("--only and --previous go together")
    if a.cmd == "licks" and not a.experiment.is_dir():
        p.error(f"no experiment folder {a.experiment}")  # exit 2, never 3, a rig with one detector
    if a.cmd == "plan":
        for d in plan.plan(rig.load(a.rig_yml)):
            print(d.name)
        return 0
    if a.cmd == "licks":
        return licks(a.experiment, a.out, a.thresholds)
    commit = a.commit if a.commit is not None else judge.check_commit(REPO)
    only = [n.strip() for n in a.only.split(",") if n.strip()] if a.only is not None else None
    if not judge.raw_path(a.check).is_file():
        print(f"no {judge.RAW} in {a.check}: the check did not finish", file=sys.stderr)
        return 3
    try:
        if only is not None and not only:
            raise judge.FullCheckNeeded("--only names no device")
        record = judge.judge(a.rig_yml, a.check, a.thresholds, a.rig, commit, only)
        if only is not None:
            judge.retest(a.previous, record)  # refused before any plot is written
        try:  # the check's own files: a disk that refuses them never costs the verdict, which last.json carries
            plots.draw(record, a.rig_yml, a.check, a.thresholds)
            judge.write(record, judge.record_path(a.check))  # this check's own verdict, before a retest merges it
            mics = [d.name for d in plan.plan(rig.load(a.rig_yml)) if d.kind == "microphone"]
            reduced.write_all(a.check, judge.speaker_path(a.check), {m: judge.burst_path(a.check, m) for m in mics})
        except OSError as error:
            print(f"the check's plots, record.json or reduced recordings were not all written: {error}", file=sys.stderr)
        if only is not None:
            record = judge.retest(a.previous, record)
    except judge.FullCheckNeeded as error:
        print(f"a full Preflight Check is needed: {error}", file=sys.stderr)
        return 2
    judge.write(record, a.out)
    print(json.dumps(record, indent=2))
    return 0 if record["passed"] else 1


# The licks command's exit codes, none of them 1 (an unhandled exception) or 2 (argparse's usage error).
LICKS_CLEAN, LICKS_TOO_FEW, LICKS_UNREADABLE, LICKS_BRIDGE = 0, 3, 4, 5


def licks(experiment: Path, out: Path, thresholds: Path) -> int:
    """The run's lick crosstalk record (lick_crosstalk.record) at `out`: exit 0 clean; 5 a bridge found (a pair failed
    by count, share or ties); 4 not judged, a pair `unreadable` and none a bridge; 3 fewer than two detectors' lick
    files in the folder (nothing written). main refuses a missing folder first, as a usage error (2)."""
    limits = (yaml.safe_load(Path(thresholds).read_text(encoding="utf-8")) or {})["lickCrosstalk"]
    detectors = lick_crosstalk.experiment_detectors(experiment)
    if len(detectors) < 2:
        print(f"{experiment} has lick files from {len(detectors)} LicketySplit, two needed", file=sys.stderr)
        return LICKS_TOO_FEW
    record = lick_crosstalk.record(experiment, detectors, limits)
    judge.write(record, out)
    print(json.dumps(record, indent=2))
    rules = {p["rule"] for p in record["pairs"]} - {None}
    return LICKS_BRIDGE if rules - {"unreadable"} else LICKS_UNREADABLE if rules else LICKS_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
