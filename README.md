# Caption Tag Manager & Editor

A simple desktop tool for cleaning up the **caption tags** in your music training datasets (LoRA / fine-tuning).

Point it at a folder of caption files and it shows every tag in one list, finds messy or duplicate tags, and fixes them across **all your files at once**. It also has a built-in audio player so you can listen to a track while you edit its tags.

Built with Python and Tkinter (dark theme). Originally made for YuE2 captions, but it works with any dataset that stores tags in text or JSON "sidecar" files.

---

## What it can do

- **See all your tags in one place.** A tag index shows every tag in the dataset so you can spot typos and near-duplicates.
- **Find look-alike tags.** Spots things like `synth-pop` / `synthpop`, or `lead synths` / `synth leads`, and highlights them in matching colours. Tags that are too long (more than 3 words) are highlighted in orange.
- **Merge look-alikes in one click.** Rewrites a whole group of look-alike tags to the most-used version.
- **Batch clean-ups.** Fix extra spaces, strip quotes, remove duplicate tags, standardise hyphens and plurals, lowercase everything, and remove filler words like "with a" or "cutting through the".
- **Find and replace tags or words.** Swap one tag for another, remove a word from every tag, or change a word inside every tag (for example `female` → `male`).
- **Add an activation tag** to the front of every caption.
- **Add singer tags** (like `singer a`) to the tracks that share the same singer, placed in the right spot automatically.
- **Health reports.** Find conflicting tags, rare or near-universal tags, files with too many or too few tags, redundant tags, and formatting problems.
- **Sort tags** by category (genre, mood, vocals, etc.) or by how often they're used.
- **Edit any file by hand.** Changes auto-save as you type.
- **Play the audio** that matches each caption file.
- **Automatic backups and a Restore button**, so you can always undo.

---

## Requirements

- Python 3.9 or newer
- Tkinter (included with the standard Python installer on Windows and macOS)
- `pygame` (optional, only needed for the audio player)

```bash
pip install pygame
```

## Running it

```bash
python correcttagsv28.py
```

---

## What kind of files does it read?

It reads the caption files ("sidecars") sitting directly inside the folder you pick. It does not look inside subfolders.

Supported endings: `.txt`, `.yue2.txt`, `.yue.txt`, `.mm3.txt`, `.json`, `.caption.json`, `.lyrics.txt`

Tags can look like this:

```
caption: rock, female vocal, energetic, 120 bpm, electric guitar
```

or just a plain comma-separated list:

```
rock, female vocal, energetic, 120 bpm, electric guitar
```

or a `.json` file with a `tags` or `caption` field.

> `.lyrics.txt` files are never changed by the Singer Tag tool.

**Audio linking:** if a caption file has a matching `.flac`, `.mp3`, or `.wav` with the same name in the same folder, the player links to it automatically.

---

## Quick start

1. Click **📁 Select Folder** and choose your dataset folder. A backup is made automatically before anything is changed.
2. Click **🔍 Analyse Tag Variants** to highlight messy and look-alike tags.
3. Click a highlighted tag to see why it was flagged, then click **🔗 Merge Variant Group** to fix it.
4. Run the **Automated Fault Cleaners** for quick fixes.
5. Open **🧰 Tag Health & Tools** for deeper reports.
6. Click **🔄 Reload Captions** any time to refresh from disk.

Most batch fixes show a **preview** of what will change before anything is written. You can turn this off with the *Preview changes before applying batch fixes* tickbox.

---

## The screen, explained

### Top toolbar

| Button | What it does |
|---|---|
| 📁 Select Folder | Load a dataset folder |
| 🔄 Reload Captions | Re-read everything from disk |
| ❓ Tag Manager Guide | Opens the built-in guide |
| 🧰 Tag Health & Tools | Opens reports and extra fixes |
| ⏪ Restore From Backup | Put your original files back |

### Left: Aggregated Tag Index

A list of every tag in your dataset.

- **Click a tag** to see which files use it.
- **Ctrl+click / Shift+click** to select several tags.
- **🔍 Analyse Tag Variants** highlights look-alike tags in matching colours and long tags in orange. Click **Clear Highlights** to turn it off.
- **🔗 Merge Variant Group** merges the selected tag's look-alike group into the most-used form. With nothing selected, it offers to merge **all** groups.
- **❌ Delete Selected Tag(s)** removes the selected tags from every file. This is permanent (apart from your backup).

### Middle: Automated Fault Cleaners

One-click fixes across the whole dataset:

