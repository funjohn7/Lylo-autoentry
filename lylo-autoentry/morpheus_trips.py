"""Query upcoming Morpheus trips using the configured SWAT Integration API."""
import argparse
import asyncio
import json
import sys

from autoentry.swat_api import collect


def main():
    parser = argparse.ArgumentParser(description="查询未来接车行程并输出 JSON / List upcoming pickups as JSON")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--employee-id", action="append", help="Employee ID，可重复 / repeatable")
    group.add_argument("--name", action="append", help="完整姓名，可重复 / exact name, repeatable")
    args = parser.parse_args()
    targets = args.employee_id or args.name or []
    try:
        rows, issues, scanned = asyncio.run(collect("specific" if targets else "all",
                                                    "name" if args.name else "employee_id", targets))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    trips = [
        {"passenger_id": passenger, "trip_id": trip, "phone": phone or None,
         "pickup_time_sgt": pickup, "car_plate": plate or None}
        for (passenger, trip), (phone, pickup, plate) in rows.items()
    ]
    trips.sort(key=lambda row: (row["pickup_time_sgt"], row["trip_id"]))
    print(json.dumps({"passengers_scanned": scanned, "trips": trips, "issues": issues},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
