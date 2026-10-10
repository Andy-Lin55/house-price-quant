#!/usr/bin/env python3
"""下载 linpingta/lianjia-eroom-analysis 历史挂牌快照（北京37个+上海6个）.
这些是 GitHub 现成数据, 不受链家风控影响, 是微观归因的核心资产.
"""
import json, subprocess, sys, time
from pathlib import Path

RAW = Path("data/raw")
RAW.mkdir(parents=True, exist_ok=True)

REPO = "linpingta/lianjia-eroom-analysis"

def list_files(folder):
    out = subprocess.run(
        ["gh", "api", f"repos/{REPO}/contents/{folder}"],
        capture_output=True, text=True)
    return json.loads(out.stdout)

def download(folder, fname, dest_dir):
    dest = dest_dir / fname
    if dest.exists() and dest.stat().st_size > 1000:
        return "skip"
    url = f"https://raw.githubusercontent.com/{REPO}/master/{folder}/{fname}"
    r = subprocess.run(["curl", "-sL", "-o", str(dest), url, "--max-time", "120"],
                       capture_output=True)
    ok = dest.exists() and dest.stat().st_size > 1000
    return "ok" if ok else "fail"

def main():
    for folder, city in [("bj_data", "bj"), ("sh_data", "sh")]:
        dest_dir = RAW / city / "history"
        dest_dir.mkdir(parents=True, exist_ok=True)
        files = list_files(folder)
        print(f"[{city}] {len(files)} files to download")
        done = ok = 0
        for f in files:
            fname = f["name"]
            if not fname.endswith(".csv"):
                continue
            res = download(folder, fname, dest_dir)
            done += 1
            ok += (res == "ok")
            if done % 5 == 0 or res == "fail":
                print(f"  [{city}] {done}/{len(files)} ok={ok} last={fname} {res}")
            time.sleep(0.3)
        print(f"[{city}] DONE {ok}/{done} successful")

if __name__ == "__main__":
    main()
