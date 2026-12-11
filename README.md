# dropbox-filename-cleaner

`clean_names.py` finds file and folder names in a Dropbox folder that cause trouble when the content moves elsewhere (for example to Google Drive or a Windows share), and renames them in place. It works on a Dropbox team space through the Dropbox API.

## What it changes

| Problem | Example | Becomes |
|---|---|---|
| Characters `: " ? < > \| *` | `why?.txt` | `why-.txt` |
| Spaces, also leading, trailing, double and non-breaking | ` Annual report .pdf` | `Annual_report.pdf` |
| Space or underscore on both sides of a hyphen | `2020 - 2021.xlsx` | `2020-2021.xlsx` |

- The extension is kept apart, so `report .pdf` becomes `report.pdf`.
- If the new name already exists in the same folder, `_2`, `_3` and so on is added.
- Paths longer than 260 characters are listed, never changed.
- Renaming keeps the file's own modification date (`client_modified`); Dropbox sets its server date to the time of the rename.

## Requirements

- Python 3.9 or later, no extra packages
- [rclone](https://rclone.org) with a configured Dropbox remote. The script borrows its token: it runs `rclone about` so rclone renews an expired token, then reads it with `rclone config dump`. Nothing is printed.

## Usage

```
./clean_names.py list --remote dropbox --under "Team/Projects"
./clean_names.py rename --remote dropbox
./clean_names.py rename --remote dropbox --apply
./clean_names.py undo renames_20260101_120000.log.csv --remote dropbox --apply
```

1. **list** scans the folder (read only) and writes `problems.csv`: type, problem, path length, path and the proposed new name. `--under` takes a Dropbox path or a `https://www.dropbox.com/home/...` link.
2. **rename** without `--apply` is a dry run: it shows the first 20 renames and changes nothing.
3. **rename --apply** asks you to type `yes`, renames the deepest items first and writes `renames_<date>_<time>.log.csv`.
4. **undo** reverses a log. Undo the newest log first.

Options:

- `--remote NAME`: the rclone remote for Dropbox (default `dropbox`).
- `--under PATH`: with `rename`, only items in that subfolder of `problems.csv`.
- `--limit N`: with `rename`, only the first N items. Useful for a test with `--limit 1`.

Run `list` again after a rename run: `problems.csv` is not updated by `rename`, so an old list will report the items already renamed as failed.

## Good to know

- Only `rename --apply` and `undo --apply` write to Dropbox.
- A rename fails safely if the target name already exists (`autorename` is off); the log then shows the error.
- `problems.csv` and the logs contain real paths. They are ignored by git; keep them out of the repository.
- Names starting with `_` or `.` and names ending in a dot are not changed.
