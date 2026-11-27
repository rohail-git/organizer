"""Taxonomy mapping between C:\\Backups\\Pictures folders, Danbooru tags, and filenames."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

IGNORED_QUALIFIERS = {
    "cosplay",
    "swimsuit",
    "summer",
    "alter",
    "young",
    "adult",
    "bride",
    "1st_costume",
    "2nd_costume",
    "3rd_costume",
    "casual",
    "maid",
    "bunny",
    "school_uniform",
    "original",
    "character",
    "series",
    "ver",
    "version",
    "outfit",
    "costume",
    "fanart",
    "nsfw",
}

FRANCHISE_ALIASES: dict[str, str] = {
    "nier automata": "nier",
    "nier replicant": "nier",
    "one punch man": "one punch man",
    "dc comics": "dc",
    "marvel comics": "marvel",
    "marvel cinematic universe": "marvel",
    "spider man": "marvel",
    "x men": "marvel",
    "avengers": "marvel",
    "batman": "dc",
    "superman": "dc",
    "justice league": "dc",
    "teen titans": "dc",
    "honkai star rail": "honkai star rail",
    "honkai impact 3rd": "honkai",
    "boku no hero academia": "my hero academia",
    "fullmetal alchemist": "full metal alchemist",
    "teenage mutant ninja turtles": "ninja turtles",
    "tmnt": "ninja turtles",
    "dexter s laboratory": "dexter s lab",
    "sono bisque doll wa koi wo suru": "my dress up darling",
    "dungeon meshi": "delicious in dungeon",
    "seitokai ni mo ana wa aru": "even the student council has its holes",
    "the king of fighters": "king of fighters",
    "garou densetsu": "fatal fury",
    "neon genesis evangelion": "evangelion",
    "dragon ball z": "dragon ball",
    "dragon ball super": "dragon ball",
    "dragon ball gt": "dragon ball",
    "the legend of zelda": "zelda",
    "pocket monsters": "pokemon",
    "naruto shippuden": "naruto",
    "boruto": "naruto",
    "shingeki no kyojin": "attack on titan",
    "kimetsu no yaiba": "demon slayer",
    "sousou no frieren": "frieren",
    "kono subarashii sekai ni shukufuku wo": "konosuba",
    "girls frontline": "girls frontline",
    "grand theft auto": "grand theft auto",
    "gta": "grand theft auto",
    "baldurs gate": "baldur s gate",
    "baldur s gate 3": "baldur s gate",
    "street fighter 6": "street fighter",
    "resident evil": "resident evil",
    "biohazard": "resident evil",
    "wuthering waves": "wuthering waves",
    "zenless zone zero": "zenless zone zero",
    "genshin impact": "genshin impact",
    "fate grand order": "fate",
    "fate stay night": "fate",
    "cyberpunk edgerunners": "cyberpunk",
    "cyberpunk 2077": "cyberpunk",
    "overwatch 2": "overwatch",
    "the witcher": "witcher",
    "sonic the hedgehog": "sonic",
    "super mario": "mario",
    "powerpuff girls": "powerpuff girls",
    "doa": "dead or alive",
    "dead or alive": "dead or alive",
    "kancolle": "kantai collection",
    "kantai collection": "kantai collection",
    "ff14": "final fantasy",
    "final fantasy xiv": "final fantasy",
}

CHARACTER_ALIASES: dict[str, list[str]] = {
    "chi chi": ["chichi", "chi chi"],
    "han juri": ["juri", "han juri"],
    "juri": ["juri", "han juri"],
    "nico robin": ["robin", "nico robin"],
    "tohsaka rin": ["rin", "tohsaka rin"],
    "felicia hardy": ["black cat", "felicia hardy"],
    "black cat": ["black cat", "felicia hardy"],
    "jessica drew": ["spider woman", "jessica drew"],
    "spider woman": ["spider woman", "jessica drew"],
    "kara zor el": ["supergirl", "kara"],
    "supergirl": ["supergirl", "kara"],
    "diana prince": ["wonder woman", "diana"],
    "wonder woman": ["wonder woman", "diana"],
    "barbara gordon": ["batgirl", "oracle"],
    "selina kyle": ["catwoman", "selina"],
    "karen starr": ["power girl"],
    "wanda maximoff": ["scarlet witch", "wanda"],
    "natasha romanoff": ["black widow"],
    "gwen stacy": ["spider gwen", "gwen stacy"],
    "mary jane watson": ["mary jane", "mj"],
    "pamela isley": ["poison ivy"],
    "harleen quinzel": ["harley quinn"],
    "rachel roth": ["raven"],
    "koriand r": ["starfire"],
    "anna marie": ["rogue"],
    "ororo munroe": ["storm"],
    "susan storm": ["invisible woman", "sue storm"],
    "carol danvers": ["captain marvel", "ms marvel"],
    "kamala khan": ["ms marvel"],
    "april o neil": ["april"],
    "cindy moon": ["silk"],
    "june moone": ["enchantress"],
    "dexter s mom": ["dexter s mom", "dexter mom"],
    "inoue orihime": ["orihime"],
    "kuchiki rukia": ["rukia"],
    "matsumoto rangiku": ["rangiku"],
    "shihouin yoruichi": ["yoruichi"],
    "haruno sakura": ["sakura"],
    "hyuuga hinata": ["hinata"],
    "uzumaki kushina": ["kushina"],
    "kitagawa marin": ["marin"],
    "remilia scarlet": ["remilia"],
    "frieren": ["frieren"],
    "2b": ["2b"],
    "a2": ["a2"],
    "ada wong": ["ada"],
    "jill valentine": ["jill"],
    "claire redfield": ["claire"],
    "ashley graham": ["ashley"],
    "sherry birkin": ["sherry"],
    "grace ashcroft": ["grace"],
    "mai shiranui": ["mai"],
    "chun li": ["chun li", "chunli"],
    "cammy white": ["cammy"],
    "jane doe": ["jane"],
    "nicole demara": ["nicole"],
    "zhu yuan": ["zhu yuan"],
    "hoshimi miyabi": ["miyabi"],
    "ellen joe": ["ellen"],
    "burnice white": ["burnice"],
    "anby demara": ["anby"],
    "sara bellum": ["ms bellum", "sara bellum"],
    "ms bellum": ["ms bellum"],
    "satomi": ["satomi"],
    "hisako": ["hisako"],
    "komaro": ["komaro"],
    "mayuki": ["mayuki"],
}

TAG_TO_FOLDER_OVERRIDES: dict[str, str] = {
    "han_juri": "Juri Street Fighter",
    "nico_robin": "Robin One Piece",
    "tohsaka_rin": "Rin Fate",
}

ACRONYM_TOKENS = {
    "dc": "DC",
    "2b": "2B",
    "a2": "A2",
    "9s": "9S",
    "eva": "EVA",
    "zzz": "ZZZ",
    "mha": "MHA",
    "edi": "EDI",
    "irl": "IRL",
    "gta": "GTA",
    "tmnt": "TMNT",
    "ff7": "FF7",
    "ffvii": "FFVII",
    "re": "RE",
    "x": "X",
    "s": "'s",
}

LOWER_PARTICLES = {"of", "the", "and", "in", "on", "at", "to", "a", "an", "for", "no", "wa", "ni", "wo"}
GENERIC_HINT_TOKENS = {
    "marvel",
    "dc",
    "comics",
    "anime",
    "manga",
    "character",
    "sheet",
    "beachwear",
    "swimsuit",
    "main",
    "inks",
    "facsimile",
    "orig",
    "uncensored",
    "web",
    "dl",
    "jpn",
    "aac2",
    "h264",
    "msubs",
    "toonshub",
    "snapshot",
    "1080p",
    "720p",
    "4k",
    "hd",
    "hq",
    "art",
    "illustration",
    "cover",
    "variant",
    "edition",
    "series",
    "tag",
    "x",
    "the",
    "and",
    "of",
    "in",
    "has",
    "its",
}

_OPAQUE_FILENAME_RE = re.compile(
    r"^(_twitter_|\[twitter\]|RDT_|YTDown|[A-Za-z0-9_-]{15}(\s*\(\d+\))?$|^[0-9a-f]{24,}$|^\d+([m_ -]*\d*)?(\(\d+\))?$)",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    """Normalize text to lowercase alphanumeric words separated by single spaces."""
    s = text.lower().replace("'", " ").replace("’", " ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def _canonical_franchise(raw_qual: str) -> str:
    n = _norm(raw_qual)
    return FRANCHISE_ALIASES.get(n, n)


def _title_token(tok: str, is_first: bool) -> str:
    low = tok.lower()
    if low in ACRONYM_TOKENS and low != "s":
        return ACRONYM_TOKENS[low]
    if not is_first and low in LOWER_PARTICLES:
        return low
    return low.capitalize()


def _format_title(raw: str) -> str:
    # Preserve apostrophe-s cleanly like Dexter's
    cleaned = raw.replace("_", " ").replace(":", " ").strip()
    cleaned = re.sub(r'[<>:"/\\|?*]', "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    out = []
    for i, w in enumerate(words):
        if "'" in w:
            parts = w.split("'")
            head = _title_token(parts[0], is_first=(i == 0))
            tail = "'".join(p.lower() if p.lower() in {"s", "t", "ll", "re", "ve"} else p.capitalize() for p in parts[1:])
            out.append(f"{head}'{tail}")
        elif "-" in w:
            parts = w.split("-")
            out.append("-".join(_title_token(p, is_first=True) for p in parts if p))
        else:
            out.append(_title_token(w, is_first=(i == 0)))
    return " ".join(out)


def split_danbooru_tag(tag: str) -> tuple[str, str]:
    """Split a Danbooru character tag into `(base_name, franchise_qualifier)`."""
    t = tag.strip()
    while True:
        m = re.match(r"^(.*?)_\(([^()]+)\)$", t)
        if not m:
            break
        base, qual = m.group(1), m.group(2)
        if qual.lower() in IGNORED_QUALIFIERS or qual.lower().startswith("cosplay"):
            t = base
        else:
            return base, qual
    return t, ""


@dataclass
class FolderEntry:
    name: str
    norm_name: str
    tokens: list[str]
    file_count: int
    is_character_folder: bool


class FolderTaxonomy:
    """Maps Danbooru character tags and descriptive filenames to Pictures folders."""

    def __init__(self, entries: list[FolderEntry], umbrella_norms: set[str]):
        self.entries = entries
        self.all_folders = [e.name for e in entries]
        self.character_folders = [e.name for e in entries if e.is_character_folder]
        self.umbrella_norms = umbrella_norms

        self._by_norm: dict[str, str] = {}
        self._by_first_token: dict[str, list[FolderEntry]] = {}
        self._by_any_token: dict[str, list[FolderEntry]] = {}

        for e in entries:
            low_name = e.name.lower()
            if not low_name.endswith(" tag") and "crossovers" not in low_name and low_name != "anime":
                self._by_norm.setdefault(e.norm_name, e.name)
            if e.is_character_folder and e.tokens:
                self._by_first_token.setdefault(e.tokens[0], []).append(e)
                for tok in set(e.tokens):
                    self._by_any_token.setdefault(tok, []).append(e)

    @classmethod
    def from_pictures_dir(cls, pictures_dir: Path) -> "FolderTaxonomy":
        raw_dirs: list[tuple[str, str, int]] = []
        for p in sorted(pictures_dir.iterdir(), key=lambda x: x.name.lower()):
            if not p.is_dir():
                continue
            file_count = sum(1 for f in p.rglob("*") if f.is_file())
            raw_dirs.append((p.name, _norm(p.name), file_count))

        # Identify umbrella franchise folders (exact norm appears as trailing suffix of >= 2 folders)
        all_norms = [n for _, n, _ in raw_dirs if n]
        umbrella_norms: set[str] = set()
        for _, n, _ in raw_dirs:
            if not n:
                continue
            suffix = " " + n
            matches = sum(1 for other in all_norms if other != n and other.endswith(suffix))
            if matches >= 2:
                umbrella_norms.add(n)

        entries: list[FolderEntry] = []
        for name, norm_name, file_count in raw_dirs:
            low = name.lower()
            excluded = (
                file_count == 0
                or low.endswith(" tag")
                or "crossovers" in low
                or low == "anime"
                or norm_name in umbrella_norms
            )
            entries.append(
                FolderEntry(
                    name=name,
                    norm_name=norm_name,
                    tokens=norm_name.split(),
                    file_count=file_count,
                    is_character_folder=not excluded,
                )
            )
        return cls(entries=entries, umbrella_norms=umbrella_norms)

    def _candidate_names_for_base(self, base_norm: str) -> list[str]:
        candidates = [base_norm]
        if base_norm in CHARACTER_ALIASES:
            for alias in CHARACTER_ALIASES[base_norm]:
                if alias not in candidates:
                    candidates.append(alias)
        parts = base_norm.split()
        if len(parts) == 2:
            # Handle Japanese Surname GivenName vs GivenName
            swapped = f"{parts[1]} {parts[0]}"
            if swapped in CHARACTER_ALIASES:
                for alias in CHARACTER_ALIASES[swapped]:
                    if alias not in candidates:
                        candidates.append(alias)
            candidates.extend([parts[0], parts[1]])
        elif len(parts) > 2:
            candidates.append(parts[0])
        return candidates

    def match_danbooru_tag(self, tag: str) -> str | None:
        """Map a Danbooru character tag (e.g. `ada_wong` or `black_cat_(marvel)`) to an existing folder."""
        low_tag = tag.strip().lower()
        if low_tag in TAG_TO_FOLDER_OVERRIDES:
            target = TAG_TO_FOLDER_OVERRIDES[low_tag]
            if target in self.all_folders:
                return target
        base_raw, qual_raw = split_danbooru_tag(tag)
        base_norm = _norm(base_raw)
        if not base_norm:
            return None
        qual_norm = _canonical_franchise(qual_raw) if qual_raw else ""

        name_candidates = self._candidate_names_for_base(base_norm)

        # Priority 1: exact folder norm match on base+franchise or base alone
        if qual_norm:
            for cand in name_candidates:
                joined = f"{cand} {qual_norm}".strip()
                if joined in self._by_norm:
                    return self._by_norm[joined]
        for cand in name_candidates:
            if cand in self._by_norm:
                return self._by_norm[cand]

        # Note: match against all non-Tag/non-Crossovers/non-Anime/non-Umbrella folders (even if currently empty)
        def _is_target_char_folder(e: FolderEntry) -> bool:
            low_name = e.name.lower()
            return (
                not low_name.endswith(" tag")
                and "crossovers" not in low_name
                and low_name != "anime"
                and e.norm_name not in self.umbrella_norms
            )

        # Priority 2: character name / first name + matching franchise suffix in character folders
        if qual_norm:
            qual_tokens = set(qual_norm.split())
            for cand in name_candidates:
                cand_tokens = cand.split()
                for e in self.entries:
                    if not _is_target_char_folder(e):
                        continue
                    # Folder starts with candidate tokens and ends/contains franchise tokens
                    if len(e.tokens) >= len(cand_tokens) and e.tokens[: len(cand_tokens)] == cand_tokens:
                        rest_norm = " ".join(e.tokens[len(cand_tokens) :])
                        if rest_norm == qual_norm or (qual_tokens and qual_tokens.issubset(set(e.tokens[len(cand_tokens) :]))):
                            return e.name

        # Priority 3: unambiguous single character folder match on full base / alias (no conflicting franchise)
        for cand in name_candidates:
            cand_tokens = cand.split()
            if not cand_tokens or (len(cand_tokens) == 1 and len(cand_tokens[0]) < 3):
                continue
            matches = [
                e for e in self.entries
                if _is_target_char_folder(e) and len(e.tokens) >= len(cand_tokens) and e.tokens[: len(cand_tokens)] == cand_tokens
            ]
            if len(matches) == 1:
                m = matches[0]
                if not qual_norm:
                    return m.name
                rest = " ".join(m.tokens[len(cand_tokens) :])
                if not rest or rest == qual_norm or set(qual_norm.split()) & set(rest.split()):
                    return m.name

        return None

    def propose_new_folder_name(self, danbooru_tag: str) -> str:
        """Format an unmatched Danbooru character tag into `<Character> <Franchise>` Title Case."""
        base_raw, qual_raw = split_danbooru_tag(danbooru_tag)
        base_norm = _norm(base_raw)
        if base_norm in CHARACTER_ALIASES:
            char_title = _format_title(CHARACTER_ALIASES[base_norm][0])
        else:
            char_title = _format_title(base_raw)

        if qual_raw:
            fran_canon = _canonical_franchise(qual_raw)
            # Use canonical short franchise title when mapped, else format raw qualifier
            fran_title = _format_title(fran_canon if fran_canon else qual_raw)
            if fran_title and fran_title.lower() not in char_title.lower():
                return f"{char_title} {fran_title}".strip()
        return char_title

    def match_filename_hint(self, filename: str) -> tuple[str | None, float, str]:
        """Match descriptive filenames (ignoring opaque social/ID filenames) to existing character folders."""
        stem = Path(filename).stem
        if _OPAQUE_FILENAME_RE.match(stem):
            return None, 0.0, ""

        # Strip leading 16-digit timestamp / board post prefix
        cleaned = re.sub(r"^\d{15,17}\s+", "", stem)
        cleaned = re.sub(r"^\d{5,8}\s*-\s*", "", cleaned)
        norm_file = _norm(cleaned)
        if not norm_file:
            return None, 0.0, ""

        file_tokens = [t for t in norm_file.split() if t not in GENERIC_HINT_TOKENS]
        if not file_tokens:
            return None, 0.0, ""
        file_token_set = set(file_tokens)
        raw_file_set = set(norm_file.split())
        file_umbrellas = raw_file_set & self.umbrella_norms

        # Direct substring match for multi-word character folder names (e.g. "Black Cat Marvel", "Poison Ivy")
        best_folder: str | None = None
        best_score = 0.0
        best_reason = ""

        padded_norm = f" {norm_file} "
        for e in self.entries:
            if not e.is_character_folder or len(e.tokens) == 0:
                continue
            # Skip if filename explicitly names a different umbrella franchise (e.g. DC vs Marvel)
            if file_umbrellas and not (file_umbrellas & set(e.tokens)):
                folder_umbrellas = set(e.tokens) & self.umbrella_norms
                if folder_umbrellas:
                    continue

            # If folder has >=2 tokens and isn't an umbrella folder, require its character-leading token
            # (or alias) to be present unless it is the ONLY folder with that franchise suffix.
            if len(e.tokens) >= 2 and f" {e.norm_name} " in padded_norm:
                score = 0.70 if e.norm_name in self.umbrella_norms else 0.95
                if score > best_score:
                    best_score = score
                    best_folder = e.name
                    best_reason = f"exact folder phrase '{e.name}' in filename"
                continue

            # Token overlap score
            meaningful_folder = [t for t in e.tokens if t not in GENERIC_HINT_TOKENS and len(t) >= 3]
            if not meaningful_folder:
                continue
            overlap = [t for t in meaningful_folder if t in file_token_set]
            if not overlap:
                continue

            # Guard: do not let franchise-only tokens (missing character's first token e.tokens[0])
            # arbitrarily match the first alphabetical character folder of a multi-character franchise!
            lead_tok = e.tokens[0]
            if lead_tok not in raw_file_set and lead_tok not in file_token_set:
                continue

            if len(overlap) >= 2 and len(overlap) == len(meaningful_folder):
                score = 0.96
                if score > best_score:
                    best_score = score
                    best_folder = e.name
                    best_reason = f"matched all folder tokens {overlap}"
            elif len(overlap) >= 2:
                score = 0.87
                if score > best_score:
                    best_score = score
                    best_folder = e.name
                    best_reason = f"matched folder tokens {overlap}"
            elif len(overlap) == 1 and len(overlap[0]) >= 5 and overlap[0] == lead_tok:
                # Unambiguous unique first-token match (only 1 character folder starts with this token)
                same_first = self._by_first_token.get(overlap[0], [])
                if len(same_first) == 1:
                    extra = [t for t in e.tokens[1:] if t in raw_file_set]
                    score = 0.90 if extra else 0.78
                    if score > best_score:
                        best_score = score
                        best_folder = e.name
                        best_reason = f"unique character token '{overlap[0]}'" + (f" + {extra}" if extra else "")

        return best_folder, best_score, best_reason

    def detect_filename_franchise(self, filename: str) -> str | None:
        """Return a multi-character franchise phrase explicitly named in an anime/series filename."""
        stem = Path(filename).stem
        if _OPAQUE_FILENAME_RE.match(stem):
            return None
        norm_file = _norm(stem)
        padded = f" {norm_file} "
        for fran in sorted(self.umbrella_norms, key=len, reverse=True):
            if len(fran.split()) >= 2 and f" {fran} " in padded:
                return fran
        return None
