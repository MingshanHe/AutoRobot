# Sync, backup and the trash

AutoRobot has no server. If you want the same projects on two computers, it can keep them in a **private GitHub repository of yours**. If you only want a copy in a safe place, make a [backup](#backup).

**What has been tried so far.** The sync is tested against a stand-in for GitHub that runs inside the tests. It has not been used with the real GitHub yet. Make a backup before you switch it on.

## Set it up

1. On GitHub, make a new repository. Choose **Private** and leave it empty.
2. Make a token for it: your GitHub settings > Developer settings > Personal access tokens > **Fine-grained tokens** > Generate new token. Under **Repository access** choose **Only select repositories** and pick the new one. Under **Permissions** give **Contents** the value **Read and write**.
3. In AutoRobot, open **Settings > GitHub**, paste the token and choose the repository.
4. Do the same on the other computer. Use a second token there, so you can block one computer without the other.

Classic tokens (`ghp_...`) are refused, because they open all your repositories. Signing in with a code in the browser works only in versions that were built with a [GitHub App](#signing-in-with-a-code).

The token is kept in the password store of the system, never in a file. A public repository is refused. This is checked at the start of every sync and once more before the upload, because you could make it public at any time.

Under **When to sync**, choose **After each run and at start** or **Only when I ask**. **Sync now** works with both. Without a connection nothing is lost: it tries again after 1, 2, 5, 15, 30 and then every 60 minutes, or when GitHub accepts requests again.

## What goes into the repository

| Goes up | Stays on this computer |
|---|---|
| Settings, without the ones on the right | The slicer, the repository itself, and the addresses of model providers |
| Your own library entries, modules, printers and tasks | Keys and tokens |
| Projects: description, goals, attached files, notes on real prints | The draft you are editing |
| Runs: conditions, result, the list of steps, every version with its design and reports | Meshes, simulation data, replays, assembly steps: they can be made again |
| Frozen copies of the modules and the library that a run used | Exported print files and files from Fusion |
| | The cache, the trash, the folder backups |
| | Conversations, unless you switch them on |
| | Runs that are not over. They follow when they are |

**Conversations.** The switch is called **Include every message**. While it is off, the list of steps only says what happened: which tool, which version, when, and whether there was an error. What you and the model wrote, what the model thought, and what the tools received and returned is left out. The description of the project, your feedback at the start of a run, the one-line summary of a version and the reason why a run ended are not part of the conversation and are always uploaded. While it is on, everything is uploaded. When you switch it off again, nothing new is added, but what is already in the repository stays there. Delete the run or the repository if you want it gone.

**Files that look like they hold a key are not uploaded.** Every file is searched for the usual forms (`sk-`, `AIza`, `ghp_`, `AKIA`, private keys, `Bearer ...`, addresses with a password) and for the keys that this computer really has. If one file of a module is stopped, the whole module is. The list of files that were left out says why. The search is a safety net. It cannot know every kind of secret, and it does not look inside images or archives.

Files larger than 40 MB are left out and listed. File names that do not work on Windows are too.

The repository has the same folders as the workspace, plus `autorobot.json`, which marks it, and `deleted/`. You can read it on GitHub and add a README. AutoRobot leaves files with other names alone. It refuses a repository that has folders with its names but no `autorobot.json`.

## When both computers changed something

| | What happens |
|---|---|
| Runs, versions, steps | Both stay |
| Settings | Put together one by one. If both changed the same one, the computer that syncs later wins |
| Project descriptions, run data, reports | Put together field by field, with the same rule |
| Library entries, modules, printers, tasks, attached files | You decide. Until then, each computer goes on with its own version |
| Two different projects with the same name | The one on the computer that syncs later gets a new name, like `arm-2` |

**Keep mine** uploads your version. **Use the other** takes theirs and moves yours to the trash. **Keep both** adds theirs with a number in its name, its id and its title.

## Modules are programs

A module that arrives from the repository could do anything that you can do on your computer. So:

- A module that is new here stays off, even if it is on elsewhere. Switch it on once on every computer.
- The result of a sync lists every module that was added, changed or deleted by it. A module that is already on and was changed elsewhere stays on, and the next run uses the new version.
- Frozen modules have a name that ends in a fingerprint of their content. If it does not match, they are not used.

Everybody who can write to the repository can put programs on your computers. Do not share it with people you would not give that to.

Names from the repository are checked before anything is written, so a file can never land outside the workspace. Links are ignored. An address of a model provider in the repository is not used, because your key would be sent to it.

## Deleting

What you delete goes into the trash here, and at the next sync on the other computer too. For 30 days you can bring it back under **Settings > Storage**. Bringing it back on one computer brings it back on the other.

- A small file in `deleted/` says what was deleted and when. Without it, nothing is ever deleted on another computer. So a damaged disk, a missing folder or an emptied repository cannot empty the others: files that are missing without such a note are uploaded or downloaded again.
- If something was deleted on one computer and changed on the other, the change wins and it comes back.
- If a run of a deleted project is still open on the other computer, the project is moved to the trash when that run is over.
- Deleting does not remove anything from the history of the repository. If something must disappear from GitHub, delete the repository, make a new one and choose it.

## Backup

**Settings > Storage > Save a backup** makes one ZIP file with the workspace as it is now, including conversations, print files and drafts. It has no keys, no cache, no trash, no meshes and no simulation data. Files that look like they hold a key are left out.

Restoring replaces the workspace. What was there before is moved to the trash in one piece, and can be put back for 30 days. The slicer and the repository of this computer stay as they are, and so does the address of every model provider that you have saved a key for. A backup can have modules in it, and modules are programs. Only restore files that you made.

After restoring, the next sync puts the restored content and the repository together. Nothing is deleted because it was not in the backup, and what was deleted after the backup comes back.

**Free up space** deletes the cache, and the meshes and simulation data of all versions except the newest one of each project. They are made again when you open such a version and press Rebuild. Projects with an open run are left alone.

## Data from version 0.1

The first start looks for data of version 0.1 in `.autorobot/data`, or in the folder that `AUTOROBOT_DATA` names. Every task becomes a project with its runs, versions and reports. Tasks that you wrote yourself become projects of their own. Times stay as they were, versions are numbered over the whole project, and texts that the old version wrote stay in Chinese.

The old folder is only read and never changed or deleted. A copy of its database is put into `backups/`. Either everything arrives or nothing: if something goes wrong, the workspace stays as it was and the next start tries again. Records that are damaged are counted and left out. `migrated.yaml` remembers what is done; delete it if you want to do it again. Settings and keys of version 0.1 are not taken over. Library entries need no moving.

## For developers

### Signing in with a code

Register a GitHub App (GitHub > Settings > Developer settings > GitHub Apps). Switch on **Device Flow**, switch off the webhook, and give the repository permission **Contents: Read and write**. Put its client ID into the setting `github/client_id`. A client ID is not a secret, and a client secret is not needed. Users also have to install the app for their one repository.

Sign-ins of this kind last 8 hours. AutoRobot renews them with the refresh token, which is kept in the password store as `github/refresh` and lasts six months.

### How one sync works

The code is in `autorobot/sync/`: `rules.py` (what is synced and how it is merged, without network), `engine.py` (one sync), `conflicts.py`, `github.py` (the requests), `__init__.py` (signing in, when to sync, the state for the interface).

1. Ask whether the repository is private. Read the list of files of its newest commit.
2. Compare three versions of every file by the fingerprint that git uses: here, there, and after the last sync. The last one is in `cache/sync/base.json`. If that file is missing, both sides are put together and nothing is lost.
3. Take over deletions, then download what is new there and merge. More than 200 files come as one archive.
4. Upload what is new here in one commit on top of the commit from step 1. If the branch has moved in the meantime, GitHub refuses it, and everything starts again at step 1. Nothing is ever overwritten by force.

`base.json` keeps two fingerprints per file, because settings and steps are not uploaded exactly as they are here.

Two rules must stay true when you add something to `rules.py`: a path without a rule is not synced, and nothing is written before `safe()` has seen its name.

The tests never contact GitHub. `tests/fake_github.py` answers instead.
