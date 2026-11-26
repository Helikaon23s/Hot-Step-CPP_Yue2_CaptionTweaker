import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import unicodedata
from datetime import datetime
from collections import Counter, defaultdict
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

# Audio Playback Engine (Pygame)
try:
    import pygame
    pygame.mixer.init()
    AUDIO_SUPPORTED = True
except ImportError:
    AUDIO_SUPPORTED = False

# Audio Formats to Link
AUDIO_EXTS = (".flac", ".mp3", ".wav")

# Default joining words and phrases for cfg file
DEFAULT_JOINING_WORDS = [
    "supported by",
    "with a sense of",
    "cutting through the",
    "cutting through a",
    "cutting through an",
    "carrying the",
    "across a",
    "across an",
    "with a",
    "with an",
    "with the",
    "and a",
    "and an",
    "for a",
    "for the",
    "with",
    "for",
    "and",
    "the"
]

CFG_FILENAME = "joining_words.cfg"

# Only files directly inside the selected folder with these endings are treated as sidecars
VALID_EXTS = (".yue2.txt", ".yue.txt", ".txt", ".mm3.txt", ".caption.json", ".json", ".lyrics.txt")


def load_joining_words(cfg_path: str) -> list:
    """Loads joining phrases from a config file, sorted longest-first to prevent partial matches."""
    if not os.path.exists(cfg_path):
        try:
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write("# Joining words and phrases to remove (one per line)\n")
                for word in DEFAULT_JOINING_WORDS:
                    f.write(f"{word}\n")
        except Exception as e:
            print(f"Error creating default {cfg_path}: {e}")

    words = []
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    words.append(line)
    except Exception as e:
        print(f"Error reading {cfg_path}: {e}")

    # Sort descending by length so multi-word phrases match before individual words
    words.sort(key=lambda x: len(x), reverse=True)
    return words


def sanitize_tag(raw_tag: str) -> str:
    """Clean and normalize a single caption tag."""
    cleaned = raw_tag.strip(" \t\n\r\"'")
    if cleaned.lower().startswith("caption:"):
        cleaned = cleaned[8:].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


# ----------------------------------------------------------------------
# Look-alike tag detection
# ----------------------------------------------------------------------
STOPWORDS = {"a", "an", "the", "of", "with", "and", "for", "in", "on", "to"}
SPELLING_MAP = {
    "centre": "center", "theatre": "theater", "metre": "meter", "fibre": "fiber", "grey": "gray",
    "programme": "program", "catalogue": "catalog", "dialogue": "dialog", "analogue": "analog",
}
ABBREV_MAP = {"synthesizer": "synth", "gtr": "guitar", "vox": "vocal", "perc": "percussion"}
DECADE_WORDS = {
    "twenties": "20s", "thirties": "30s", "forties": "40s", "fifties": "50s",
    "sixties": "60s", "seventies": "70s", "eighties": "80s", "nineties": "90s",
}
SINGULAR_EXCEPTIONS = {
    "blues", "news", "series", "species", "lens", "gas", "atlas", "canvas", "chaos", "yes", "bonus",
}
VARIANT_COLORS = [
    ("#5c4a00", "#ffe082"), ("#004d40", "#80cbc4"), ("#4a148c", "#ce93d8"),
    ("#7f2a2a", "#ef9a9a"), ("#0d47a1", "#90caf9"), ("#33691e", "#c5e1a5"),
]

# Long-tag detection (part of Analyse Tag Variants): a tag with MORE than this many
# words is flagged. Words are split on whitespace, so "synth-pop" counts as one word.
MAX_TAG_WORDS = 3
LONG_TAG_COLORS = ("#8a3b00", "#ffcc80")  # (background, foreground) in the tag index


def _singularize(tok: str) -> str:
    if len(tok) <= 3 or tok in SINGULAR_EXCEPTIONS:
        return tok
    if tok.endswith("ies") and len(tok) > 4:
        return tok[:-3] + "y"
    if tok.endswith(("ches", "shes", "xes")):
        return tok[:-2]
    if tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def _light_tokens(tag: str) -> list:
    s = unicodedata.normalize("NFKD", tag)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("\u2019", "").replace("'", "").replace("`", "")
    s = s.replace("&", " and ")
    return re.findall(r"[^\W_]+", s)


def _normalize_token(t: str) -> list:
    if t == "n":
        return ["and"]
    if t == "rnb":
        return ["r", "and", "b"]
    m = re.fullmatch(r"(?:19)?(\d{2})s", t)
    if m:
        return [m.group(1) + "s"]
    if t in DECADE_WORDS:
        return [DECADE_WORDS[t]]
    if len(t) >= 6:
        t = re.sub(r"is(e|ed|es|er|ers|ing|ation|ations)$", r"iz\1", t)
        t = re.sub(r"ys(e|ed|es|ing)$", r"yz\1", t)
    if len(t) >= 5 and re.search(r"our(s|ed|ing)?$", t):
        t = re.sub(r"our(s|ed|ing)?$", r"or\1", t)
    t = _singularize(t)
    t = SPELLING_MAP.get(t, t)
    return [ABBREV_MAP.get(t, t)]


def normalize_tokens(tag: str) -> list:
    out = []
    for t in _light_tokens(tag):
        out.extend(_normalize_token(t))
    return out


