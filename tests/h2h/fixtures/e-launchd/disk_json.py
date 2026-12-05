# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Free and total disk (KB, from df) -> the JSON the ops page's Health tab reads."""
import datetime
import json
import sys

free, total = int(sys.argv[1]), int(sys.argv[2])
print(json.dumps({"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                  "free_gb": round(free / 1048576, 1), "total_gb": round(total / 1048576, 1),
                  "used_pct": round(100 * (1 - free / total), 1)}))
