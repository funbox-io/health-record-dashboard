#!/usr/bin/env python3
"""Apple 건강 내보내기(export.xml 또는 내보내기.zip)를 하루 단위 요약 CSV로 줄여요.

사용법 (파이썬 3.8+, 추가 설치 없음):
    python apple_health_daily.py 내보내기.zip
    python apple_health_daily.py export.xml
결과: 같은 폴더에 apple_health_daily.csv (하루 한 줄, 보통 수백 KB)

- 날짜는 기록에 적힌 현지 시각 기준이에요.
- 수면은 깬 날(끝난 시각의 날짜)에 붙이고, 여러 기기가 겹친 구간은 한 번만 세요.
- 걸음 수처럼 iPhone·Watch가 같이 재는 값은 기기별 합계 중 큰 쪽을 써서 두 번 세지 않아요.
- 원본의 기기 이름·위치·메모 같은 정보는 넣지 않아요. 숫자 요약만 남아요.
"""
import csv, os, sys, zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta

SUM = {  # 하루 합계
    "HKQuantityTypeIdentifierStepCount": "걸음 수",
    "HKQuantityTypeIdentifierDistanceWalkingRunning": "걷기·달리기 거리(km)",
    "HKQuantityTypeIdentifierActiveEnergyBurned": "활동 에너지(kcal)",
    "HKQuantityTypeIdentifierAppleExerciseTime": "운동 시간(분)",
    "HKQuantityTypeIdentifierFlightsClimbed": "오른 층수",
    "HKQuantityTypeIdentifierAppleStandTime": "서 있던 시간(분)",
}
MEAN = {  # 하루 평균
    "HKQuantityTypeIdentifierHeartRate": "심박 평균",
    "HKQuantityTypeIdentifierRestingHeartRate": "안정 심박",
    "HKQuantityTypeIdentifierWalkingHeartRateAverage": "걷기 심박",
    "HKQuantityTypeIdentifierHeartRateVariabilitySDNN": "심박 변이 HRV(ms)",
    "HKQuantityTypeIdentifierRespiratoryRate": "호흡수",
    "HKQuantityTypeIdentifierOxygenSaturation": "산소 포화도(%)",
    "HKQuantityTypeIdentifierHeadphoneAudioExposure": "이어폰 소리(dB)",
    "HKQuantityTypeIdentifierEnvironmentalAudioExposure": "주변 소리(dB)",
    "HKQuantityTypeIdentifierAppleSleepingWristTemperature": "수면 중 손목 온도",
    "HKQuantityTypeIdentifierWalkingSteadiness": "걷기 안정성(%)",
}
MAXMIN = {"HKQuantityTypeIdentifierHeartRate": ("심박 최고", "심박 최저")}
ASLEEP = {"HKCategoryValueSleepAnalysisAsleep", "HKCategoryValueSleepAnalysisAsleepUnspecified",
          "HKCategoryValueSleepAnalysisAsleepCore", "HKCategoryValueSleepAnalysisAsleepDeep",
          "HKCategoryValueSleepAnalysisAsleepREM"}
DEEP, REM = "HKCategoryValueSleepAnalysisAsleepDeep", "HKCategoryValueSleepAnalysisAsleepREM"
AWAKE = "HKCategoryValueSleepAnalysisAwake"


def ptime(s):  # "2023-07-11 00:12:00 +0900" -> 현지 시각(naive)
    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def scale(t, unit, v):
    if t == "HKQuantityTypeIdentifierDistanceWalkingRunning" and unit == "m": return v / 1000
    if t == "HKQuantityTypeIdentifierDistanceWalkingRunning" and unit == "mi": return v * 1.609344
    if t == "HKQuantityTypeIdentifierActiveEnergyBurned" and unit == "kJ": return v / 4.184
    if t == "HKQuantityTypeIdentifierOxygenSaturation" and v <= 1: return v * 100
    if t == "HKQuantityTypeIdentifierWalkingSteadiness" and v <= 1: return v * 100
    if t in ("HKQuantityTypeIdentifierAppleExerciseTime", "HKQuantityTypeIdentifierAppleStandTime") and unit == "s": return v / 60
    return v


def merged_minutes(iv):
    iv.sort(); tot, cs, ce = 0.0, None, None
    for s, e in iv:
        if cs is None or s > ce:
            if cs is not None: tot += (ce - cs).total_seconds()
            cs, ce = s, e
        else: ce = max(ce, e)
    if cs is not None: tot += (ce - cs).total_seconds()
    return tot / 60


