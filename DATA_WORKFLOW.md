# Dataset workflow

Git tracks code and DVC metadata. DVC tracks `data/raw/` and
`freight_rfqs_484121.csv`. The original CIS553DATA folder is unchanged.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dvc.txt
```

## Download after cloning

```bash
dvc pull
```

Sign in to a Google account with access to the configured Drive folder.
Share that folder with each team member directly. DVC stores content-addressed
cache objects there; use `dvc pull` to reconstruct the original files.

## Add or update data

Put document collections under `data/raw/`, then run:

```bash
dvc add data/raw freight_rfqs_484121.csv
dvc push
git add data/raw.dvc freight_rfqs_484121.csv.dvc
git commit -m "Update dataset"
git push
```

For the initial setup, also commit `.dvc/`, `.dvcignore`, `.gitignore`,
`data/.gitignore`, `requirements-dvc.txt`, and this guide. The staged removal
of the CSV from Git keeps the working file intact; its previous Git history
is retained.

GitHub stores tracking metadata, not the data itself. Run `dvc push` before
publishing a Git commit so collaborators can retrieve its dataset version.
DVC uploads changed file objects; modifying a CSV uploads a new whole-file
object, not only changed rows.

## Google Drive authentication

The remote is named `storage`. On first push/pull, complete the Google sign-in
flow. If Google reports "This app is blocked", follow the custom Google Cloud
OAuth setup in https://doc.dvc.org/user-guide/data-management/remote-storage/google-drive
and store credentials locally:

```bash
dvc remote modify --local storage gdrive_client_id YOUR_CLIENT_ID
dvc remote modify --local storage gdrive_client_secret YOUR_CLIENT_SECRET
```

Never commit personal OAuth tokens. DVC ignores `.dvc/config.local`.
