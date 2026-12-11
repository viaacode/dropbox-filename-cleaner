#!/usr/bin/env python3
"""Find and clean problem file and folder names in a Dropbox folder.

  clean_names.py list --under PATH       build problems.csv from a live, read-only scan
  clean_names.py rename                  dry run, changes nothing
  clean_names.py rename --apply          rename in Dropbox, writes renames_*.log.csv
  clean_names.py undo LOG [--apply]      reverse a rename run

PATH is a Dropbox path such as Team/Projects or a dropbox.com/home link.
Options: --remote NAME (rclone remote for Dropbox, default "dropbox"),
--under PATH (with rename: only that subfolder), --limit N (rename only).
Only 'rename --apply' and 'undo --apply' write to Dropbox.
Paths longer than 260 characters are listed but never changed.
"""
import argparse, csv, json, re, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIST = HERE / "problems.csv"
BAD = ':"?<>|*'
FIELDS = ["type", "problem", "path_length", "path", "new_name"]


def split_ext(name):
    stem, dot, ext = name.rpartition(".")
    return (stem, dot + ext) if stem else (name, "")


def clean(name):
    stem, ext = split_ext(name)
    out = []
    for part in (stem, ext):
        part = re.sub("[" + re.escape(BAD) + "]", "-", part)
        part = " ".join(part.split())  # trims and collapses all whitespace, also non-breaking spaces
        part = re.sub("[ _]+-[ _]+", "-", part)  # "a - b" and "a_-_b" become "a-b"
        out.append(part.replace(" ", "_"))
    return (out[0] or "unnamed") + out[1]


assert clean("a - b.pdf") == "a-b.pdf"
assert clean("Report .pdf") == "Report.pdf"
assert clean(" two  spaces\xa0here ") == "two_spaces_here"
assert clean("a_-_b") == "a-b" and clean("why?.txt") == "why-.txt"
assert clean(".hidden") == ".hidden" and clean("   ") == "unnamed" and clean(" .pdf") == "unnamed.pdf"


def problems(name, path):
    found = [f"character {c}" for c in BAD if c in name]
    if name != name.strip():
        found.append("leading or trailing space")
    if "\xa0" in name:
        found.append("non-breaking space")
    if " " in name.strip():
        found.append("space")
    if "_-_" in name:
        found.append("underscores around hyphen")
    if len(path) > 260:
        found.append("path longer than 260")
    if not found and clean(name) != name:
        found.append("other whitespace")
    return found


def dropbox_path(value):
    """Accept a dropbox.com/home link or a path."""
    if value.startswith("http"):
        value = urllib.parse.unquote(urllib.parse.urlparse(value).path).removeprefix("/home/")
    return value.strip("/")


def build_list(api, under):
    rows = api.scan(under)
    taken = {p.lower() for _, p in rows}
    out = []
    for kind, full in rows:
        parent, _, name = full.rpartition("/")
        found = problems(name, full)
        if not found:
            continue
        new = clean(name)
        if new == name:
            new = ""
        else:
            stem, ext = split_ext(new)
            n = 2
            while f"{parent}/{new}".lower() in taken:
                new = f"{stem}_{n}{ext}"
                n += 1
            taken.add(f"{parent}/{new}".lower())
        out.append([kind, "; ".join(found), len(full), full, new])
    with LIST.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerows(out)
    counts = Counter(p for r in out for p in r[1].split("; "))
    print(f"{len(rows)} items checked, {len(out)} with a problem, "
          f"{sum(1 for r in out if r[4])} can be renamed -> {LIST}")
    for problem, n in counts.most_common():
        print(f"  {n:6}  {problem}")