def main(path):
    src = path
    if zipfile.is_zipfile(path):
        z = zipfile.ZipFile(path)
        name = next(n for n in z.namelist() if n.endswith("export.xml") and "cda" not in n.lower())
        src = z.open(name)
    sums = defaultdict(lambda: defaultdict(float))
    srcsum = defaultdict(lambda: defaultdict(float))  # iPhone·Watch가 같이 잰 값은 기기별로 더한 뒤 큰 쪽만 써요
    means = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    mx = defaultdict(dict); mn = defaultdict(dict)
    sleep = defaultdict(lambda: defaultdict(list))  # 날짜 -> 종류 -> 구간
    bed = defaultdict(list)  # 날짜 -> 잠든 시각
    workouts = defaultdict(lambda: [0, 0.0])
    nrec = defaultdict(int)
    for _, el in ET.iterparse(src, events=("end",)):
        tag = el.tag
        if tag == "Record":
            t = el.get("type"); a = el.attrib
            try:
                s, e = ptime(a["startDate"]), ptime(a["endDate"])
            except Exception:
                el.clear(); continue
            d = s.date().isoformat()
            if t == "HKCategoryTypeIdentifierSleepAnalysis":
                v = a.get("value", ""); wd = e.date().isoformat()
                if e > s and (e - s) < timedelta(hours=16):
                    if v in ASLEEP:
                        sleep[wd]["asleep"].append((s, e)); bed[wd].append(s)
                        if v == DEEP: sleep[wd]["deep"].append((s, e))
                        if v == REM: sleep[wd]["rem"].append((s, e))
                    elif v == AWAKE: sleep[wd]["awake"].append((s, e))
                nrec[wd] += 1
            elif t == "HKCategoryTypeIdentifierMindfulSession":
                sums[d]["마음 챙김(분)"] += (e - s).total_seconds() / 60; nrec[d] += 1
            elif t in SUM or t in MEAN:
                try: v = scale(t, a.get("unit", ""), float(a["value"]))
                except Exception: el.clear(); continue
                nrec[d] += 1
                if t in SUM: srcsum[d][(SUM[t], a.get("sourceName", ""))] += v
                if t in MEAN:
                    m = means[d][MEAN[t]]; m[0] += v; m[1] += 1
                if t in MAXMIN:
                    hi, lo = MAXMIN[t]
                    mx[d][hi] = max(mx[d].get(hi, v), v); mn[d][lo] = min(mn[d].get(lo, v), v)
            el.clear()
        elif tag == "Workout":
            try:
                s, e = ptime(el.get("startDate")), ptime(el.get("endDate"))
                w = workouts[s.date().isoformat()]; w[0] += 1; w[1] += (e - s).total_seconds() / 60
            except Exception: pass
            el.clear()
        elif tag in ("ActivitySummary", "Correlation", "ClinicalRecord", "Audiogram", "VisionPrescription"):
            el.clear()
    for d, by in srcsum.items():
        for (k, _), v in by.items(): sums[d][k] = max(sums[d].get(k, 0.0), v)
    days = sorted(set(sums) | set(means) | set(sleep) | set(workouts))
    cols = (["날짜", "수면(시간)", "깊은 수면(시간)", "렘 수면(시간)", "깬 시간(분)", "잠든 시각"]
            + list(SUM.values()) + ["마음 챙김(분)"] + list(MEAN.values()) + ["심박 최고", "심박 최저", "운동 기록 수", "운동 기록(분)", "기록 개수"])
    out = os.path.join(os.path.dirname(os.path.abspath(path)), "apple_health_daily.csv")
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(cols)
        for d in days:
            row = {"날짜": d, "기록 개수": nrec[d]}
            sl = sleep.get(d)
            if sl and sl.get("asleep"):
                row["수면(시간)"] = round(merged_minutes(sl["asleep"]) / 60, 2)
                row["깊은 수면(시간)"] = round(merged_minutes(sl.get("deep", [])) / 60, 2) if sl.get("deep") else ""
                row["렘 수면(시간)"] = round(merged_minutes(sl.get("rem", [])) / 60, 2) if sl.get("rem") else ""
                row["깬 시간(분)"] = round(merged_minutes(sl.get("awake", []))) if sl.get("awake") else ""
                # 잠든 시각: 그날 깬 잠의 시작 중 가장 이른 시각, 자정 넘으면 24+시
                b = min(bed[d]); dd = datetime.fromisoformat(d)
                row["잠든 시각"] = round((b - (dd - timedelta(days=1))).total_seconds() / 3600, 2)
            for k, v in sums[d].items(): row[k] = round(v, 1 if "km" not in k else 2)
            for k, (s, n) in means[d].items(): row[k] = round(s / n, 1) if n else ""
            row.update(mx[d]); row.update(mn[d])
            if d in workouts: row["운동 기록 수"], row["운동 기록(분)"] = workouts[d][0], round(workouts[d][1])
            w.writerow([row.get(c, "") for c in cols])
    print(f"{len(days)}일 요약 -> {out}  ({days[0] if days else '-'} ~ {days[-1] if days else '-'})")


if __name__ == "__main__":
    if len(sys.argv) < 2: sys.exit("사용법: python apple_health_daily.py 내보내기.zip")
    main(sys.argv[1])