| Button | What it does |
|---|---|
| Fix Multi-Spaces & Tabs | Turns messy spacing into single spaces |
| Strip Quotes | Removes stray quote marks around tags |
| Deduplicate Tags in Files | Removes tags repeated in the same file |
| Auto-Standardize Hyphens/Spaces | Makes `lo-fi` / `lo fi` consistent |
| Auto-Standardize Plurals | Makes `synth` / `synths` consistent |
| ✂️ Split Joining Phrases | Removes filler words like "with a" (see [Config files](#config-files)) |
| 🔤 Lowercase All Tags | Makes every tag lowercase |

### Middle: Tag Matcher & Sub-Word Tools

| Tool | What it does |
|---|---|
| **Sync Replace** | Replace one whole tag with another everywhere |
| **Remove Word From Tags** | Delete a word from inside every tag that has it |
| **Change Word In Tags** | Swap a word for another inside every tag |
| **Prepend Activation Tag** | Add a trigger tag to the front of every caption (skips files that already have it) |

Tips:

- Clicking a tag in the index fills in the **Replace Tag** box. Click the **With Tag** box and click another tag to fill that one.
- *Change Word* only matches whole words, so changing `male` will never touch `female`.
- If a change creates a duplicate in the same file, the duplicate is dropped automatically.

### Middle: Individual File Editor

- **Files Containing Selected Tag:** the files that use the tag you clicked.
- **Raw File Captions:** the real file contents. Type here and it **auto-saves**.
- **Parsed File Tags:** the clean list of tags. A **★** marks tags that appear in only one file.

### Right: Dataset Files

- **File Type** filter: show only certain extensions.
- **Single click** a file to load it in the editor and its audio in the player.
- **Double click** to open the file in your default text editor.
- **Ctrl+click, Shift+click, or Ctrl+A** to select several files.
- **🎤 Singer Tag For Selection…** opens the singer tag tool.
- The table shows how many tags each file has, and how many are unique.

### Integrated Audio Player

Play/Pause, a seek bar you can click or drag, and a volume slider. If `pygame` isn't installed, the player is disabled and shows a message.

---

## 🧰 Tag Health & Tools

Open this from the top toolbar.

### Reports (read-only)

Double-click any row to jump straight to that file or tag.

| Report | What it finds |
|---|---|
| ⚠ Conflicting Tags | Files with tags that shouldn't go together, like `male vocal` and `female vocal`. (Real duets may trigger this, which is fine.) |
| 📊 Rare / Near-Universal Tags | Tags used in only a few files, or in almost every file. Rare and long tags are good candidates to cut. |
| 📉 Tags-Per-File Outliers | Files with far more or far fewer tags than average |
| 🔁 Redundant Tags In A File | A tag already covered by a longer tag in the same caption |
| 🧪 Format Check | Odd punctuation, non-ASCII characters, number-only tags, filler words at the start or end, and non-standard BPM/key tags |

### Fixes (each shows a preview first)

| Fix | What it does |
|---|---|
| 🔗 Apply Alias Map | Rewrites tags using your `tag_aliases.cfg` (e.g. `synthesizer => synth`) |
| 🎚 Normalise BPM / Key Forms | `120bpm` or `bpm 120` → `120 bpm`; `key of A minor` → `a minor`; `f sharp minor` → `f# minor` |
| 🗂 Sort Tags: Category Order | Re-orders every caption by category (genre, singer, mood, vocals, instruments, tempo and key) |
| 📈 Sort Tags: Most-Used First | Re-orders every caption by how common each tag is |

> **Note:** Only use the sort tools if your trainer keeps tag order. If your trainer shuffles tags, sorting makes no difference.

### Safety

- **⏪ Restore From Backup…** puts your original files back.
- **📂 Open Config Folder** opens the folder with the `.cfg` files.

---

## 🎤 Singer tags

Use this to label which tracks have the same singer (like `singer a`, `singer b`).

1. In **Dataset Files**, select all the tracks by the same singer.
2. Click **🎤 Singer Tag For Selection…**
3. Choose **Add tag** or **Remove tag**, and type or pick the tag.
4. Choose where it goes:
   - **After the leading run of genre tags** (recommended)
   - After the last genre tag found anywhere
   - After the first N tags
   - At the very start
   - At the very end
5. Check the preview table. The new tag is shown like »this«. Files where no genre tag was found are flagged with ⚠. Double-click any row to set that file's position by hand.
6. Click **Apply**.

Tick **Replace any existing 'singer x' tag** when moving a track from one singer to another. Leave it off if a track can be a duet with two singers.

---

## Config files

The first time you run the tool, it creates these files next to the script. They are plain text, so you can edit them in Notepad. Lines starting with `#` are comments.

| File | What it's for |
|---|---|
| `joining_words.cfg` | Filler words and phrases removed by **Split Joining Phrases** (one per line) |
| `protected_phrases.cfg` | Phrases that must not be split, like `drum and bass` or `rock and roll` |
| `conflicting_tags.cfg` | Tags that shouldn't appear together, separated by `\|`, e.g. `male vocal \| female vocal` |
| `tag_aliases.cfg` | Tag rewrites in the form `alias => canonical`, e.g. `synthesizer => synth` |
| `tag_categories.cfg` | Tag categories used for sorting and for singer tag placement. Edit the `[genre]` list to match the tags you use. |

---

## Backups and undo

- The first time a file is about to change, a copy is saved in a new folder inside your dataset called `_backup_<date>_<time>`.
- **Restore From Backup** copies those files back. Before it does, your current versions are saved to a `_prerestore_` folder, so a restore can be undone too.
- You can also point Restore at any older `_backup_` folder.

---

## Good to know

- Only files **directly inside** the selected folder are used. Subfolders are ignored.
- Changes are written to your real files. Backups are automatic, but it's still sensible to keep your own copy of an important dataset.
- You can change the "long tag" limit by editing `MAX_TAG_WORDS` near the top of the script (the default is 3).
- You can change which audio formats are linked by editing `AUDIO_EXTS` near the top of the script.

---

## Built-in help

Click **❓ Tag Manager Guide** inside the app to open a quick reference at any time.