class Dropbox:
    def __init__(self, remote):
        self.remote = remote
        self.refresh()
        self.root = None
        account = self.post("users/get_current_account", None)
        self.root = account["root_info"]["root_namespace_id"]

    def refresh(self):
        # 'about' makes rclone renew an expired token before we read it from the config.
        subprocess.run(["rclone", "about", self.remote + ":"], capture_output=True, check=True)
        cfg = json.loads(subprocess.check_output(["rclone", "config", "dump"]))
        self.token = json.loads(cfg[self.remote]["token"])["access_token"]

    def post(self, endpoint, data):
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}
        if self.root:
            headers["Dropbox-API-Path-Root"] = json.dumps({".tag": "root", "root": self.root})
        req = urllib.request.Request("https://api.dropboxapi.com/2/" + endpoint,
                                     json.dumps(data).encode(), headers)
        return json.load(urllib.request.urlopen(req, timeout=120))

    def scan(self, folder):
        """Read-only recursive listing of one folder: (type, path) pairs."""
        page = self.post("files/list_folder", {"path": "/" + folder, "recursive": True})
        entries = page["entries"]
        while page["has_more"]:
            page = self.post("files/list_folder/continue", {"cursor": page["cursor"]})
            entries += page["entries"]
        return [(e[".tag"], e["path_display"].lstrip("/"))
                for e in entries if e["path_display"].strip("/").lower() != folder.lower()]

    def move(self, source, target):
        data = {"from_path": "/" + source, "to_path": "/" + target, "autorename": False}
        for attempt in range(5):
            try:
                self.post("files/move_v2", data)
                return "ok"
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    self.refresh()
                elif e.code == 429:
                    time.sleep(int(e.headers.get("Retry-After", 10)))
                else:
                    return f"error {e.code}: {e.read().decode(errors='replace')[:200]}"
            except urllib.error.URLError as e:
                return f"error: {e.reason} (check in Dropbox whether it was renamed)"
        return "error: gave up after 5 attempts"


def run_moves(api, moves, apply, log_prefix):
    if not apply:
        for source, target in moves[:20]:
            print(f"  {source}\n    -> {target.rpartition('/')[2]!r}")
        print(f"DRY RUN: {len(moves)} renames planned, nothing changed. Add --apply to run.")
        return
    if input(f"Rename {len(moves)} items in Dropbox? Type yes: ") != "yes":
        sys.exit("Aborted.")
    log = HERE / f"{log_prefix}_{datetime.now():%Y%m%d_%H%M%S}.log.csv"
    failed = 0
    with log.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["from", "to", "result"])
        for source, target in moves:
            result = api.move(source, target)
            failed += result != "ok"
            w.writerow([source, target, result])
            print(f"[{result}] {source}\n    -> {target.rpartition('/')[2]!r}")
            f.flush()
    print(f"Done: {len(moves) - failed} renamed, {failed} failed. Log: {log}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["list", "rename", "undo"])
    ap.add_argument("log", nargs="?")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--under", default="")
    ap.add_argument("--remote", default="dropbox")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    a.under = dropbox_path(a.under)
    if a.action == "list":
        if not a.under:
            ap.error("list needs --under PATH")
        return build_list(Dropbox(a.remote), a.under)
    if a.action == "undo":
        if not a.log:
            ap.error("undo needs a log file")
        with open(a.log, encoding="utf-8", newline="") as f:
            done = [r for r in csv.DictReader(f) if r["result"] == "ok"]
        moves = [(r["to"], r["from"]) for r in reversed(done)]
    else:
        with LIST.open(encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.DictReader(f) if r["new_name"]]
        if a.under:
            prefix = (a.under + "/").lower()
            rows = [r for r in rows if r["path"].lower().startswith(prefix)]
        # Deepest first, so the parent paths of the remaining items stay valid.
        rows.sort(key=lambda r: r["path"].count("/"), reverse=True)
        moves = [(r["path"], r["path"].rpartition("/")[0] + "/" + r["new_name"]) for r in rows]
        moves = moves[:a.limit]
    run_moves(Dropbox(a.remote) if a.apply else None, moves, a.apply,
              "undo" if a.action == "undo" else "renames")


if __name__ == "__main__":
    main()