def _within_one_edit(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diffs = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        return (len(diffs) == 2 and diffs[1] == diffs[0] + 1
                and a[diffs[0]] == b[diffs[1]] and a[diffs[1]] == b[diffs[0]])
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def _find_typo_map(token_counts: Counter) -> dict:
    cand = [t for t in token_counts if len(t) >= 5 and t.isalpha()]
    buckets = defaultdict(set)
    for w in cand:
        buckets[w].add(w)
        for i in range(len(w)):
            buckets[w[:i] + w[i + 1:]].add(w)

    neighbours = defaultdict(set)
    for group in buckets.values():
        if len(group) > 1:
            g = list(group)
            for i in range(len(g)):
                for j in range(i + 1, len(g)):
                    if _within_one_edit(g[i], g[j]):
                        neighbours[g[i]].add(g[j])
                        neighbours[g[j]].add(g[i])

    typo_map = {}
    for w, nbrs in neighbours.items():
        best = max(nbrs, key=lambda n: token_counts[n])
        if token_counts[best] >= 3 * token_counts[w]:
            typo_map[w] = best
    return typo_map


def _canon(tokens: list, typo_map: dict) -> list:
    out = []
    for t in tokens:
        for _ in range(3):
            nt = typo_map.get(t)
            if nt is None:
                break
            t = nt
        out.append(t)
    return out


def analyze_tag_variants(tag_counts: dict):
    tokens_by_tag = {}
    token_counts = Counter()
    for tag, cnt in tag_counts.items():
        toks = normalize_tokens(tag)
        if toks:
            tokens_by_tag[tag] = toks
            for t in set(toks):
                token_counts[t] += cnt
    typo_map = _find_typo_map(token_counts)

    parent = {t: t for t in tokens_by_tag}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    by_flat, by_core = {}, {}
    for tag, toks in tokens_by_tag.items():
        c = _canon(toks, typo_map)
        flat = "".join(c)
        core = " ".join(sorted(t for t in c if t not in STOPWORDS))
        for table, key in ((by_flat, flat), (by_core, core)):
            if not key:
                continue
            if key in table:
                parent[find(tag)] = find(table[key])
            else:
                table[key] = tag

    members = defaultdict(list)
    for tag in tokens_by_tag:
        members[find(tag)].append(tag)

    groups = []
    for tags in members.values():
        if len(tags) < 2:
            continue
        ordered = sorted(tags, key=lambda t: (-tag_counts[t], 0 if " " in t else 1, 0 if "-" in t else 2, len(t), t.lower()))
        groups.append({"reference": ordered[0], "members": [(t, tag_counts[t]) for t in ordered]})
    groups.sort(key=lambda g: g["reference"].lower())

    tag_to_group = {t: i for i, g in enumerate(groups) for t, _ in g["members"]}
    return groups, tag_to_group, typo_map


def explain_difference(a: str, b: str, typo_map: dict) -> str:
    if a.lower() == b.lower():
        return "different capitalisation"
    ta, tb = _light_tokens(a), _light_tokens(b)
    if ta == tb:
        return "hyphen / space / punctuation difference"
    if "".join(ta) == "".join(tb):
        return "words joined vs separated"
    if "".join(map(_singularize, ta)) == "".join(map(_singularize, tb)):
        return "plural vs singular"
    na, nb = normalize_tokens(a), normalize_tokens(b)
    if "".join(na) == "".join(nb):
        return "alternate spelling / abbreviation / decade form"
    ca, cb = _canon(na, typo_map), _canon(nb, typo_map)
    if "".join(ca) == "".join(cb):
        pair = next(((p, q) for p, q in zip(na, nb) if p != q), None)
        return f"possible typo ('{pair[0]}' vs '{pair[1]}')" if pair else "possible typo"
    if sorted(ca) == sorted(cb):
        return "same words in a different order (check they mean the same)"
    if sorted(t for t in ca if t not in STOPWORDS) == sorted(t for t in cb if t not in STOPWORDS):
        return "differs by filler words (a / the / with / and ...) and/or word order"
    return "related through other variants in this group"


def tag_word_count(tag: str) -> int:
    return len(sanitize_tag(tag).split())


def find_long_tags(tag_counts, max_words: int = MAX_TAG_WORDS) -> set:
    """Return the tags that contain more than max_words words."""
    return {t for t in tag_counts if tag_word_count(t) > max_words}


def json_tag_key(data: dict) -> str:
    return "tags" if "tags" in data else "caption"


def serialize_tags(filename: str, original_content: str, tags: list) -> str:
    if filename.lower().endswith(".json"):
        try:
            data = json.loads(original_content)
            if isinstance(data, list):
                return json.dumps(tags, indent=2, ensure_ascii=False)
            if isinstance(data, dict):
                key = json_tag_key(data)
                data[key] = tags if isinstance(data.get(key), list) else ", ".join(tags)
                return json.dumps(data, indent=2, ensure_ascii=False)
        except Exception:
            pass

    lines = original_content.splitlines()
    caption_line_found = False
    new_lines = []
    
    for line in lines:
        if line.strip().lower().startswith("caption:"):
            prefix = line[:line.lower().find("caption:") + 8]
            new_lines.append(f"{prefix} {', '.join(tags)}")
            caption_line_found = True
        else:
            new_lines.append(line)
            
    if caption_line_found:
        return "\n".join(new_lines)
    
    return ", ".join(tags)


def map_json_tags(content: str, fn):
    try:
        data = json.loads(content)
    except Exception:
        return None

    if isinstance(data, dict):
        key = json_tag_key(data)
        val = data.get(key)
        if isinstance(val, list):
            new = [fn(t) if isinstance(t, str) else t for t in val]
        elif isinstance(val, str):
            new = fn(val)
        else:
            return None
        if new == val:
            return None
        data[key] = new
    elif isinstance(data, list):
        new = [fn(t) if isinstance(t, str) else t for t in data]
        if new == data:
            return None
        data = new
    else:
        return None
    return json.dumps(data, indent=2, ensure_ascii=False)


def format_time(seconds: float) -> str:
    """Formats float seconds into M:SS string."""
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


# ----------------------------------------------------------------------
# v27 helpers: config files, singer tags, BPM/key forms, format checks
# ----------------------------------------------------------------------
CONFLICTS_CFG = "conflicting_tags.cfg"
ALIASES_CFG = "tag_aliases.cfg"
PROTECTED_CFG = "protected_phrases.cfg"
CATEGORIES_CFG = "tag_categories.cfg"

# 'singer a', 'singer b', ... (also matches 'singer 1'). Used to find / replace existing singer tags
SINGER_RE = re.compile(r"^singer\s+\S+$", re.IGNORECASE)

DEFAULT_CONFLICTS = [
    "male vocal | female vocal",
    "slow tempo | fast tempo",
    "major key | minor key",
]
DEFAULT_ALIASES = [
    "# Format:  alias => canonical form   (whole tag, case-insensitive). Examples (remove the # to activate):",
    "# synthesizer => synth",
    "# female vocalist => female vocal",
    "# male vocalist => male vocal",
]
DEFAULT_PROTECTED = [
    "drum and bass",
    "rhythm and blues",
    "rock and roll",
    "r and b",
]
DEFAULT_CATEGORIES = [
    ("genre", [
        "rock", "pop", "jazz", "blues", "metal", "hip hop", "hip-hop", "rap", "trap", "r&b", "rnb", "soul", "funk",
        "country", "folk", "bluegrass", "electronic", "electro", "edm", "house", "techno", "trance", "dubstep",
        "drum and bass", "dnb", "ambient", "synthwave", "new wave", "indie", "alternative", "punk", "grunge",
        "reggae", "ska", "classical", "orchestral", "cinematic", "disco", "lo-fi", "lofi", "gospel", "latin",
        "bossa nova", "salsa", "reggaeton", "afrobeat", "k-pop", "j-pop", "shoegaze", "emo", "goth",
        "industrial", "swing", "ballad", "chillout", "downtempo", "trip hop", "garage", "grime", "dance",
    ]),
    ("mood", [
        "happy", "sad", "melancholic", "melancholy", "dark", "uplifting", "energetic", "calm", "relaxing",
        "dreamy", "romantic", "aggressive", "nostalgic", "epic", "emotional", "moody", "haunting", "hopeful",
        "mellow", "playful", "intense", "atmospheric",
    ]),
    ("vocals", [
        "male vocal", "female vocal", "vocal", "vocals", "choir", "harmony", "harmonies", "falsetto",
        "rap vocals", "spoken word", "instrumental",
    ]),
    ("instruments", [
        "guitar", "piano", "drums", "drum", "bass", "synth", "synthesizer", "strings", "violin", "cello",
        "saxophone", "trumpet", "organ", "keyboard", "flute", "percussion", "brass", "harp", "banjo",
        "ukulele", "808", "pad", "lead",
    ]),
    ("tempo and key", ["bpm", "tempo", "major", "minor", "slow", "fast", "upbeat", "mid-tempo", "groove"]),
]


def _ensure_cfg(path: str, header_lines: list, body_lines: list):
    if os.path.exists(path):
        return
    try:
        with open(path, "w", encoding="utf-8") as f:
            for line in header_lines + body_lines:
                f.write(line + "\n")
    except Exception as e:
        print(f"Error creating default {path}: {e}")


def _read_cfg_lines(path: str) -> list:
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    out.append(line)
    except Exception as e:
        print(f"Error reading {path}: {e}")
    return out


def phrase_regex(phrases):
    """One case-insensitive regex matching any phrase as whole words (so 'male' never matches inside 'female')."""
    phrases = [p for p in phrases if p]
    if not phrases:
        return None
    ordered = sorted(set(phrases), key=len, reverse=True)
    return re.compile("|".join(r"(?<!\w)" + re.escape(p) + r"(?!\w)" for p in ordered), re.IGNORECASE)


def load_conflict_sets(path: str) -> list:
    _ensure_cfg(path, ["# Mutually exclusive tags, one rule per line, options separated by |",
                       "# A caption containing two or more options from the same rule is reported.",
                       "# (Genuine duets may legitimately contain both male and female vocal tags.)"],
                DEFAULT_CONFLICTS)
    sets = []
    for line in _read_cfg_lines(path):
        parts = [p.strip() for p in line.split("|") if p.strip()]
        if len(parts) >= 2:
            sets.append(parts)
    return sets


def load_alias_map(path: str) -> dict:
    _ensure_cfg(path, ["# Alias map: rewrites whole tags to a canonical form."], DEFAULT_ALIASES)
    aliases = {}
    for line in _read_cfg_lines(path):
        if "=>" in line:
            old, new = line.split("=>", 1)
            old, new = old.strip(), new.strip()
            if old and new:
                aliases[old.lower()] = new
    return aliases


def load_protected_phrases(path: str) -> list:
    _ensure_cfg(path, ["# Phrases that contain joining words but must NOT be split by 'Split Joining Phrases'.",
                       "# One per line."],
                DEFAULT_PROTECTED)
    return sorted(_read_cfg_lines(path), key=len, reverse=True)


def load_categories(path: str) -> list:
    header = ["# Tag categories, in the order tags should appear after 'Sort Tags: Category Order'.",
              "# Keywords match whole words inside a tag; the first category (top to bottom) that matches wins.",
              "# 'singer x' tags are placed automatically right after [genre] unless you add a [singer] section.",
              "# The [genre] list is also what the Singer Tag tool uses to decide where 'after the genre tags' is.",
              ""]
    body = []
    for name, kws in DEFAULT_CATEGORIES:
        body.append(f"[{name}]")
        body.extend(kws)
        body.append("")
    _ensure_cfg(path, header, body)

    categories = []
    for line in _read_cfg_lines(path):
        if line.startswith("[") and line.endswith("]"):
            categories.append((line[1:-1].strip().lower(), []))
        elif categories:
            categories[-1][1].append(line)
    return categories


def build_category_matchers(categories: list) -> list:
    matchers = []
    for name, kws in categories:
        rx = phrase_regex(kws)
        matchers.append((name, (lambda t, rx=rx: bool(rx and rx.search(t)))))
    if not any(n == "singer" for n, _ in matchers):
        pos = next((i for i, (n, _) in enumerate(matchers) if n == "genre"), -1) + 1
        matchers.insert(pos, ("singer", lambda t: bool(SINGER_RE.match(t))))
    return matchers


def drop_changed_duplicates(pairs: list) -> list:
    """pairs = [(tag, changed)]. A changed tag that now duplicates another tag in the file is dropped."""
    def key(t):
        return sanitize_tag(t).lower()

    unchanged = {key(t) for t, changed in pairs if not changed}
    seen = set()
    out = []
    for t, changed in pairs:
        if changed:
            k = key(t)
            if not k or k in unchanged or k in seen:
                continue
            seen.add(k)
        out.append(t)
    return out


_BPM_RE = re.compile(r"^(?:bpm\s*[:=\-]?\s*(\d{2,3})|(\d{2,3})\s*-?\s*(?:bpm|beats per minute))$", re.IGNORECASE)
_KEY_RE = re.compile(
    r"^(?:key\s*(?:of)?\s*[:=\-]?\s*)?([a-g])\s*(#|b|sharp|flat)?\s*[- ]?\s*(major|minor|maj|min)\s*(?:key)?$",
    re.IGNORECASE,
)


def canonical_bpm_key(tag: str):
    """If the tag is a BPM or musical-key tag written in a non-standard way, return the standard form
    ('120 bpm', 'f# minor', 'bb major'); otherwise None."""
    t = tag.strip()
    m = _BPM_RE.match(t)
    if m:
        canon = f"{int(m.group(1) or m.group(2))} bpm"
        return canon if canon != t else None
    m = _KEY_RE.match(t)
    if m:
        letter = m.group(1).lower()
        acc = (m.group(2) or "").lower()
        acc = "#" if acc in ("#", "sharp") else ("b" if acc in ("b", "flat") else "")
        mode = "major" if m.group(3).lower().startswith("maj") else "minor"
        canon = f"{letter}{acc} {mode}"
        return canon if canon != t else None
    return None


def tag_format_issues(tag: str) -> list:
    issues = []
    if re.search(r"caption\s*:", tag, re.IGNORECASE):
        issues.append("leftover 'caption:' text")
    if any(ord(c) > 127 for c in tag):
        issues.append("non-ASCII characters")
    if re.search(r"[^\w\s\-&'+#/.%]", tag):
        issues.append("unusual punctuation")
    if re.search(r"^[\-&/.,;:!?+]|[\-&/.,;:!?+]$", tag):
        issues.append("leading/trailing punctuation")
    if re.fullmatch(r"[\d\s.]+", tag):
        issues.append("digits only")
    if len(tag) <= 1:
        issues.append("single character")
    words = tag.lower().split()
    if len(words) == 1 and words[0] in STOPWORDS:
        issues.append("only a filler word")
    elif len(words) > 1:
        if words[0] in STOPWORDS:
            issues.append(f"starts with filler word '{words[0]}'")
        if words[-1] in STOPWORDS:
            issues.append(f"ends with filler word '{words[-1]}'")
    canon = canonical_bpm_key(tag)
    if canon:
        issues.append(f"BPM/key written non-standardly (standard form: '{canon}')")
    return issues


class CaptionEditorApp:
    ISSUE_HINT = (
        "Tag check: press 🔍 Analyse Tag Variants (left) to highlight look-alike tags such as 'synth-pop' / 'synthpop' "
        f"or 'lead synths' / 'synth leads', plus any tag longer than {MAX_TAG_WORDS} words (orange). "
        "Click a highlighted tag to see what is flagged."
    )

    def __init__(self, root):
        self.root = root
        self.root.title("YuE2 Caption Tag Manager & Editor")
        self.root.geometry("1580x900")
        self.root.minsize(1100, 700)

        # Theme Colors
        self.bg_dark = "#1e1e1e"
        self.fg_light = "#e0e0e0"
        self.card_bg = "#252526"
        self.accent = "#007acc"
        self.entry_bg = "#2d2d2d"
        self.entry_fg = "#ffffff"

        self.root.configure(bg=self.bg_dark)
        self.configure_dark_theme()

        self.folder_path = ""
        self.folder_name = ""
        self.report_filepath = ""
        self.file_map = {}
        self.file_contents = {}

        # Audio state
        self.current_audio_file = None
        self.audio_length = 0.0
        self.is_playing = False
        self.is_dragging_scrubber = False
        self.playback_offset = 0.0
        self.audio_poll_job = None

        # Editor / backup state
        self.current_file = None
        self.listbox_tag = None
        self._autosave_job = None
        self.backup_dir = None
        self.backed_up = set()

        # Tag-variant analysis state
        self.analysis_active = False
        self.variant_groups = []
        self.variant_by_tag = {}
        self.variant_typo_map = {}
        self.long_tags = set()

        # Extension filter setting
        self.selected_extension = tk.StringVar(value="All Supported Types")

        # Tracks which matcher box last received focus ('source' vs 'target')
        self.active_matcher_target = "source"

        self.joining_words = load_joining_words(CFG_FILENAME)
        self.preview_enabled = tk.BooleanVar(value=True)
        self.tools_win = None
        self.refresh_categories()

        self.build_ui()
        self.start_audio_loop()

    def configure_dark_theme(self):
        self.style = ttk.Style()
        self.style.theme_use("clam")

        self.style.configure(".", background=self.bg_dark, foreground=self.fg_light, font=("Segoe UI", 10))
        self.style.configure("TFrame", background=self.bg_dark)
        self.style.configure("TLabelframe", background=self.card_bg, foreground=self.fg_light, borderwidth=1)
        self.style.configure("TLabelframe.Label", background=self.card_bg, foreground=self.accent, font=("Segoe UI", 10, "bold"))
        self.style.configure("TButton", background="#333333", foreground=self.fg_light, borderwidth=1)
        self.style.map("TButton", background=[("active", self.accent)], foreground=[("active", "#ffffff")])
        self.style.configure("Accent.TButton", background=self.accent, foreground="#ffffff")
        self.style.map("Accent.TButton", background=[("active", "#005999")])
        self.style.configure("TLabel", background=self.card_bg, foreground=self.fg_light)
        for _name in ("TCheckbutton", "TRadiobutton"):
            self.style.configure(_name, background=self.bg_dark, foreground=self.fg_light)
            self.style.map(_name, background=[("active", self.bg_dark)], foreground=[("active", "#ffffff")])

        self.style.configure("TCombobox", fieldbackground=self.entry_bg, background="#333333", foreground=self.entry_fg)
        self.style.map("TCombobox", fieldbackground=[("readonly", self.entry_bg)], selectbackground=[("readonly", self.accent)])

        self.style.configure(
            "Treeview",
            background=self.entry_bg,
            foreground=self.entry_fg,
            fieldbackground=self.entry_bg,
            rowheight=24,
            font=("Segoe UI", 9)
        )
        self.style.configure(
            "Treeview.Heading",
            background="#333333",
            foreground=self.fg_light,
            font=("Segoe UI", 9, "bold")
        )
        self.style.map("Treeview", background=[("selected", self.accent)], foreground=[("selected", "#ffffff")])

        # Custom Horizontal Scale (Scrubber) styling
        self.style.configure("Horizontal.TScale", background=self.card_bg, troughcolor="#333333")

    def build_ui(self):
        # Top Toolbar
        top_frame = ttk.Frame(self.root, padding=10)
        top_frame.pack(fill=tk.X)

        ttk.Button(top_frame, text="📁 Select Folder", command=self.select_folder, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        ttk.Button(top_frame, text="🔄 Reload Captions", command=self.reload_dataset).pack(side=tk.LEFT, padx=5)
        ttk.Button(top_frame, text="❓ Tag Manager Guide", command=self.show_user_guide).pack(side=tk.LEFT, padx=5)
        ttk.Button(top_frame, text="🧰 Tag Health & Tools", command=self.open_tools_window).pack(side=tk.LEFT, padx=5)
        ttk.Button(top_frame, text="⏪ Restore From Backup", command=self.restore_from_backup).pack(side=tk.LEFT, padx=5)
        
        self.lbl_folder = tk.Label(top_frame, text="No folder selected", font=("Segoe UI", 10, "italic"), bg=self.bg_dark, fg="#a0a0a0")
        self.lbl_folder.pack(side=tk.LEFT, padx=15)

        # Tag-variant info box
        issue_frame = tk.Frame(top_frame, bg=self.card_bg, highlightthickness=1, highlightbackground="#444444")
        issue_frame.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))
        self.txt_issue = tk.Text(
            issue_frame, height=5, wrap=tk.WORD, bg=self.card_bg, fg=self.fg_light,
            font=("Segoe UI", 9), bd=0, highlightthickness=0, padx=8, pady=4,
            cursor="arrow", state=tk.DISABLED
        )
        self.txt_issue.pack(fill=tk.BOTH, expand=True)
        self.txt_issue.tag_configure("head", font=("Segoe UI", 9, "bold"))
        self.txt_issue.tag_configure("warn", foreground="#ffd54f")
        self.txt_issue.tag_configure("ok", foreground="#81c784")
        self.txt_issue.tag_configure("dim", foreground="#a0a0a0")
        self.txt_issue.tag_configure("body", foreground=self.fg_light)
        self.set_issue(self.ISSUE_HINT)

        # Status bar
        status_bar = tk.Frame(self.root, bg=self.bg_dark)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(0, 6))
        self.lbl_backup = tk.Label(status_bar, text="", font=("Segoe UI", 9), bg=self.bg_dark, fg="#81c784")
        self.lbl_backup.pack(side=tk.LEFT)
        self.lbl_status = tk.Label(status_bar, text="", font=("Segoe UI", 9), bg=self.bg_dark, fg="#a0a0a0")
        self.lbl_status.pack(side=tk.RIGHT)

        # Main Split Layout
        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        # Left Column: Tag Index & Quick Actions
        left_frame = ttk.LabelFrame(paned, text=" Aggregated Tag Index ", padding=10)
        paned.add(left_frame, weight=1)

        self.tag_listbox = tk.Listbox(
            left_frame,
            selectmode=tk.EXTENDED,
            bg=self.entry_bg,
            fg=self.entry_fg,
            selectbackground=self.accent,
            selectforeground="#ffffff",
            font=("Consolas", 10),
            bd=0,
            exportselection=False,
            highlightthickness=1,
            highlightbackground="#444444"
        )
        self.tag_listbox.pack(fill=tk.BOTH, expand=True, pady=(0, 5))
        self.tag_listbox.bind("<<ListboxSelect>>", self.on_tag_select)

        analysis_row = ttk.Frame(left_frame)
        analysis_row.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(analysis_row, text="🔍 Analyse Tag Variants", command=self.run_variant_analysis, style="Accent.TButton").pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(analysis_row, text="Clear Highlights", command=self.clear_variant_highlights).pack(side=tk.LEFT, padx=(5, 0))

        merge_row = ttk.Frame(left_frame)
        merge_row.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(merge_row, text="🔗 Merge Variant Group (none selected = all)", command=self.merge_variant_group).pack(fill=tk.X)

        ttk.Button(left_frame, text="❌ Delete Selected Tag(s) Across Sidecars", command=self.delete_selected_tag, style="TButton").pack(fill=tk.X, pady=(5, 0))

        # Middle Column: Player, Tools, Editor
        right_frame = ttk.Frame(paned, padding=5)
        paned.add(right_frame, weight=2)

        # AUDIO PLAYER CONTAINER
        player_frame = ttk.LabelFrame(right_frame, text=" Integrated Audio Player ", padding=10)
        player_frame.pack(fill=tk.X, pady=(0, 10))

        player_top = ttk.Frame(player_frame)
        player_top.pack(fill=tk.X)

        self.btn_play = ttk.Button(player_top, text="▶ Play", command=self.toggle_play_pause, width=8)
        self.btn_play.pack(side=tk.LEFT, padx=(0, 8))

        self.lbl_audio_name = tk.Label(player_top, text="No audio track linked", font=("Segoe UI", 9, "bold"), bg=self.card_bg, fg="#90caf9", anchor="w")
        self.lbl_audio_name.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_audio_time = tk.Label(player_top, text="0:00 / 0:00", font=("Consolas", 10), bg=self.card_bg, fg=self.fg_light)
        self.lbl_audio_time.pack(side=tk.RIGHT, padx=(8, 0))

        # Audio Scrubber Drag Bar
        scrub_frame = ttk.Frame(player_frame)
        scrub_frame.pack(fill=tk.X, pady=(6, 0))

        self.scrubber = ttk.Scale(scrub_frame, from_=0, to=100, orient=tk.HORIZONTAL, command=self.on_scrubber_slide)
        self.scrubber.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.scrubber.bind("<ButtonPress-1>", self.on_scrubber_press)
        self.scrubber.bind("<ButtonRelease-1>", self.on_scrubber_release)

        # Volume control
        vol_frame = ttk.Frame(scrub_frame)
        vol_frame.pack(side=tk.RIGHT, padx=(10, 0))
        ttk.Label(vol_frame, text="🔊", font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(0, 2))
        self.vol_scale = tk.Scale(
            vol_frame, 
            from_=0, 
            to=100, 
            orient=tk.HORIZONTAL, 
            command=self.on_volume_slide,
            length=150,  # Length of the track in pixels
            width=15,    # Thickness of the slider bar in pixels
            showvalue=False,
            bg=self.card_bg, fg=self.fg_light, troughcolor="#141414",
            highlightthickness=0, bd=0, activebackground=self.accent
        )
        self.vol_scale.set(80)
        self.vol_scale.pack(side=tk.LEFT)

        if not AUDIO_SUPPORTED:
            self.lbl_audio_name.config(text="Pygame not installed: run 'pip install pygame' to enable audio playback", fg="#ef9a9a")
            self.btn_play.config(state=tk.DISABLED)

        # Section 1: Batch Auto-Fix Tools
        fix_frame = ttk.LabelFrame(right_frame, text=" Automated Fault Cleaners ", padding=10)
        fix_frame.pack(fill=tk.X, pady=(0, 10))

        btn_grid = ttk.Frame(fix_frame)
        btn_grid.pack(fill=tk.X)

        ttk.Button(btn_grid, text="Fix Multi-Spaces & Tabs", command=self.fix_multispaces).grid(row=0, column=0, padx=4, pady=3, sticky="ew")
        ttk.Button(btn_grid, text="Strip Quotes", command=self.fix_quotes).grid(row=0, column=1, padx=4, pady=3, sticky="ew")
        ttk.Button(btn_grid, text="Deduplicate Tags in Files", command=self.fix_duplicates).grid(row=0, column=2, padx=4, pady=3, sticky="ew")
        ttk.Button(btn_grid, text="Auto-Standardize Hyphens/Spaces", command=self.fix_hyphens_spaces).grid(row=1, column=0, padx=4, pady=3, sticky="ew")
        ttk.Button(btn_grid, text="Auto-Standardize Plurals", command=self.fix_plurals).grid(row=1, column=1, padx=4, pady=3, sticky="ew")
        ttk.Button(btn_grid, text="✂️ Split Joining Phrases (CFG)", command=self.fix_joining_words).grid(row=1, column=2, padx=4, pady=3, sticky="ew")
        ttk.Button(btn_grid, text="🔤 Lowercase All Tags", command=self.lowercase_all_tags).grid(row=2, column=0, columnspan=3, padx=4, pady=3, sticky="ew")
        ttk.Checkbutton(btn_grid, text="Preview changes before applying batch fixes", variable=self.preview_enabled).grid(row=3, column=0, columnspan=3, padx=4, pady=(4, 0), sticky="w")

        btn_grid.columnconfigure(0, weight=1)
        btn_grid.columnconfigure(1, weight=1)
        btn_grid.columnconfigure(2, weight=1)

        # Section 2: Tag Matcher & Sub-Word Tools
        sync_frame = ttk.LabelFrame(right_frame, text=" Tag Matcher & Sub-Word Tools ", padding=10)
        sync_frame.pack(fill=tk.X, pady=(0, 10))

        sync_grid = ttk.Frame(sync_frame)
        sync_grid.pack(fill=tk.X)

        ttk.Label(sync_grid, text="Replace Tag:").grid(row=0, column=0, sticky="w", padx=2)
        self.txt_source_tag = tk.Entry(sync_grid, bg=self.entry_bg, fg=self.entry_fg, insertbackground="#ffffff", bd=1, relief=tk.SOLID, font=("Segoe UI", 10))
        self.txt_source_tag.grid(row=0, column=1, sticky="ew", padx=5)
        self.txt_source_tag.bind("<FocusIn>", lambda e: self.set_active_matcher_target("source"))

        ttk.Label(sync_grid, text="With Tag:").grid(row=0, column=2, sticky="w", padx=2)
        self.txt_target_tag = tk.Entry(sync_grid, bg=self.entry_bg, fg=self.entry_fg, insertbackground="#ffffff", bd=1, relief=tk.SOLID, font=("Segoe UI", 10))
        self.txt_target_tag.grid(row=0, column=3, sticky="ew", padx=5)
        self.txt_target_tag.bind("<FocusIn>", lambda e: self.set_active_matcher_target("target"))

        ttk.Button(sync_grid, text="Sync Replace", command=self.replace_tag_dataset, style="Accent.TButton").grid(row=0, column=4, padx=5)

        ttk.Label(sync_grid, text="Strip Word:").grid(row=1, column=0, sticky="w", padx=2, pady=(6, 0))
        self.txt_subword = tk.Entry(sync_grid, bg=self.entry_bg, fg=self.entry_fg, insertbackground="#ffffff", bd=1, relief=tk.SOLID, font=("Segoe UI", 10))
        self.txt_subword.grid(row=1, column=1, columnspan=3, sticky="ew", padx=5, pady=(6, 0))

        ttk.Button(sync_grid, text="Remove Word From Tags", command=self.strip_subword_dataset).grid(row=1, column=4, padx=5, pady=(6, 0))

        ttk.Label(sync_grid, text="Change Word:").grid(row=2, column=0, sticky="w", padx=2, pady=(6, 0))
        self.txt_word_old = tk.Entry(sync_grid, bg=self.entry_bg, fg=self.entry_fg, insertbackground="#ffffff", bd=1, relief=tk.SOLID, font=("Segoe UI", 10))
        self.txt_word_old.grid(row=2, column=1, sticky="ew", padx=5, pady=(6, 0))

        ttk.Label(sync_grid, text="To Word:").grid(row=2, column=2, sticky="w", padx=2, pady=(6, 0))
        self.txt_word_new = tk.Entry(sync_grid, bg=self.entry_bg, fg=self.entry_fg, insertbackground="#ffffff", bd=1, relief=tk.SOLID, font=("Segoe UI", 10))
        self.txt_word_new.grid(row=2, column=3, sticky="ew", padx=5, pady=(6, 0))

        ttk.Button(sync_grid, text="Change Word In Tags", command=self.replace_word_dataset, style="Accent.TButton").grid(row=2, column=4, padx=5, pady=(6, 0))

        # Activation Tag feature added below
        ttk.Label(sync_grid, text="Activation Tag:").grid(row=3, column=0, sticky="w", padx=2, pady=(6, 0))
        self.txt_activation_tag = tk.Entry(sync_grid, bg=self.entry_bg, fg=self.entry_fg, insertbackground="#ffffff", bd=1, relief=tk.SOLID, font=("Segoe UI", 10))
        self.txt_activation_tag.grid(row=3, column=1, columnspan=3, sticky="ew", padx=5, pady=(6, 0))

        ttk.Button(sync_grid, text="Prepend Activation Tag", command=self.add_activation_tag_dataset, style="Accent.TButton").grid(row=3, column=4, padx=5, pady=(6, 0))

        sync_grid.columnconfigure(1, weight=1)
        sync_grid.columnconfigure(3, weight=1)

        # Section 3: File Selection & Raw Caption Editor
        editor_frame = ttk.LabelFrame(right_frame, text=" Individual File Editor ", padding=10)
        editor_frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(editor_frame, text="Files Containing Selected Tag:").pack(anchor="w")
        
        self.file_listbox = tk.Listbox(
            editor_frame,
            height=3,
            bg=self.entry_bg,
            fg=self.entry_fg,
            selectbackground=self.accent,
            selectforeground="#ffffff",
            font=("Consolas", 10),
            bd=0,
            exportselection=False,
            highlightthickness=1,
            highlightbackground="#444444"
        )
        self.file_listbox.pack(fill=tk.X, pady=5)
        self.file_listbox.bind("<<ListboxSelect>>", self.on_file_select)

        ttk.Label(editor_frame, text="Raw File Captions (auto-saved as you edit):").pack(anchor="w", pady=(5, 0))
        
        self.txt_editor = tk.Text(
            editor_frame,
            wrap=tk.WORD,
            bg="#141414",
            fg="#64b5f6",
            insertbackground="#ffffff",
            font=("Consolas", 11),
            bd=1,
            relief=tk.SOLID,
            highlightthickness=0,
            padx=8,
            pady=8,
            height=4
        )
        self.txt_editor.pack(fill=tk.BOTH, expand=True, pady=5)
        self.txt_editor.bind("<<Modified>>", self.on_editor_modified)

        # Parsed File Tags Display Box
        ttk.Label(editor_frame, text="Parsed File Tags:").pack(anchor="w", pady=(5, 0))

        self.txt_tags_display = tk.Text(
            editor_frame,
            wrap=tk.WORD,
            bg="#141414",
            fg="#81c784",
            insertbackground="#ffffff",
            font=("Consolas", 10),
            bd=1,
            relief=tk.SOLID,
            highlightthickness=0,
            padx=8,
            pady=8,
            height=3
        )
        self.txt_tags_display.pack(fill=tk.BOTH, expand=True, pady=5)

        btn_bar = ttk.Frame(editor_frame)
        btn_bar.pack(fill=tk.X, pady=(5, 0))

        ttk.Button(btn_bar, text="💾 Save Current File", command=self.save_current_file, style="Accent.TButton").pack(side=tk.RIGHT, padx=5)

        # Rightmost Column: Dataset File Navigation Panel
        dataset_panel = ttk.LabelFrame(paned, text=" Dataset Files ", padding=10)
        paned.add(dataset_panel, weight=1)

        filter_frame = ttk.Frame(dataset_panel)
        filter_frame.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(filter_frame, text="File Type:").pack(side=tk.LEFT, padx=(0, 5))

        ext_options = [
            "All Supported Types",
            ".yue2.txt / .yue.txt",
            ".txt",
            ".mm3.txt",
            ".caption.json",
            ".lyrics.txt"
        ]
        self.cmb_ext_filter = ttk.Combobox(
            filter_frame,
            textvariable=self.selected_extension,
            values=ext_options,
            state="readonly",
            font=("Segoe UI", 9)
        )
        self.cmb_ext_filter.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.cmb_ext_filter.bind("<<ComboboxSelected>>", lambda e: self.refresh_all(update_editor=False))

        singer_row = ttk.Frame(dataset_panel)
        singer_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        ttk.Button(singer_row, text="🎤 Singer Tag For Selection…", command=self.open_singer_dialog, style="Accent.TButton").pack(fill=tk.X)
        tk.Label(singer_row, text="Ctrl/Shift-click or Ctrl+A to multi-select", bg=self.card_bg, fg="#a0a0a0", font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))

        tree_container = ttk.Frame(dataset_panel)
        tree_container.pack(fill=tk.BOTH, expand=True)

        columns = ("filename", "total_tags", "unique_tags")
        self.tree_dataset_files = ttk.Treeview(tree_container, columns=columns, show="headings", selectmode="extended")

        self.tree_dataset_files.heading("filename", text="File Name")
        self.tree_dataset_files.heading("total_tags", text="Tags")
        self.tree_dataset_files.heading("unique_tags", text="Unique")

        self.tree_dataset_files.column("filename", width=140, anchor="w")
        self.tree_dataset_files.column("total_tags", width=50, anchor="center")
        self.tree_dataset_files.column("unique_tags", width=50, anchor="center")

        tree_scroll = ttk.Scrollbar(tree_container, orient="vertical", command=self.tree_dataset_files.yview)
        self.tree_dataset_files.configure(yscrollcommand=tree_scroll.set)

        self.tree_dataset_files.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree_dataset_files.bind("<<TreeviewSelect>>", self.on_dataset_file_single_click)
        self.tree_dataset_files.bind("<Double-1>", self.on_dataset_file_double_click)
        self.tree_dataset_files.bind("<Control-a>", lambda e: (self.tree_dataset_files.selection_set(self.tree_dataset_files.get_children()), "break")[1])

    # ------------------------------------------------------------------
    # Audio Player Logic
    # ------------------------------------------------------------------
    def find_linked_audio(self, sidecar_filename: str) -> str:
        """Looks for an audio file (.flac, .mp3, .wav) with matching base name in same directory."""
        if not sidecar_filename or not self.folder_path:
            return None

        # Strip sidecar suffix to get base stem
        stem = sidecar_filename
        for ext in sorted(VALID_EXTS, key=len, reverse=True):
            if stem.lower().endswith(ext):
                stem = stem[:-len(ext)]
                break

        for ext in AUDIO_EXTS:
            candidate = os.path.join(self.folder_path, stem + ext)
            if os.path.exists(candidate):
                return candidate
            # Case-insensitive search backup
            for f in os.listdir(self.folder_path):
                if f.lower() == (stem + ext).lower():
                    return os.path.join(self.folder_path, f)
        return None

    def load_audio_for_sidecar(self, sidecar_filename: str):
        if not AUDIO_SUPPORTED:
            return

        audio_path = self.find_linked_audio(sidecar_filename)
        
        # Stop current audio
        pygame.mixer.music.stop()
        self.is_playing = False
        self.btn_play.config(text="▶ Play")
        self.playback_offset = 0.0

        if not audio_path:
            self.current_audio_file = None
            self.audio_length = 0.0
            self.lbl_audio_name.config(text="No matching audio file (.mp3, .flac, .wav)", fg="#a0a0a0")
            self.lbl_audio_time.config(text="0:00 / 0:00")
            self.scrubber.config(value=0, to=100, state=tk.DISABLED)
            return

        try:
            self.current_audio_file = audio_path
            sound = pygame.mixer.Sound(audio_path)
            self.audio_length = sound.get_length()
            
            pygame.mixer.music.load(audio_path)
            pygame.mixer.music.set_volume(self.vol_scale.get() / 100.0)

            display_name = os.path.basename(audio_path)
            self.lbl_audio_name.config(text=f"🎵 {display_name}", fg="#90caf9")
            self.lbl_audio_time.config(text=f"0:00 / {format_time(self.audio_length)}")
            self.scrubber.config(value=0, to=self.audio_length, state=tk.NORMAL)
        except Exception as e:
            self.current_audio_file = None
            self.lbl_audio_name.config(text=f"Error loading audio: {e}", fg="#ef9a9a")
            self.scrubber.config(value=0, state=tk.DISABLED)

    def toggle_play_pause(self):
        if not AUDIO_SUPPORTED or not self.current_audio_file:
            return

        if self.is_playing:
            pygame.mixer.music.pause()
            self.is_playing = False
            self.btn_play.config(text="▶ Play")
        else:
            if pygame.mixer.music.get_pos() == -1 or not pygame.mixer.music.get_busy():
                pygame.mixer.music.play(start=self.playback_offset)
            else:
                pygame.mixer.music.unpause()
            self.is_playing = True
            self.btn_play.config(text="⏸ Pause")

    def seek_audio(self, target_time: float):
        if not AUDIO_SUPPORTED or not self.current_audio_file:
            return

        self.playback_offset = max(0.0, min(target_time, self.audio_length))
        if self.is_playing:
            pygame.mixer.music.play(start=self.playback_offset)
        else:
            pygame.mixer.music.play(start=self.playback_offset)
            pygame.mixer.music.pause()

        self.lbl_audio_time.config(text=f"{format_time(self.playback_offset)} / {format_time(self.audio_length)}")

    def on_scrubber_press(self, event):
        self.is_dragging_scrubber = True

    def on_scrubber_release(self, event):
        self.is_dragging_scrubber = False
        val = self.scrubber.get()
        self.seek_audio(val)

    def on_scrubber_slide(self, val):
        if self.is_dragging_scrubber and self.audio_length > 0:
            current = float(val)
            self.lbl_audio_time.config(text=f"{format_time(current)} / {format_time(self.audio_length)}")

    def on_volume_slide(self, val):
        if AUDIO_SUPPORTED:
            pygame.mixer.music.set_volume(float(val) / 100.0)

    def start_audio_loop(self):
        """Polls current audio position to smoothly update the scrubber bar."""
        if AUDIO_SUPPORTED and self.is_playing and not self.is_dragging_scrubber and self.current_audio_file:
            pos_ms = pygame.mixer.music.get_pos()
            if pos_ms >= 0:
                current_sec = self.playback_offset + (pos_ms / 1000.0)
                if current_sec <= self.audio_length:
                    self.scrubber.config(value=current_sec)
                    self.lbl_audio_time.config(text=f"{format_time(current_sec)} / {format_time(self.audio_length)}")
                else:
                    self.is_playing = False
                    self.btn_play.config(text="▶ Play")
                    self.scrubber.config(value=0)
            else:
                self.is_playing = False
                self.btn_play.config(text="▶ Play")

        self.root.after(100, self.start_audio_loop)

    def show_user_guide(self):
        guide_win = tk.Toplevel(self.root)
        guide_win.title("Tag Manager & Dataset Editor - User Guide")
        guide_win.geometry("750x600")
        guide_win.configure(bg=self.bg_dark)

        guide_text = tk.Text(
            guide_win, wrap=tk.WORD, bg=self.entry_bg, fg=self.fg_light,
            font=("Segoe UI", 10), padx=15, pady=15, bd=0
        )
        scroll = ttk.Scrollbar(guide_win, orient="vertical", command=guide_text.yview)
        guide_text.configure(yscrollcommand=scroll.set)

        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        guide_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        content = """===================================================================
               YU E2 CAPTION TAG MANAGER - USER GUIDE
===================================================================

1. TOP TOOLBAR
-------------------------------------------------------------------
• 📁 Select Folder: Load sidecars from a dataset directory. An automatic backup copy is created.
• 🔄 Reload Captions: Refresh all dataset tags and files from disk.
• ❓ Tag Manager Guide: Opens this operational reference guide.

2. INTEGRATED AUDIO PLAYER
-------------------------------------------------------------------
• Auto-Linking: Selecting a sidecar file automatically links it to a matching .flac, .mp3, or .wav file in the same directory.
• Play / Pause: Toggle playback using the ▶ Play / ⏸ Pause button.
• Timeline Scrubber: Click or drag the horizontal slider bar to seek through the audio track.
• Volume Bar: Adjust output volume with the volume slider on the right.

3. AGGREGATED TAG INDEX (LEFT PANEL)
-------------------------------------------------------------------
• Tag Selection:
  - Single Click: populates 'Replace Tag' in Matcher tools and displays matching sidecars.
  - Second Click (Target active): populates 'With Tag' field.
  - Multi-Select (Ctrl+Click / Shift+Click): select multiple tags to batch delete.
• 🔍 Analyse Tag Variants: Identifies look-alike tags (typos, plurals, spacing differences) in matched colors.
  It also flags tags longer than 3 words in ORANGE (change MAX_TAG_WORDS in the script to alter the limit).
  Click a flagged tag to see why it was flagged.
• ❌ Delete Selected Tag(s): Permanently removes selected tags across all files.

4. AUTOMATED FAULT CLEANERS (MIDDLE PANEL)
-------------------------------------------------------------------
• Fix Multi-Spaces & Tabs / Strip Quotes / Deduplicate Tags.
• Auto-Standardize Hyphens/Spaces & Plurals.
• ✂️ Split Joining Phrases (CFG): Strips filler words configured in joining_words.cfg.
• 🔤 Lowercase All Tags: Converts all tag text across active filter sidecars into lowercase.

4b. TAG MATCHER & SUB-WORD TOOLS (MIDDLE PANEL)
-------------------------------------------------------------------
• Sync Replace: Replaces one whole tag with another across all sidecars.
• Remove Word From Tags: Deletes a whole word from inside every tag that contains it.
• Change Word In Tags: Swaps one word (or phrase) for another inside every tag, whatever the other
  words are (e.g. 'female' -> 'male' turns 'female vocal' into 'male vocal' and 'female choir' into
  'male choir'). Whole words only, so changing 'male' never touches 'female'. Shows a preview first.
  If a changed tag now duplicates another tag in the same file, the duplicate is dropped.
• Prepend Activation Tag: Type an activation tag and click to prepend it to the front of every track's caption across the dataset (automatically prevents duplicates if it's already present).

5. INDIVIDUAL FILE EDITOR (MIDDLE PANEL)
-------------------------------------------------------------------
• Raw File Captions: Directly edit file contents (auto-saves as you edit).
• Parsed File Tags: Shows clean parsed tags along with uniquely occurring tags marked with a star (★).

6. DATASET FILES PANEL (RIGHT PANEL)
-------------------------------------------------------------------
• Extension Filter: Filter file list by specific extension formats.
• Single Click: Loads file in editor and links its corresponding audio track.
• Double Click: Opens sidecar file in system's default text editor.
• Multi-select: Ctrl+click, Shift+click or Ctrl+A to select several files (used by the Singer Tag tool).
• 🎤 Singer Tag For Selection: see section 8.

7. TAG HEALTH & OPTIMISATION TOOLS (🧰 button in the top toolbar)
-------------------------------------------------------------------
Reports (read-only, double-click a row to jump to the file or tag):
• Conflicting Tags: files containing mutually exclusive tags. Rules live in conflicting_tags.cfg
  ('male vocal | female vocal'). Genuine duets may legitimately trip it.
• Rare / Near-Universal Tags: tags in only a few files, or in nearly every file. Rare + long tags are the first to cut.
• Tags-Per-File Outliers: files with far more or fewer tags than the average (2 standard deviations).
• Redundant Tags In A File: a tag whose words are all contained in another tag in the same caption.
• Format Check: stray punctuation, non-ASCII, digits-only, leading/trailing filler words, non-standard BPM/key tags.
Fixes (each shows a preview before anything is written):
• Apply Alias Map: rewrites whole tags using tag_aliases.cfg ('synthesizer => synth').
• Normalise BPM / Key Forms: '120bpm' / 'bpm 120' -> '120 bpm', 'key of A minor' -> 'a minor', 'f sharp minor' -> 'f# minor'.
• Sort Tags: Category Order: re-orders every caption using the categories in tag_categories.cfg
  (genre, singer, mood, vocals, instruments, tempo and key by default; unmatched tags go last). Check your trainer
  does not already shuffle tags, otherwise ordering has no effect.
• Sort Tags: Most-Used First: re-orders every caption by how many files use each tag.
Safety:
• ⏪ Restore From Backup (also on the top toolbar): copies sidecars back from this session's _backup_ folder
  (or any _backup_ folder you pick). Your current versions are saved first in a _prerestore_ folder.
Other additions:
• 🔗 Merge Variant Group (left panel, after Analyse Tag Variants): rewrites every tag in the selected
  tag's look-alike group to the most-used form. With nothing selected it offers to merge ALL groups.
• 'Preview changes before applying batch fixes' (Automated Fault Cleaners): untick to skip the preview.
• Split Joining Phrases now skips phrases listed in protected_phrases.cfg ('drum and bass', 'rock and roll', ...).

8. SINGER TAGS (🎤 button under the Dataset Files list)
-------------------------------------------------------------------
1. Select the tracks by the same singer in the Dataset Files list (Ctrl+click, Shift+click, Ctrl+A).
2. Press 🎤 Singer Tag For Selection, choose or type the tag ('singer a').
3. Choose where it goes. 'After the leading run of genre tags' works whether a file has one, two or five genre tags:
   it looks for genre words (the [genre] list in tag_categories.cfg - edit it to suit your tags) from the start of the
   caption and inserts the tag right after the last one. Other modes: after the last genre tag anywhere, after the first
   N tags, at the start, at the end.
4. The table shows every file's result with the new tag marked »like this«. Files where no genre tag was found are
   flagged ⚠ and use the fallback (start/end). Double-click any row to set that file's position by hand.
5. Apply. Use Action = Remove to take a singer tag off again. Tick 'Replace any existing singer x tag' when switching a
   file from one singer to another; leave it off if a file can be a duet with two singer tags.
.lyrics.txt files are always skipped.
"""
        guide_text.insert("1.0", content)
        guide_text.config(state=tk.DISABLED)

    def set_active_matcher_target(self, target: str):
        self.active_matcher_target = target

    def set_status(self, text: str):
        self.lbl_status.config(text=text)

    def on_close(self):
        if AUDIO_SUPPORTED:
            pygame.mixer.music.stop()
            pygame.mixer.quit()
        self.flush_editor(silent=True)
        self.root.destroy()

    def is_file_matching_filter(self, filename: str) -> bool:
        sel = self.selected_extension.get()
        fn = filename.lower()

        if sel == "All Supported Types":
            return any(fn.endswith(ext) for ext in [".yue2.txt", ".yue.txt", ".txt", ".mm3.txt", ".caption.json", ".lyrics.txt"])
        elif sel == ".yue2.txt / .yue.txt":
            return fn.endswith(".yue2.txt") or fn.endswith(".yue.txt")
        elif sel == ".txt":
            return fn.endswith(".txt") and not any(fn.endswith(x) for x in [".yue2.txt", ".yue.txt", ".mm3.txt", ".lyrics.txt"])
        elif sel == ".mm3.txt":
            return fn.endswith(".mm3.txt")
        elif sel == ".caption.json":
            return fn.endswith(".caption.json") or fn.endswith(".json")
        elif sel == ".lyrics.txt":
            return fn.endswith(".lyrics.txt")

        return True

    def parse_tags_from_content(self, filename: str, content: str) -> list:
        if filename.lower().endswith(".json"):
            try:
                data = json.loads(content)
                if isinstance(data, dict):
                    tags = data.get("tags", data.get("caption", ""))
                    if isinstance(tags, list):
                        return [sanitize_tag(t) for t in tags if sanitize_tag(t)]
                    elif isinstance(tags, str):
                        return [sanitize_tag(t) for t in tags.split(",") if sanitize_tag(t)]
                elif isinstance(data, list):
                    return [sanitize_tag(str(t)) for t in data if sanitize_tag(str(t))]
            except Exception:
                pass

        lines = content.splitlines()
        for line in lines:
            if line.strip().lower().startswith("caption:"):
                raw_caption = line.split(":", 1)[1]
                return [sanitize_tag(t) for t in raw_caption.split(",") if sanitize_tag(t)]

        return [sanitize_tag(t) for t in content.split(",") if sanitize_tag(t)]

    @staticmethod
    def tag_key(tag: str) -> str:
        return sanitize_tag(tag).lower()

    def compute_dataset_stats(self):
        parsed = {}
        doc_freq = Counter()
        for file, content in self.file_contents.items():
            if self.is_file_matching_filter(file):
                tags = self.parse_tags_from_content(file, content)
                keys = [self.tag_key(t) for t in tags]
                parsed[file] = (tags, keys)
                doc_freq.update(set(keys))
        return parsed, doc_freq

    def file_stats(self, filename: str, parsed: dict, doc_freq: Counter):
        if filename in parsed:
            tags, keys = parsed[filename]
            own = 1
        else:
            tags = self.parse_tags_from_content(filename, self.file_contents.get(filename, ""))
            keys = [self.tag_key(t) for t in tags]
            own = 0
        unique_keys = {k for k in set(keys) if doc_freq[k] - own <= 0}
        return tags, len(tags), unique_keys

    def select_folder(self):
        self.flush_editor(silent=True)

        selected = filedialog.askdirectory(title="Select Dataset Folder")
        if not selected:
            return

        self.folder_path = os.path.normpath(selected)
        self.folder_name = os.path.basename(self.folder_path)
        self.report_filepath = os.path.join(self.folder_path, f"{self.folder_name}.captions.txt")
        self.lbl_folder.config(text=f"Folder: {self.folder_name}")

        self.backup_dir = None
        self.backed_up = set()
        self.current_file = None
        self.listbox_tag = None
        self.file_listbox.delete(0, tk.END)
        self.lbl_backup.config(text="")
        self.set_status("")

        self.load_dataset()

    def scan_sidecars(self) -> dict:
        found = {}
        report = os.path.normcase(self.report_filepath)
        try:
            with os.scandir(self.folder_path) as entries:
                for entry in entries:
                    if not entry.is_file():
                        continue
                    if not entry.name.lower().endswith(VALID_EXTS):
                        continue
                    if os.path.normcase(entry.path) == report:
                        continue
                    found[entry.name] = entry.path
        except OSError as e:
            messagebox.showerror("Error", f"Failed to read folder: {e}")
        return found

    def ensure_backup(self, files: dict):
        todo = {n: p for n, p in files.items() if n not in self.backed_up}
        if not todo:
            return True, None

        try:
            if self.backup_dir is None:
                stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                base = os.path.join(self.folder_path, f"_backup_{stamp}")
                candidate, n = base, 1
                while os.path.exists(candidate):
                    n += 1
                    candidate = f"{base}_{n}"
                os.makedirs(candidate)
                self.backup_dir = candidate

            for name, path in todo.items():
                shutil.copy2(path, os.path.join(self.backup_dir, name))
                self.backed_up.add(name)
        except Exception as e:
            return False, str(e)

        self.lbl_backup.config(text=f"Backup: {len(self.backed_up)} files → {os.path.basename(self.backup_dir)}")
        return True, None

    def load_dataset(self):
        if not self.folder_path:
            return

        found = self.scan_sidecars()

        ok, err = self.ensure_backup(found)
        if not ok:
            if not messagebox.askyesno(
                "Backup Failed",
                f"Could not back up the sidecar files:\n\n{err}\n\nContinue WITHOUT a backup?"
            ):
                self.file_map.clear()
                self.file_contents.clear()
                self.current_file = None
                self.refresh_all(update_editor=True)
                return

        self.file_map.clear()
        self.file_contents.clear()

        for name, path in found.items():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self.file_contents[name] = f.read()
                self.file_map[name] = path
            except Exception as e:
                messagebox.showerror("Error", f"Failed to read file {name}: {e}")

        if self.current_file not in self.file_contents:
            self.current_file = None

        self.refresh_all(update_editor=True)
        self.set_status(f"Loaded {len(self.file_contents)} sidecar files (this folder only)")

    def reload_dataset(self):
        if not self.folder_path:
            return
        self.flush_editor(silent=True)
        self.load_dataset()
        messagebox.showinfo("Reloaded", "Reloaded dataset and captions from disk.")

    def write_sidecar(self, filename: str, content: str):
        path = self.file_map.get(filename)
        if not path:
            return "file is not part of the loaded dataset"
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            with open(path, "r", encoding="utf-8") as f:
                if f.read() != content:
                    return "verification failed (file on disk differs from what was written)"
        except Exception as e:
            return str(e)
        return None

    def commit_changes(self, changes: dict):
        written = 0
        failed = []
        for filename, content in changes.items():
            err = self.write_sidecar(filename, content)
            if err is None:
                self.file_contents[filename] = content
                written += 1
            else:
                failed.append(f"{filename}: {err}")
        return written, failed

    def finish_edit(self, title: str, message_fn, changes: dict, confirm: bool = True):
        if confirm and not self.confirm_changes(title, changes):
            return
        written, failed = self.commit_changes(changes)
        self.refresh_all(update_editor=True)

        message = message_fn(written)
        if failed:
            shown = "\n".join(failed[:10])
            more = f"\n...and {len(failed) - 10} more" if len(failed) > 10 else ""
            messagebox.showerror(title, f"{message}\n\nCOULD NOT WRITE {len(failed)} file(s):\n{shown}{more}")
        else:
            messagebox.showinfo(title, message)

    def begin_edit(self) -> bool:
        if self.flush_editor(silent=True):
            return True
        return messagebox.askyesno(
            "Unsaved Editor Changes",
            "The open file has edits that could not be saved (see status bar).\n\nContinue anyway and discard them?"
        )

    def collect_tag_changes(self, edit_fn) -> dict:
        changes = {}
        for file, content in self.file_contents.items():
            if self.is_file_matching_filter(file):
                tags = self.parse_tags_from_content(file, content)
                new_tags = edit_fn(file, tags)
                if new_tags is not None:
                    changes[file] = serialize_tags(file, content, new_tags)
        return changes

    def collect_raw_changes(self, fn) -> dict:
        changes = {}
        for file, content in self.file_contents.items():
            if self.is_file_matching_filter(file):
                if file.lower().endswith(".json"):
                    new_content = map_json_tags(content, fn)
                else:
                    new_content = fn(content)
                    if new_content == content:
                        new_content = None
                if new_content is not None:
                    changes[file] = new_content
        return changes

    def refresh_all(self, update_editor: bool = True):
        self.refresh_dataset_tree()
        self.refresh_current_file_view(update_editor=update_editor)
        self.refresh_file_listbox()

    def set_issue(self, header: str, lines=(), style: str = "dim"):
        box = self.txt_issue
        box.config(state=tk.NORMAL)
        box.delete("1.0", tk.END)
        box.insert("1.0", header, ("head", style))
        for line in lines:
            box.insert(tk.END, "\n" + line, ("body",))
        box.config(state=tk.DISABLED)

    def apply_variant_highlights(self):
        for idx in range(self.tag_listbox.size()):
            tag = self.tag_listbox.get(idx).rsplit(" (", 1)[0]
            if tag in self.long_tags:
                bg, fg = LONG_TAG_COLORS
                self.tag_listbox.itemconfig(idx, background=bg, foreground=fg)
                continue
            group_idx = self.variant_by_tag.get(tag)
            if group_idx is not None:
                bg, fg = VARIANT_COLORS[group_idx % len(VARIANT_COLORS)]
                self.tag_listbox.itemconfig(idx, background=bg, foreground=fg)

    def run_variant_analysis(self):
        if not self.file_contents:
            messagebox.showinfo("Analyse Tag Variants", "Select a folder first.")
            return

        self.analysis_active = True
        self.refresh_tag_index()

        groups = self.variant_groups
        long_tags = self.long_tags
        if not groups and not long_tags:
            self.set_issue(
                "✓ No look-alike tags found and no tags over "
                f"{MAX_TAG_WORDS} words",
                ["Every tag in the index looks distinct and short."],
                "ok"
            )
            return

        parts = []
        lines = []
        if groups:
            flagged = sum(len(g["members"]) for g in groups)
            parts.append(f"{len(groups)} groups of look-alike tags ({flagged} tags)")
            lines.append(
                f"Look-alikes: merging each group into one tag would remove {flagged - len(groups)} tags from the index. "
                "Same colour = same group (long tags show orange instead)."
            )
        if long_tags:
            parts.append(f"{len(long_tags)} tags over {MAX_TAG_WORDS} words")
            longest = max(long_tags, key=lambda t: (tag_word_count(t), t))
            shown = longest if len(longest) <= 60 else longest[:57] + "..."
            lines.append(
                f"Long tags (orange in the index): longest is {tag_word_count(longest)} words - '{shown}'."
            )
        lines.append("Click a highlighted tag to see exactly what is flagged.")
        self.set_issue("⚠ " + " and ".join(parts) + " found", lines, "warn")

    def clear_variant_highlights(self):
        self.analysis_active = False
        self.variant_groups = []
        self.variant_by_tag = {}
        self.long_tags = set()
        self.refresh_tag_index()
        for idx in range(self.tag_listbox.size()):
            self.tag_listbox.itemconfig(idx, background=self.entry_bg, foreground=self.entry_fg)
        self.set_issue(self.ISSUE_HINT)

    def find_joining_phrase(self, tag: str):
        """First joining phrase from the CFG list found inside the tag (longest phrases are tried first)."""
        for phrase in self.joining_words:
            if re.search(r"\b" + re.escape(phrase) + r"\b", tag, re.IGNORECASE):
                return phrase
        return None

    def show_variant_info(self, tag: str):
        if not self.analysis_active:
            return

        group_idx = self.variant_by_tag.get(tag)
        is_long = tag in self.long_tags
        if group_idx is None and not is_long:
            self.set_issue(f"✓ '{tag}' has no look-alike variants.", [], "ok")
            return

        long_lines = []
        if is_long:
            phrase = self.find_joining_phrase(tag)
            if phrase:
                long_lines.append(
                    f"• Long tag, contains the joining phrase '{phrase}': ✂️ Split Joining Phrases would break it into shorter tags."
                )
            else:
                long_lines.append("• Long tag: consider splitting it into separate short tags, or shortening it.")

        if group_idx is None:
            n = tag_word_count(tag)
            self.set_issue(f"⚠ '{tag}' is {n} words long (limit {MAX_TAG_WORDS}).", long_lines, "warn")
            return

        group = self.variant_groups[group_idx]
        counts = dict(group["members"])
        def nf(n):
            return f"{n} file" + ("" if n == 1 else "s")
        ref = group["reference"]
        others = [t for t, _ in group["members"] if t != tag]

        if tag == ref:
            header = f"⚠ '{tag}' ({nf(counts[tag])}) is the most-used form; {len(others)} look-alike variant(s):"
        else:
            header = (f"⚠ '{tag}' ({nf(counts[tag])}) has {len(others)} look-alike tag(s). "
                      f"Most used: '{ref}' ({nf(counts[ref])}).")

        shown = others if len(others) <= 3 else others[:2]
        lines = [f"• '{o}' ({nf(counts[o])}): {explain_difference(tag, o, self.variant_typo_map)}" for o in shown]
        if len(others) > 3:
            lines.append(f"• ...and {len(others) - 2} more in this group (same colour in the index)")
        if is_long:
            lines.insert(0, f"• This tag is also {tag_word_count(tag)} words long (limit {MAX_TAG_WORDS}); shown orange.")
            lines.extend(long_lines)
        self.set_issue(header, lines, "warn")

    def get_selected_tags(self) -> list:
        return [self.tag_listbox.get(i).rsplit(" (", 1)[0] for i in self.tag_listbox.curselection()]

    def refresh_tag_index(self):
        selected_tags = set(self.get_selected_tags())
        y_pos = self.tag_listbox.yview()[0]

        self.tag_listbox.delete(0, tk.END)
        tag_counts = Counter()

        for file, content in self.file_contents.items():
            if self.is_file_matching_filter(file):
                tags = self.parse_tags_from_content(file, content)
                for t in set(tags):
                    tag_counts[t] += 1

        sorted_tags = sorted(tag_counts.items(), key=lambda x: x[0].lower())
        for idx, (tag, count) in enumerate(sorted_tags):
            self.tag_listbox.insert(tk.END, f"{tag} ({count})")
            if tag in selected_tags:
                self.tag_listbox.selection_set(idx)
        self.tag_listbox.yview_moveto(y_pos)

        if self.analysis_active:
            self.variant_groups, self.variant_by_tag, self.variant_typo_map = analyze_tag_variants(dict(tag_counts))
            self.long_tags = find_long_tags(tag_counts)
            self.apply_variant_highlights()
            now_selected = self.get_selected_tags()
            if len(now_selected) == 1:
                self.show_variant_info(now_selected[0])

    def refresh_dataset_tree(self):
        self.refresh_tag_index()

        parsed, doc_freq = self.compute_dataset_stats()
        wanted = sorted(parsed.keys())
        rows = {}
        for fn in wanted:
            _, total, unique_keys = self.file_stats(fn, parsed, doc_freq)
            rows[fn] = (fn, total, len(unique_keys))

        tree = self.tree_dataset_files
        existing = list(tree.get_children())

        if existing == wanted:
            for fn in wanted:
                tree.item(fn, values=rows[fn])
        else:
            selected = tree.selection()
            y_pos = tree.yview()[0]
            tree.delete(*existing)
            for fn in wanted:
                tree.insert("", "end", iid=fn, values=rows[fn])
            keep = [s for s in selected if tree.exists(s)]
            if keep:
                tree.selection_set(keep)
            tree.yview_moveto(y_pos)

    def refresh_file_listbox(self):
        self.file_listbox.delete(0, tk.END)
        if not self.listbox_tag:
            return
        for file in sorted(self.file_contents):
            if self.is_file_matching_filter(file):
                if self.listbox_tag in self.parse_tags_from_content(file, self.file_contents[file]):
                    self.file_listbox.insert(tk.END, file)
                    if file == self.current_file:
                        self.file_listbox.selection_set(tk.END)

    def set_editor_text(self, content: str):
        self.txt_editor.delete("1.0", tk.END)
        self.txt_editor.insert("1.0", content)
        self.txt_editor.edit_modified(False)

    def render_parsed_display(self, filename: str):
        parsed, doc_freq = self.compute_dataset_stats()
        tags, total, unique_keys = self.file_stats(filename, parsed, doc_freq)

        lines = []
        for idx, tag in enumerate(tags):
            mark = "  ★" if self.tag_key(tag) in unique_keys else ""
            lines.append(f"{idx + 1}. {tag}{mark}")

        display_text = (
            f"File: {filename}\n"
            f"Total Tags: {total} | Unique Tags: {len(unique_keys)}  (★ = found in no other sidecar)\n"
            f"{'=' * 50}\n"
            + "\n".join(lines)
        )
        y_pos = self.txt_tags_display.yview()[0]
        self.txt_tags_display.delete("1.0", tk.END)
        self.txt_tags_display.insert("1.0", display_text)
        self.txt_tags_display.yview_moveto(y_pos)

    def refresh_current_file_view(self, update_editor: bool = True):
        fn = self.current_file
        if not fn or fn not in self.file_contents:
            self.current_file = None
            if update_editor:
                self.set_editor_text("")
            self.txt_tags_display.delete("1.0", tk.END)
            return

        if update_editor:
            self.set_editor_text(self.file_contents[fn])
        self.render_parsed_display(fn)

    def show_file(self, filename: str):
        if filename == self.current_file or filename not in self.file_contents:
            return

        if not self.flush_editor(silent=True):
            if not messagebox.askyesno(
                "Unsaved Editor Changes",
                "The open file has edits that could not be saved (see status bar).\n\nDiscard them and switch files?"
            ):
                self.sync_tree_selection(self.current_file)
                return

        self.current_file = filename
        self.refresh_current_file_view(update_editor=True)
        self.sync_tree_selection(filename)
        self.load_audio_for_sidecar(filename)

    def sync_tree_selection(self, filename):
        tree = self.tree_dataset_files
        if filename and tree.exists(filename):
            if filename not in tree.selection():
                tree.selection_set(filename)
            tree.see(filename)

    def on_tag_select(self, event):
        selection = self.tag_listbox.curselection()
        if len(selection) != 1:
            return

        raw_item = self.tag_listbox.get(selection[0])
        tag = raw_item.rsplit(" (", 1)[0]
        self.show_variant_info(tag)

        if self.active_matcher_target == "target":
            self.txt_target_tag.delete(0, tk.END)
            self.txt_target_tag.insert(0, tag)
            self.active_matcher_target = "source"
        else:
            self.txt_source_tag.delete(0, tk.END)
            self.txt_source_tag.insert(0, tag)

            self.listbox_tag = tag
            self.refresh_file_listbox()

    def on_file_select(self, event):
        selection = self.file_listbox.curselection()
        if not selection:
            return
        self.show_file(self.file_listbox.get(selection[0]))

    def on_dataset_file_single_click(self, event=None):
        selection = self.tree_dataset_files.selection()
        if not selection:
            return
        self.show_file(selection[0])

    def on_dataset_file_double_click(self, event=None):
        selection = self.tree_dataset_files.selection()
        if not selection:
            return

        filename = selection[0]
        if filename not in self.file_map:
            return

        file_path = self.file_map[filename]

        if sys.platform.startswith("win"):
            os.startfile(file_path)
        elif sys.platform.startswith("darwin"):
            subprocess.run(["open", file_path], check=False)
        else:
            subprocess.run(["xdg-open", file_path], check=False)

    def on_editor_modified(self, event=None):
        if not self.txt_editor.edit_modified():
            return
        self.txt_editor.edit_modified(False)
        if self._autosave_job is not None:
            self.root.after_cancel(self._autosave_job)
        self._autosave_job = self.root.after(700, lambda: self.flush_editor(silent=True))

    def flush_editor(self, silent: bool = True) -> bool:
        if self._autosave_job is not None:
            self.root.after_cancel(self._autosave_job)
            self._autosave_job = None

        fn = self.current_file
        if not fn or fn not in self.file_contents:
            return True

        text = self.txt_editor.get("1.0", "end-1c").strip()
        if text == self.file_contents[fn].strip():
            return True

        if fn.lower().endswith(".json"):
            try:
                json.loads(text)
            except Exception as e:
                if silent:
                    self.set_status(f"⚠ {fn} not saved yet: editor text is not valid JSON")
                    return False
                if not messagebox.askyesno("Invalid JSON", f"The text is not valid JSON ({e}).\n\nSave anyway?"):
                    return False

        err = self.write_sidecar(fn, text)
        if err is not None:
            self.set_status(f"⚠ Failed to save {fn}: {err}")
            if not silent:
                messagebox.showerror("Error", f"Failed to save file: {err}")
            return False

        self.file_contents[fn] = text
        self.refresh_dataset_tree()
        self.refresh_current_file_view(update_editor=False)
        self.refresh_file_listbox()
        self.set_status(f"Saved {fn}")
        return True

    def save_current_file(self):
        filename = self.current_file
        if not filename or filename not in self.file_map:
            messagebox.showwarning("Warning", "Select a file from the list or sidebar to save.")
            return

        if self.flush_editor(silent=False):
            messagebox.showinfo("Saved", f"Successfully saved {filename}")

    # ------------------------------------------------------------------
    # Batch Dataset Tools
    # ------------------------------------------------------------------
    def delete_selected_tag(self):
        tags_to_delete = self.get_selected_tags()
        if not tags_to_delete:
            messagebox.showwarning("Warning", "Select one or more tags in the Left Tag Index to delete.")
            return

        if len(tags_to_delete) == 1:
            prompt = f"Delete the tag '{tags_to_delete[0]}' across all matching sidecar files?"
        else:
            preview = "\n".join(f"  • {t}" for t in tags_to_delete[:15])
            more = f"\n  ...and {len(tags_to_delete) - 15} more" if len(tags_to_delete) > 15 else ""
            prompt = f"Delete these {len(tags_to_delete)} tags across all matching sidecar files?\n\n{preview}{more}"

        if not messagebox.askyesno("Confirm Delete", prompt):
            return
        if not self.begin_edit():
            return

        delete_keys = {t.lower() for t in tags_to_delete}

        def edit(file, tags):
            new_tags = [t for t in tags if sanitize_tag(t).lower() not in delete_keys]
            return new_tags if len(new_tags) != len(tags) else None

        label = f"'{tags_to_delete[0]}'" if len(tags_to_delete) == 1 else f"{len(tags_to_delete)} tags"
        self.finish_edit(
            "Delete Complete",
            lambda n: f"Removed {label} from {n} sidecars.",
            self.collect_tag_changes(edit),
            confirm=False
        )

    def lowercase_all_tags(self):
        sel_ext = self.selected_extension.get()
        if not messagebox.askyesno("Confirm Lowercase", f"Convert all tags in active filter ({sel_ext}) to lowercase?"):
            return
        if not self.begin_edit():
            return

        def edit(file, tags):
            lowered = [t.lower() for t in tags]
            return lowered if lowered != tags else None

        self.finish_edit(
            "Lowercase Complete",
            lambda n: f"Converted tags to lower case across {n} matching files.",
            self.collect_tag_changes(edit),
            confirm=False
        )

    def fix_joining_words(self):
        if not self.begin_edit():
            return
        if not self.joining_words:
            self.joining_words = load_joining_words(CFG_FILENAME)

        prot_rx = phrase_regex(load_protected_phrases(PROTECTED_CFG))

        def edit(file, tags):
            new_tags = []
            file_changed = False
            for tag in tags:
                temp_tag = tag
                protected = []
                if prot_rx is not None:
                    def _mask(m):
                        protected.append(m.group(0))
                        return f"\x00{len(protected) - 1}\x00"
                    temp_tag = prot_rx.sub(_mask, temp_tag)
                for phrase in self.joining_words:
                    pattern = r"\b" + re.escape(phrase) + r"\b"
                    if re.search(pattern, temp_tag, re.IGNORECASE):
                        temp_tag = re.sub(pattern, ",", temp_tag, flags=re.IGNORECASE)
                        file_changed = True

                for st in temp_tag.split(","):
                    part = sanitize_tag(st)
                    if part:
                        new_tags.append(re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], part))
            return new_tags if file_changed else None

        self.finish_edit(
            "Joining Words Removed",
            lambda n: f"Cleaned and split joining words in {n} files using {CFG_FILENAME}.",
            self.collect_tag_changes(edit)
        )

    def strip_subword_dataset(self):
        word_to_strip = self.txt_subword.get().strip()
        if not word_to_strip:
            messagebox.showwarning("Missing Word", "Enter a word to strip out from tags across sidecars.")
            return

        if not messagebox.askyesno("Confirm Word Removal", f"Strip the word '{word_to_strip}' from inside tags across sidecar files?"):
            return
        if not self.begin_edit():
            return

        pattern = r"\b" + re.escape(word_to_strip) + r"\b"

        def edit(file, tags):
            updated_tags = []
            file_changed = False
            for t in tags:
                if re.search(pattern, t, re.IGNORECASE):
                    cleaned_t = sanitize_tag(re.sub(pattern, "", t, flags=re.IGNORECASE))
                    if cleaned_t:
                        updated_tags.append(cleaned_t)
                    file_changed = True
                else:
                    updated_tags.append(t)
            return updated_tags if file_changed else None

        self.finish_edit(
            "Sub-Word Stripping Complete",
            lambda n: f"Stripped '{word_to_strip}' from tags across {n} files.",
            self.collect_tag_changes(edit),
            confirm=False
        )

    def replace_word_dataset(self):
        """Universal word change: swap one word/phrase for another inside every tag that contains it."""
        old_word = self.txt_word_old.get().strip()
        new_word = self.txt_word_new.get().strip()

        if not old_word or not new_word:
            messagebox.showwarning(
                "Missing Fields",
                "Enter both the word to change and the word to change it to.\n\n"
                "(To delete a word from tags instead, use 'Remove Word From Tags'.)"
            )
            return
        if old_word == new_word:
            messagebox.showwarning("Nothing To Do", "The two words are identical.")
            return
        if not self.begin_edit():
            return

        # Whole-word, case-insensitive. (?<!\w)/(?!\w) means 'male' never matches inside 'female',
        # while hyphenated forms such as 'female-fronted' still match.
        pattern = re.compile(r"(?<!\w)" + re.escape(old_word) + r"(?!\w)", re.IGNORECASE)

        def convert(tag):
            return sanitize_tag(pattern.sub(lambda m: new_word, tag))

        affected = {t: convert(t) for t in self.collect_all_clean_tags() if pattern.search(t)}
        if not affected:
            messagebox.showinfo("Change Word", f"No tags in the active filter contain the word '{old_word}'.")
            return

        examples = sorted(affected.items(), key=lambda kv: kv[0].lower())[:12]
        preview = "\n".join(f"  {a}  \u2192  {b}" for a, b in examples)
        more = f"\n  ...and {len(affected) - 12} more" if len(affected) > 12 else ""
        if not messagebox.askyesno(
            "Confirm Word Change",
            f"Change the word '{old_word}' to '{new_word}' inside {len(affected)} distinct tag(s) "
            f"across all matching sidecar files?\n\n{preview}{more}"
        ):
            return

        def edit(file, tags):
            out = []
            changed_any = False
            for t in tags:
                if pattern.search(t):
                    out.append((convert(t), True))
                    changed_any = True
                else:
                    out.append((t, False))
            if not changed_any:
                return None

            # Drop a changed tag only if it now duplicates another tag in this file
            unchanged_keys = {self.tag_key(t) for t, changed in out if not changed}
            seen_changed = set()
            final = []
            for t, changed in out:
                if changed:
                    key = self.tag_key(t)
                    if not key or key in unchanged_keys or key in seen_changed:
                        continue
                    seen_changed.add(key)
                final.append(t)
            return final

        self.finish_edit(
            "Word Change Complete",
            lambda n: f"Changed '{old_word}' to '{new_word}' inside tags across {n} files.",
            self.collect_tag_changes(edit),
            confirm=False
        )

    def add_activation_tag_dataset(self):
        """Prepends the specified activation tag to the front of every track's caption in the dataset."""
        tag = self.txt_activation_tag.get().strip()
        if not tag:
            tag = simpledialog.askstring("Activation Tag", "Enter the activation tag to prepend to every track's caption:", parent=self.root)
            if not tag:
                return
        tag = sanitize_tag(tag)
        if not tag:
            messagebox.showwarning("Invalid Tag", "Please enter a valid non-empty activation tag.")
            return

        if not self.begin_edit():
            return

        def edit(file, tags):
            if file.lower().endswith(".lyrics.txt"):
                return None
            cleaned_target = tag.lower()
            # Filter out any existing instance of the activation tag to avoid duplicates, then prepend
            filtered = [t for t in tags if sanitize_tag(t).lower() != cleaned_target]
            new_tags = [tag] + filtered
            return new_tags if new_tags != tags else None

        changes = self.collect_tag_changes(edit)
        if not changes:
            messagebox.showinfo("Activation Tag", "No files were modified (activation tag may already be at the front of all captions).")
            return

        self.finish_edit(
            "Activation Tag Added",
            lambda n: f"Prepended activation tag '{tag}' to {n} files.",
            changes,
            confirm=True
        )

    # ------------------------------------------------------------------
    # v27: shared helpers
    # ------------------------------------------------------------------
    def tag_files(self) -> list:
        """Sidecars in the active filter that hold tags (.lyrics.txt files are never treated as tag files)."""
        return sorted(f for f in self.file_contents
                      if self.is_file_matching_filter(f) and not f.lower().endswith(".lyrics.txt"))

    @staticmethod
    def open_path(path: str):
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)
            elif sys.platform.startswith("darwin"):
                subprocess.run(["open", path], check=False)
            else:
                subprocess.run(["xdg-open", path], check=False)
        except Exception as e:
            messagebox.showerror("Open", f"Could not open {path}:\n{e}")

    def refresh_categories(self):
        self.categories = load_categories(CATEGORIES_CFG)
        self.category_matchers = build_category_matchers(self.categories)
        genre_kws = next((kws for name, kws in self.categories if name == "genre"), [])
        self.genre_rx = phrase_regex(genre_kws)

    def tag_category_index(self, tag: str) -> int:
        for i, (_, matcher) in enumerate(self.category_matchers):
            if matcher(tag):
                return i
        return len(self.category_matchers)

    def is_genre_tag(self, tag: str) -> bool:
        return bool(self.genre_rx and self.genre_rx.search(tag))

    def focus_tag(self, tag: str):
        """Select a tag in the left index (used by report windows)."""
        for idx in range(self.tag_listbox.size()):
            if self.tag_listbox.get(idx).rsplit(" (", 1)[0].lower() == tag.lower():
                self.tag_listbox.selection_clear(0, tk.END)
                self.tag_listbox.selection_set(idx)
                self.tag_listbox.see(idx)
                self.on_tag_select(None)
                self.root.lift()
                return
        self.set_status(f"Tag '{tag}' is not in the current index (check the file-type filter).")

    def open_file_in_editor(self, filename: str):
        if filename in self.file_contents:
            self.show_file(filename)
            self.root.lift()

    def make_replacement_edit_dedup(self, replacements: dict):
        """Like make_replacement_edit, but a changed tag that now duplicates another tag in the file is dropped."""
        def edit(file, tags):
            if file.lower().endswith(".lyrics.txt"):
                return None
            out = []
            changed = False
            for t in tags:
                clean = sanitize_tag(t)
                new = replacements.get(clean.lower())
                if new is not None and new != clean:
                    out.append((new, True))
                    changed = True
                else:
                    out.append((t, False))
            return drop_changed_duplicates(out) if changed else None
        return edit

    # ------------------------------------------------------------------
    # v27: preview before applying a batch change
    # ------------------------------------------------------------------
    def confirm_changes(self, title: str, changes: dict) -> bool:
        if not changes or not self.preview_enabled.get():
            return True

        removed, added = Counter(), Counter()
        samples = []
        for file, new_content in changes.items():
            old_tags = self.parse_tags_from_content(file, self.file_contents.get(file, ""))
            new_tags = self.parse_tags_from_content(file, new_content)
            old_c, new_c = Counter(old_tags), Counter(new_tags)
            removed.update(old_c - new_c)
            added.update(new_c - old_c)
            if old_c == new_c and old_tags != new_tags and len(samples) < 2:
                samples.append((file, old_tags, new_tags))

        def clip(tags):
            text = ", ".join(tags)
            return text if len(text) <= 160 else text[:157] + "..."

        lines = [f"{title}: this will modify {len(changes)} file(s)."]
        if removed:
            lines.append("\nTags removed / changed from (top 12):")
            lines.extend(f"  - {t}   (x{c})" for t, c in removed.most_common(12))
        if added:
            lines.append("\nTags added / changed to (top 12):")
            lines.extend(f"  + {t}   (x{c})" for t, c in added.most_common(12))
        if not removed and not added:
            if samples:
                lines.append("\nTag text is unchanged - only the ORDER changes. Examples:")
                for file, old_tags, new_tags in samples:
                    lines.append(f"\n{file}\n  before: {clip(old_tags)}\n  after:  {clip(new_tags)}")
            else:
                lines.append("\nWhitespace / quote-only changes (tag text is unchanged).")
        lines.append("\nApply these changes?")
        return messagebox.askyesno("Preview Changes", "\n".join(lines))

    # ------------------------------------------------------------------
    # v27: merge look-alike groups
    # ------------------------------------------------------------------
    def merge_variant_group(self):
        if not self.analysis_active or not self.variant_groups:
            messagebox.showinfo("Merge Variant Group",
                                "Press 🔍 Analyse Tag Variants first, then select a highlighted tag and press Merge.")
            return

        selected = self.get_selected_tags()
        group_idxs = sorted({self.variant_by_tag[t] for t in selected if t in self.variant_by_tag})
        if selected and not group_idxs:
            messagebox.showinfo("Merge Variant Group", "None of the selected tags belong to a look-alike group.")
            return
        if not selected:
            if not messagebox.askyesno(
                "Merge ALL Groups",
                f"No tag is selected.\n\nMerge ALL {len(self.variant_groups)} look-alike groups into their most-used form?\n\n"
                "Careful: groups flagged 'same words in a different order' may not mean the same thing. "
                "You will see a preview before anything is written."
            ):
                return
            group_idxs = list(range(len(self.variant_groups)))
        if not self.begin_edit():
            return

        replacements = {}
        for gi in group_idxs:
            group = self.variant_groups[gi]
            ref = group["reference"]
            for t, _ in group["members"]:
                if t != ref:
                    replacements[t.lower()] = ref

        self.finish_edit(
            "Variants Merged",
            lambda n: f"Merged {len(group_idxs)} look-alike group(s) into their most-used form across {n} files.",
            self.collect_tag_changes(self.make_replacement_edit_dedup(replacements))
        )

    # ------------------------------------------------------------------
    # v27: generic report window
    # ------------------------------------------------------------------
    def show_report(self, title: str, header: str, columns: list, rows: list, widths=None, on_open=None):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("940x540")
        win.configure(bg=self.bg_dark)

        capped = rows[:5000]
        note = f"\n(showing the first {len(capped)} of {len(rows)} rows)" if len(rows) > len(capped) else ""
        tk.Label(win, text=header + note, justify=tk.LEFT, anchor="w", wraplength=900,
                 bg=self.bg_dark, fg=self.fg_light, font=("Segoe UI", 9)).pack(fill=tk.X, padx=10, pady=(10, 4))

        frame = ttk.Frame(win)
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)

        def sort_key(v):
            try:
                return (0, float(str(v).rstrip("%")), "")
            except ValueError:
                return (1, 0.0, str(v).lower())

        def sort_by(col, reverse):
            items = [(tree.set(i, col), i) for i in tree.get_children("")]
            items.sort(key=lambda x: sort_key(x[0]), reverse=reverse)
            for pos, (_, i) in enumerate(items):
                tree.move(i, "", pos)
            tree.heading(col, command=lambda: sort_by(col, not reverse))

        for i, col in enumerate(columns):
            tree.heading(col, text=col, command=lambda c=col: sort_by(c, False))
            tree.column(col, width=(widths[i] if widths else 150), anchor="w")
        for row in capped:
            tree.insert("", "end", values=row)

        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        if on_open:
            def opener(event=None):
                sel = tree.selection()
                if sel:
                    on_open(tree.item(sel[0], "values"))
            tree.bind("<Double-1>", opener)

    # ------------------------------------------------------------------
    # v27: reports
    # ------------------------------------------------------------------
    def report_conflicts(self):
        rules = load_conflict_sets(CONFLICTS_CFG)
        if not rules:
            messagebox.showinfo("Conflicting Tags", f"No rules found in {CONFLICTS_CFG}.")
            return
        compiled = [[(label, phrase_regex([label])) for label in rule] for rule in rules]

        rows = []
        for f in self.tag_files():
            tags = self.parse_tags_from_content(f, self.file_contents[f])
            for rule in compiled:
                hits = [label for label, rx in rule if any(rx.search(t) for t in tags)]
                if len(hits) >= 2:
                    rows.append((f, "  <->  ".join(hits)))
        if not rows:
            messagebox.showinfo("Conflicting Tags", "No conflicting tags found.")
            return
        self.show_report(
            "Conflicting Tags",
            f"{len(rows)} conflict(s) found using the rules in {CONFLICTS_CFG} (edit that file to add your own). "
            "Genuine duets may legitimately contain both. Double-click a row to open the file.",
            ["File", "Conflict"], rows, widths=[420, 440],
            on_open=lambda v: self.open_file_in_editor(v[0])
        )

    def report_rare_universal(self):
        files = self.tag_files()
        if not files:
            messagebox.showinfo("Tag Frequency", "Select a folder first.")
            return
        max_files = simpledialog.askinteger(
            "Rare tags", "Report tags that appear in at most this many files:",
            parent=self.root, initialvalue=1, minvalue=1, maxvalue=max(1, len(files)))
        if max_files is None:
            return
        pct = simpledialog.askinteger(
            "Near-universal tags", "Report tags that appear in at least this % of files (needs 5+ files):",
            parent=self.root, initialvalue=95, minvalue=50, maxvalue=100)
        if pct is None:
            return

        doc_freq = Counter()
        display = {}
        for f in files:
            keys = set()
            for t in self.parse_tags_from_content(f, self.file_contents[f]):
                k = self.tag_key(t)
                keys.add(k)
                display.setdefault(k, t)
            doc_freq.update(keys)

        total = len(files)
        rows = []
        for k, n in doc_freq.items():
            share = 100.0 * n / total
            tag = display[k]
            if n <= max_files:
                kind = "rare"
            elif total >= 5 and share >= pct:
                kind = "near-universal"
            else:
                continue
            if tag_word_count(tag) > MAX_TAG_WORDS:
                kind += " + long"
            rows.append((tag, n, f"{share:.0f}%", kind))
        if not rows:
            messagebox.showinfo("Tag Frequency", "No rare or near-universal tags with those thresholds.")
            return
        rows.sort(key=lambda r: (r[3], r[1], r[0].lower()))
        self.show_report(
            "Rare / Near-Universal Tags",
            f"Across {total} files. Rare tags (<= {max_files} file(s)) rarely help a LoRA generalise; rare AND long tags "
            f"are the first to cut. Near-universal tags (>= {pct}%) are constants - fine as a trigger, otherwise dead weight. "
            "Double-click a row to select the tag in the index.",
            ["Tag", "Files", "Share", "Kind"], rows, widths=[460, 70, 70, 200],
            on_open=lambda v: self.focus_tag(v[0])
        )

    def report_count_outliers(self):
        files = self.tag_files()
        counts = {f: len(self.parse_tags_from_content(f, self.file_contents[f])) for f in files}
        if len(counts) < 3:
            messagebox.showinfo("Tags-Per-File", "Need at least 3 files for this report.")
            return
        values = list(counts.values())
        mean, sd = statistics.mean(values), statistics.pstdev(values)
        lo, hi = mean - 2 * sd, mean + 2 * sd
        rows = []
        for f, n in counts.items():
            if sd > 0 and (n < lo or n > hi):
                rows.append((f, n, f"{'below' if n < lo else 'above'} 2 std-dev (mean {mean:.1f})"))
        summary = (f"{len(counts)} files: min {min(values)}, median {statistics.median(values):g}, "
                   f"mean {mean:.1f}, max {max(values)}, std-dev {sd:.1f}.")
        if not rows:
            messagebox.showinfo("Tags-Per-File", summary + "\n\nNo outliers found.")
            return
        rows.sort(key=lambda r: r[1])
        self.show_report(
            "Tags-Per-File Outliers",
            summary + " Files far from the average tag count are usually under- or over-captioned. "
                      "Double-click a row to open the file.",
            ["File", "Tags", "Note"], rows, widths=[420, 70, 370],
            on_open=lambda v: self.open_file_in_editor(v[0])
        )

    def report_redundant(self):
        pairs = {}
        for f in self.tag_files():
            tags = self.parse_tags_from_content(f, self.file_contents[f])
            toks = [(t, frozenset(normalize_tokens(t))) for t in tags]
            seen = set()
            for a, sa in toks:
                for b, sb in toks:
                    if sa and sa < sb and (a.lower(), b.lower()) not in seen:
                        seen.add((a.lower(), b.lower()))
                        key = (a.lower(), b.lower())
                        if key in pairs:
                            pairs[key][2] += 1
                        else:
                            pairs[key] = [a, b, 1, f]
        if not pairs:
            messagebox.showinfo("Redundant Tags", "No tag is fully contained in another tag within the same file.")
            return
        rows = sorted(((a, b, n, f) for a, b, n, f in pairs.values()), key=lambda r: (-r[2], r[0].lower()))
        self.show_report(
            "Redundant Tags In A File",
            "Pairs where a shorter tag's words are all inside a longer tag in the SAME caption (e.g. 'piano' + 'grand piano'). "
            "Review each: 'bass' + 'synth bass' are different things, 'male' + 'male vocal' is redundant. "
            "Double-click a row to open an example file.",
            ["Shorter tag", "Contained in", "Files", "Example file"], rows, widths=[200, 260, 60, 360],
            on_open=lambda v: self.open_file_in_editor(v[3])
        )

    def report_format(self):
        found = defaultdict(set)
        for f in self.tag_files():
            for t in self.parse_tags_from_content(f, self.file_contents[f]):
                for issue in tag_format_issues(t):
                    found[(t, issue)].add(f)
        if not found:
            messagebox.showinfo("Format Check", "No formatting problems found in the tags.")
            return
        rows = sorted(((t, issue, len(fs)) for (t, issue), fs in found.items()),
                      key=lambda r: (r[1], r[0].lower()))
        self.show_report(
            "Tag Format Check",
            "Stray punctuation, non-ASCII characters, digits-only tags, leading/trailing filler words and BPM/key tags "
            "written in non-standard forms. Use 'Normalise BPM / Key Forms' for the last kind. "
            "Double-click a row to select the tag in the index.",
            ["Tag", "Issue", "Files"], rows, widths=[300, 480, 70],
            on_open=lambda v: self.focus_tag(v[0])
        )

    # ------------------------------------------------------------------
    # v27: fixes
    # ------------------------------------------------------------------
    def apply_alias_map(self):
        aliases = load_alias_map(ALIASES_CFG)
        if not aliases:
            messagebox.showinfo(
                "Alias Map",
                f"No active aliases yet.\n\nEdit {os.path.abspath(ALIASES_CFG)} and add lines such as:\n"
                "  synthesizer => synth\n  female vocalist => female vocal\n\n"
                "(one per line, whole-tag match, case-insensitive), then run this again."
            )
            return
        if not self.begin_edit():
            return
        self.finish_edit(
            "Alias Map Applied",
            lambda n: f"Applied {len(aliases)} alias rule(s) across {n} files.",
            self.collect_tag_changes(self.make_replacement_edit_dedup(aliases))
        )

    def normalise_bpm_key(self):
        if not self.begin_edit():
            return

        def edit(file, tags):
            if file.lower().endswith(".lyrics.txt"):
                return None
            out = []
            changed = False
            for t in tags:
                canon = canonical_bpm_key(t)
                if canon:
                    out.append((canon, True))
                    changed = True
                else:
                    out.append((t, False))
            return drop_changed_duplicates(out) if changed else None

        self.finish_edit(
            "BPM / Key Normalised",
            lambda n: f"Standardised BPM / key tags in {n} files (e.g. '120bpm' -> '120 bpm', 'key of A minor' -> 'a minor').",
            self.collect_tag_changes(edit)
        )

    def sort_by_category(self):
        if not self.begin_edit():
            return

        def edit(file, tags):
            if file.lower().endswith(".lyrics.txt"):
                return None
            order = sorted(range(len(tags)), key=lambda i: (self.tag_category_index(tags[i]), i))
            new_tags = [tags[i] for i in order]
            return new_tags if new_tags != tags else None

        self.finish_edit(
            "Tags Sorted",
            lambda n: f"Re-ordered tags by category ({CATEGORIES_CFG}) in {n} files.",
            self.collect_tag_changes(edit)
        )

    def sort_by_frequency(self):
        if not self.begin_edit():
            return
        doc_freq = Counter()
        for f in self.tag_files():
            doc_freq.update({self.tag_key(t) for t in self.parse_tags_from_content(f, self.file_contents[f])})

        def edit(file, tags):
            if file.lower().endswith(".lyrics.txt"):
                return None
            order = sorted(range(len(tags)), key=lambda i: (-doc_freq[self.tag_key(tags[i])], i))
            new_tags = [tags[i] for i in order]
            return new_tags if new_tags != tags else None

        self.finish_edit(
            "Tags Sorted",
            lambda n: f"Re-ordered tags most-used-first in {n} files.",
            self.collect_tag_changes(edit)
        )

    # ------------------------------------------------------------------
    # v27: restore from backup
    # ------------------------------------------------------------------
    def restore_from_backup(self):
        if not self.folder_path:
            messagebox.showinfo("Restore From Backup", "Select a folder first.")
            return

        src = None
        if self.backup_dir and os.path.isdir(self.backup_dir):
            answer = messagebox.askyesnocancel(
                "Restore From Backup",
                f"Restore sidecar files from this session's backup?\n\n{self.backup_dir}\n\n"
                "Yes = use this backup\nNo = choose a different _backup_ folder\nCancel = abort"
            )
            if answer is None:
                return
            if answer:
                src = self.backup_dir
        if src is None:
            src = filedialog.askdirectory(title="Select a _backup_ folder to restore from", initialdir=self.folder_path)
            if not src:
                return

        names = [n for n in os.listdir(src)
                 if n.lower().endswith(VALID_EXTS) and os.path.isfile(os.path.join(src, n))]
        if not names:
            messagebox.showwarning("Restore From Backup", "That folder contains no sidecar files to restore.")
            return
        if not messagebox.askyesno(
            "Confirm Restore",
            f"Overwrite {len(names)} sidecar file(s) in the dataset folder with the copies from:\n\n{src}\n\n"
            "Your current versions are saved first in a _prerestore_ folder."
        ):
            return
        if not self.begin_edit():
            return

        try:
            stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            snap = os.path.join(self.folder_path, f"_prerestore_{stamp}")
            os.makedirs(snap, exist_ok=True)
            for n in names:
                cur = os.path.join(self.folder_path, n)
                if os.path.exists(cur):
                    shutil.copy2(cur, os.path.join(snap, n))
            for n in names:
                shutil.copy2(os.path.join(src, n), os.path.join(self.folder_path, n))
        except Exception as e:
            messagebox.showerror("Restore From Backup", f"Restore failed:\n{e}")
            return

        self.load_dataset()
        messagebox.showinfo("Restore Complete",
                            f"Restored {len(names)} file(s).\nPrevious versions were saved in {os.path.basename(snap)}.")

    # ------------------------------------------------------------------
    # v27: tools window and singer tag entry point
    # ------------------------------------------------------------------
    def open_tools_window(self):
        existing = getattr(self, "tools_win", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return

        win = tk.Toplevel(self.root)
        self.tools_win = win
        win.title("Tag Health & Optimisation Tools")
        win.configure(bg=self.bg_dark)
        win.geometry("700x470")

        def section(title):
            lf = ttk.LabelFrame(win, text=f" {title} ", padding=10)
            lf.pack(fill=tk.X, padx=10, pady=(10, 0))
            lf.columnconfigure(0, weight=1)
            lf.columnconfigure(1, weight=1)
            return lf

        def add(frame, text, cmd, r, c, style="TButton"):
            ttk.Button(frame, text=text, command=cmd, style=style).grid(row=r, column=c, padx=4, pady=3, sticky="ew")

        rep = section("Reports (read-only - double-click a row to jump to it)")
        add(rep, "⚠ Conflicting Tags", self.report_conflicts, 0, 0)
        add(rep, "📊 Rare / Near-Universal Tags", self.report_rare_universal, 0, 1)
        add(rep, "📉 Tags-Per-File Outliers", self.report_count_outliers, 1, 0)
        add(rep, "🔁 Redundant Tags In A File", self.report_redundant, 1, 1)
        add(rep, "🧪 Format Check", self.report_format, 2, 0, "Accent.TButton")

        fix = section("Fixes (each shows a preview first)")
        add(fix, "🔗 Apply Alias Map (CFG)", self.apply_alias_map, 0, 0)
        add(fix, "🎚 Normalise BPM / Key Forms", self.normalise_bpm_key, 0, 1)
        add(fix, "🗂 Sort Tags: Category Order (CFG)", self.sort_by_category, 1, 0)
        add(fix, "📈 Sort Tags: Most-Used First", self.sort_by_frequency, 1, 1)

        safe = section("Safety & config files")
        add(safe, "⏪ Restore From Backup…", self.restore_from_backup, 0, 0)
        add(safe, "📂 Open Config Folder", lambda: self.open_path(os.getcwd()), 0, 1)

        tk.Label(
            win, justify=tk.LEFT, anchor="w", wraplength=660, bg=self.bg_dark, fg="#a0a0a0", font=("Segoe UI", 9),
            text=("Config files (created next to the script on first use): "
                  f"{CFG_FILENAME}, {PROTECTED_CFG}, {CONFLICTS_CFG}, {ALIASES_CFG}, {CATEGORIES_CFG}.")
        ).pack(fill=tk.X, padx=12, pady=10)

    def open_singer_dialog(self):
        files = [f for f in self.tree_dataset_files.selection() if f in self.file_contents]
        if not files:
            messagebox.showinfo(
                "Singer Tag",
                "Select one or more files in the Dataset Files list first (Ctrl+click, Shift+click, or Ctrl+A for all)."
            )
            return
        if not self.begin_edit():
            return
        self.refresh_categories()
        SingerTagDialog(self, files)

    def fix_multispaces(self):
        if not self.begin_edit():
            return
        changes = self.collect_raw_changes(lambda s: re.sub(r"[ \t]{2,}", " ", s))
        self.finish_edit("Auto-Fix Complete", lambda n: f"Fixed multiple spaces in {n} files.", changes)

    def fix_quotes(self):
        if not self.begin_edit():
            return
        changes = self.collect_raw_changes(lambda s: s.replace('"', "").replace("'", ""))
        self.finish_edit("Auto-Fix Complete", lambda n: f"Stripped quotes in {n} files.", changes)

    def fix_duplicates(self):
        if not self.begin_edit():
            return

        def edit(file, tags):
            seen = set()
            deduped = []
            for t in tags:
                clean_t = sanitize_tag(t)
                if clean_t not in seen:
                    seen.add(clean_t)
                    deduped.append(t)
            return deduped if len(deduped) != len(tags) else None

        self.finish_edit(
            "Auto-Fix Complete",
            lambda n: f"Deduplicated tags in {n} files.",
            self.collect_tag_changes(edit)
        )

    def make_replacement_edit(self, replacements: dict):
        def edit(file, tags):
            new_tags = []
            file_changed = False
            for t in tags:
                clean = sanitize_tag(t)
                if clean.lower() in replacements:
                    new_tags.append(replacements[clean.lower()])
                    file_changed = True
                else:
                    new_tags.append(t)
            return new_tags if file_changed else None
        return edit

    def collect_all_clean_tags(self) -> set:
        all_tags = set()
        for file, content in self.file_contents.items():
            if self.is_file_matching_filter(file):
                for t in self.parse_tags_from_content(file, content):
                    clean = sanitize_tag(t)
                    if clean:
                        all_tags.add(clean)
        return all_tags

    def fix_hyphens_spaces(self):
        if not self.begin_edit():
            return

        groups = defaultdict(list)
        for t in self.collect_all_clean_tags():
            key = re.sub(r"[\s\-]+", "", t.lower())
            groups[key].append(t)

        replacements = {}
        for key, variants in groups.items():
            if len(variants) > 1:
                preferred = sorted(variants, key=lambda x: (0 if " " in x else 1, 0 if "-" in x else 2, len(x)))[0]
                for v in variants:
                    if v != preferred:
                        replacements[v.lower()] = preferred

        if not replacements:
            messagebox.showinfo("Auto-Fix Complete", "No hyphen/spacing variations found.")
            return

        self.finish_edit(
            "Auto-Fix Complete",
            lambda n: f"Standardized hyphens/spaces across {n} files.",
            self.collect_tag_changes(self.make_replacement_edit(replacements))
        )

    def fix_plurals(self):
        if not self.begin_edit():
            return

        all_tags = self.collect_all_clean_tags()

        replacements = {}
        for t in all_tags:
            if t.lower().endswith("s"):
                singular = t[:-1]
                for existing in all_tags:
                    if existing.lower() == singular.lower():
                        replacements[t.lower()] = existing
                        break

        if not replacements:
            messagebox.showinfo("Auto-Fix Complete", "No plural variations matching singular forms found.")
            return

        self.finish_edit(
            "Auto-Fix Complete",
            lambda n: f"Standardized plurals across {n} files.",
            self.collect_tag_changes(self.make_replacement_edit(replacements))
        )

    def replace_tag_dataset(self):
        source = self.txt_source_tag.get().strip()
        target = self.txt_target_tag.get().strip()

        if not source or not target:
            messagebox.showwarning("Missing Fields", "Please specify both source and target tags in the Matcher section.")
            return
        if not self.begin_edit():
            return

        def edit(file, tags):
            updated_tags = []
            file_changed = False
            for t in tags:
                if sanitize_tag(t).lower() == source.lower():
                    updated_tags.append(target)
                    file_changed = True
                else:
                    updated_tags.append(t)
            return updated_tags if file_changed else None

        self.finish_edit(
            "Sync Complete",
            lambda n: f"Replaced '{source}' with '{target}' across {n} files.",
            self.collect_tag_changes(edit)
        )


class SingerTagDialog:
    """Add (or remove) a singer tag such as 'singer a' on the files selected in the Dataset Files list.

    The insert position is worked out per file from the tag_categories.cfg [genre] list, shown in a
    live before/after preview, and can be overridden for any single file by double-clicking its row.
    """

    MODES = [
        ("after_genre_run", "After the leading run of genre tags (recommended)"),
        ("after_last_genre", "After the last genre tag found anywhere in the caption"),
        ("after_n", "After the first N tags:"),
        ("start", "At the very start"),
        ("end", "At the very end"),
    ]

    def __init__(self, app, files):
        self.app = app
        self.files = list(files)
        self.overrides = {}
        self.results = {}
        self.busy = True

        win = self.win = tk.Toplevel(app.root)
        win.title("Singer Tag - selected files")
        win.configure(bg=app.bg_dark)
        win.geometry("1100x720")
        win.minsize(900, 600)
        win.transient(app.root)

        found = set()
        for f in app.tag_files():
            for t in app.parse_tags_from_content(f, app.file_contents[f]):
                if SINGER_RE.match(t):
                    found.add(t)
        values = sorted(found, key=str.lower)
        lowered = {v.lower() for v in values}
        values += [d for d in ("singer a", "singer b", "singer c", "singer d") if d not in lowered]

        self.var_tag = tk.StringVar(value=values[0])
        self.var_action = tk.StringVar(value="add")
        self.var_mode = tk.StringVar(value="after_genre_run")
        self.var_n = tk.StringVar(value="3")
        self.var_fallback = tk.StringVar(value="start")
        self.var_replace = tk.BooleanVar(value=False)

        def label(parent, text, **kw):
            return tk.Label(parent, text=text, bg=app.bg_dark, fg=kw.pop("fg", app.fg_light),
                            font=kw.pop("font", ("Segoe UI", 10)), **kw)

        # --- Row 1: tag + action ------------------------------------------------
        top = ttk.Frame(win, padding=(10, 10, 10, 0))
        top.pack(fill=tk.X)
        label(top, f"{len(self.files)} file(s) selected.   Tag:").pack(side=tk.LEFT)
        ttk.Combobox(top, textvariable=self.var_tag, values=values, width=22).pack(side=tk.LEFT, padx=(6, 18))
        label(top, "Action:").pack(side=tk.LEFT)
        ttk.Radiobutton(top, text="Add tag", variable=self.var_action, value="add").pack(side=tk.LEFT, padx=(6, 6))
        ttk.Radiobutton(top, text="Remove tag", variable=self.var_action, value="remove").pack(side=tk.LEFT)

        # --- Row 2: position ----------------------------------------------------
        pos_frame = ttk.LabelFrame(win, text=" Where to insert (Add only) ", padding=8)
        pos_frame.pack(fill=tk.X, padx=10, pady=(8, 0))
        for value, text in self.MODES:
            row = ttk.Frame(pos_frame)
            row.pack(anchor="w")
            ttk.Radiobutton(row, text=text, variable=self.var_mode, value=value).pack(side=tk.LEFT)
            if value == "after_n":
                ttk.Spinbox(row, from_=0, to=99, width=4, textvariable=self.var_n).pack(side=tk.LEFT, padx=6)

        # --- Row 3: options -----------------------------------------------------
        opts = ttk.Frame(win, padding=(10, 8, 10, 0))
        opts.pack(fill=tk.X)
        label(opts, "If no genre tag is found, insert at the").pack(side=tk.LEFT)
        ttk.Combobox(opts, textvariable=self.var_fallback, values=["start", "end"], state="readonly",
                     width=6).pack(side=tk.LEFT, padx=6)
        ttk.Checkbutton(
            opts, variable=self.var_replace,
            text="Replace any existing 'singer x' tag in these files (leave off if a file can be a duet)"
        ).pack(side=tk.LEFT, padx=(18, 0))

        genre_row = ttk.Frame(win, padding=(10, 6, 10, 0))
        genre_row.pack(fill=tk.X)
        self.lbl_genre = label(genre_row, "", fg="#90caf9", font=("Segoe UI", 9))
        self.lbl_genre.pack(side=tk.LEFT)
        ttk.Button(genre_row, text="Edit genre list…", command=self.edit_genres).pack(side=tk.LEFT, padx=(12, 4))
        ttk.Button(genre_row, text="Reload list", command=self.reload_genres).pack(side=tk.LEFT)
        ttk.Button(genre_row, text="Reset manual positions", command=self.reset_overrides).pack(side=tk.LEFT, padx=(12, 0))

        # --- Preview ------------------------------------------------------------
        btns = ttk.Frame(win, padding=10)
        btns.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Button(btns, text="Apply", style="Accent.TButton", command=self.apply).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btns, text="Cancel", command=self.win.destroy).pack(side=tk.RIGHT)

        self.txt_detail = tk.Text(win, height=6, wrap=tk.WORD, bg="#141414", fg="#64b5f6", font=("Consolas", 10),
                                  bd=1, relief=tk.SOLID, padx=8, pady=6)
        self.txt_detail.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(4, 0))
        self.txt_detail.tag_configure("hl", background=app.accent, foreground="#ffffff")

        label(win, "Double-click a row to set the position for that file by hand.  Position = number of tags before the new one.",
              anchor="w", fg="#a0a0a0", font=("Segoe UI", 9)).pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(4, 0))

        self.lbl_summary = label(win, "", anchor="w", font=("Segoe UI", 9, "bold"))
        self.lbl_summary.pack(fill=tk.X, padx=10, pady=(8, 2))

        mid = ttk.Frame(win)
        mid.pack(fill=tk.BOTH, expand=True, padx=10)
        cols = ("File", "Pos", "Status", "Result")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        for col, w in zip(cols, (260, 50, 230, 520)):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=w, anchor="w")
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_detail())
        self.tree.bind("<Double-1>", self.on_double_click)


        for var in (self.var_tag, self.var_action, self.var_mode, self.var_n, self.var_fallback, self.var_replace):
            var.trace_add("write", lambda *a: self.refresh())

        self.busy = False
        self.update_genre_label()
        self.refresh()
        try:
            win.wait_visibility()
            win.grab_set()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    def tag_value(self) -> str:
        return sanitize_tag(self.var_tag.get())

    def n_value(self) -> int:
        try:
            return max(0, int(self.var_n.get()))
        except (ValueError, tk.TclError):
            return 3

    def update_genre_label(self):
        genre = next((kws for name, kws in self.app.categories if name == "genre"), [])
        if genre:
            self.lbl_genre.config(text=f"Genre keywords loaded from {CATEGORIES_CFG}: {len(genre)}", fg="#90caf9")
        else:
            self.lbl_genre.config(text=f"⚠ No [genre] section in {CATEGORIES_CFG} - genre-based positions fall back", fg="#ffd54f")

    def edit_genres(self):
        self.app.open_path(os.path.abspath(CATEGORIES_CFG))

    def reload_genres(self):
        self.app.refresh_categories()
        self.update_genre_label()
        self.refresh()

    def reset_overrides(self):
        self.overrides.clear()
        self.refresh()

    # ------------------------------------------------------------------
    def compute_position(self, base: list):
        """Return (index, note). note is None when the position was found normally."""
        mode = self.var_mode.get()
        if mode == "start":
            return 0, None
        if mode == "end":
            return len(base), None
        if mode == "after_n":
            return min(self.n_value(), len(base)), None

        flags = [self.app.is_genre_tag(t) for t in base]
        if mode == "after_genre_run":
            i = 0
            while i < len(base) and flags[i]:
                i += 1
            if i > 0:
                return i, None
        else:
            idxs = [i for i, flag in enumerate(flags) if flag]
            if idxs:
                return idxs[-1] + 1, None

        fallback = self.var_fallback.get()
        return (0 if fallback == "start" else len(base)), f"⚠ no genre tag found - used {fallback}"

    def blank(self, old, status, attention=False):
        return {"old": old, "new": old, "changed": False, "pos": None, "base_len": len(old),
                "status": status, "pos_text": "-", "preview": ", ".join(old), "attention": attention,
                "marked": False}

    def compute(self, f: str) -> dict:
        app = self.app
        tag = self.tag_value()
        old = app.parse_tags_from_content(f, app.file_contents[f])

        if f.lower().endswith(".lyrics.txt"):
            return self.blank(old, "skipped (lyrics file)", True)
        if not tag or "," in tag:
            return self.blank(old, "⚠ enter one tag, without commas", True)

        key = tag.lower()
        if self.var_action.get() == "remove":
            new = [t for t in old if t.lower() != key]
            if len(new) == len(old):
                return self.blank(old, "tag not present")
            first = next(i for i, t in enumerate(old) if t.lower() == key)
            r = self.blank(old, "will remove")
            r.update(new=new, changed=True, pos=first, pos_text=str(first), preview=", ".join(new))
            return r

        if self.var_replace.get():
            base = [t for t in old if not SINGER_RE.match(t)]
        else:
            base = list(old)
            if any(t.lower() == key for t in base):
                return self.blank(old, "already has this tag")

        pos, note = self.compute_position(base)
        manual = f in self.overrides
        if manual:
            pos = min(self.overrides[f], len(base))
            note = "✎ manual position"
        new = base[:pos] + [tag] + base[pos:]
        changed = new != old
        marked = ", ".join(f"»{t}«" if i == pos else t for i, t in enumerate(new))
        status = note or ("OK" if changed else "already correct")
        return {"old": old, "new": new, "changed": changed, "pos": pos, "base_len": len(base),
                "status": status, "pos_text": str(pos), "preview": marked,
                "attention": bool(note and note.startswith("⚠")), "marked": True}

    def refresh(self):
        if self.busy or not self.win.winfo_exists():
            return
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for f in self.files:
            r = self.results[f] = self.compute(f)
            preview = r["preview"] if len(r["preview"]) <= 400 else r["preview"][:397] + "..."
            self.tree.insert("", "end", iid=f, values=(f, r["pos_text"], r["status"], preview))
        keep = [s for s in selected if self.tree.exists(s)]
        if keep:
            self.tree.selection_set(keep[0])

        changed = sum(1 for r in self.results.values() if r["changed"])
        attention = sum(1 for r in self.results.values() if r["attention"])
        text = f"Will change {changed} of {len(self.files)} selected file(s)."
        if attention:
            text += f"   {attention} need attention (⚠) - check them before applying."
        self.lbl_summary.config(text=text, fg="#ffd54f" if attention else self.app.fg_light)
        self.update_detail()

    def update_detail(self):
        box = self.txt_detail
        box.config(state=tk.NORMAL)
        box.delete("1.0", tk.END)
        sel = self.tree.selection()
        r = self.results.get(sel[0]) if sel else None
        if r:
            box.insert(tk.END, f"{sel[0]}\n\nBefore:  " + ", ".join(r["old"]) + "\n\nAfter:   ")
            for i, t in enumerate(r["new"]):
                box.insert(tk.END, t, ("hl",) if (r["marked"] and r["changed"] and i == r["pos"]) else ())
                if i < len(r["new"]) - 1:
                    box.insert(tk.END, ", ")
        else:
            box.insert(tk.END, "Select a row to see the full before / after caption.")
        box.config(state=tk.DISABLED)

    def on_double_click(self, event=None):
        sel = self.tree.selection()
        if not sel or self.var_action.get() != "add":
            return
        f = sel[0]
        r = self.results.get(f)
        if not r or r["status"].startswith("skipped") or r["status"].startswith("already has") or not r["marked"]:
            return
        val = simpledialog.askinteger(
            "Insert position",
            f"{f}\n\nInsert '{self.tag_value()}' after how many tags?\n(0 = very start, {r['base_len']} = very end)",
            parent=self.win, minvalue=0, maxvalue=r["base_len"], initialvalue=r["pos"])
        if val is None:
            return
        self.overrides[f] = val
        self.refresh()

    def apply(self):
        app = self.app
        tag = self.tag_value()
        if not tag or "," in tag:
            messagebox.showwarning("Singer Tag", "Enter a single tag without commas.", parent=self.win)
            return
        changes = {}
        for f in self.files:
            r = self.results.get(f)
            if r and r["changed"]:
                changes[f] = serialize_tags(f, app.file_contents[f], r["new"])
        if not changes:
            messagebox.showinfo("Singer Tag", "Nothing to change for the selected files.", parent=self.win)
            return

        removing = self.var_action.get() == "remove"
        self.win.destroy()
        verb = "Removed" if removing else "Added"
        prep = "from" if removing else "to"
        app.finish_edit(
            "Singer Tag Removed" if removing else "Singer Tag Added",
            lambda n: f"{verb} '{tag}' {prep} {n} file(s).",
            changes,
            confirm=False
        )


if __name__ == "__main__":
    root = tk.Tk()
    app = CaptionEditorApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()