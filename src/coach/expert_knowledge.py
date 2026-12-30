from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_REGISTRY_PATH = ROOT / "config" / "experts_registry.json"
MAX_PRIVATE_FILE_BYTES = 256 * 1024
MAX_PRIVATE_FILES = 50
MAX_PRIVATE_SNIPPET_CHARS = 280

_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)


def _strip_control_and_bidi(text: str, *, preserve_newlines: bool = False) -> str:
    """Strip ANSI escape sequences, C0/C1 control chars, and Unicode Cc/Cf BiDi chars."""
    cleaned = _ANSI_ESCAPE_RE.sub("", str(text or ""))
    out_chars: list[str] = []
    for ch in cleaned:
        if preserve_newlines and ch in ("\n", "\r"):
            out_chars.append(ch)
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        out_chars.append(ch)
    return "".join(out_chars)


def _is_reparse_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _tokenize(text: str) -> set[str]:
    return {tok for tok in _norm(text).split() if len(tok) >= 3}


class ExpertKnowledgeBase:
    """Grounded public Master tips + runtime-only sandboxed local private coaching notes."""

    def __init__(
        self,
        registry_path: Path | None = None,
        private_notes_dir: Path | None = None,
        active_format_id: str = "standard_2026_27",
    ) -> None:
        self.registry_path = registry_path if registry_path is not None else DEFAULT_REGISTRY_PATH
        self.active_format_id = str(active_format_id or "standard_2026_27")
        self.experts: list[dict[str, Any]] = []
        self.public_tips: list[dict[str, Any]] = []

        reg_root = self.registry_path.parent.parent.resolve()
        if self.registry_path.is_file() and not _is_reparse_link(self.registry_path):
            raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
            self.experts = list(raw.get("experts") or [])
            self.public_tips = [
                t
                for t in (raw.get("tips") or [])
                if str(t.get("format", self.active_format_id)) in ("all", self.active_format_id)
            ]
            cfg_notes_rel = str(raw.get("private_notes_dir") or "private_notes/")
            candidate_dir = reg_root / cfg_notes_rel
            try:
                resolved_cand = candidate_dir.resolve()
                if (
                    not _is_reparse_link(candidate_dir)
                    and resolved_cand.is_relative_to(reg_root)
                    and resolved_cand != reg_root
                ):
                    default_notes_dir: Path | None = candidate_dir
                else:
                    default_notes_dir = None
            except OSError:
                default_notes_dir = None
        else:
            default_notes_dir = ROOT / "private_notes"

        self.private_notes_dir = (
            private_notes_dir if private_notes_dir is not None else default_notes_dir
        )

    def _read_private_snippets(self) -> list[dict[str, Any]]:
        """Read local private notes strictly in-memory; never persist or follow links."""
        notes_dir = self.private_notes_dir
        if notes_dir is None or not notes_dir.exists() or _is_reparse_link(notes_dir):
            return []
        try:
            resolved_root = notes_dir.resolve()
        except OSError:
            return []
        if not resolved_root.is_dir():
            return []

        entries: list[Path] = []
        try:
            candidates = sorted(resolved_root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return []

        for item in candidates:
            if len(entries) >= MAX_PRIVATE_FILES:
                break
            name = item.name
            if name.startswith("."):
                continue
            if _is_reparse_link(item):
                continue
            if item.suffix.lower() not in (".md", ".txt"):
                continue
            try:
                resolved_item = item.resolve()
                if not resolved_item.is_relative_to(resolved_root):
                    continue
                st = item.lstat()
            except OSError:
                continue
            if st.st_size > MAX_PRIVATE_FILE_BYTES or st.st_size <= 0:
                continue
            if not resolved_item.is_file():
                continue
            entries.append(resolved_item)

        snippets: list[dict[str, Any]] = []
        for fpath in entries:
            try:
                with open(fpath, "rb") as fh:
                    raw_bytes = fh.read(MAX_PRIVATE_FILE_BYTES)
                text = _strip_control_and_bidi(
                    raw_bytes.decode("utf-8", errors="replace"),
                    preserve_newlines=True,
                )
            except OSError:
                continue
            # Split into concise non-empty paragraphs/bullets
            lines = [re.sub(r"\s+", " ", ln.strip(" -*\t#")) for ln in text.splitlines()]
            cleaned = [_strip_control_and_bidi(ln) for ln in lines if len(ln) >= 12]
            if not cleaned:
                continue
            joined = _strip_control_and_bidi(" ".join(cleaned))[:MAX_PRIVATE_SNIPPET_CHARS].strip()
            safe_fname = _strip_control_and_bidi(fpath.name)
            if joined:
                snippets.append(
                    {
                        "expert": f"Local Private Note ({safe_fname})",
                        "rank_tier": "LOCAL",
                        "topic": "private_note",
                        "advice": joined,
                        "source": "local_private_notes",
                        "date": "",
                        "format": self.active_format_id,
                        "is_private": True,
                    }
                )
        return snippets

    def retrieve_tips(
        self,
        your_archetype: str = "",
        opp_archetype: str = "",
        situation_tags: list[str] | tuple[str, ...] = (),
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Return up to `limit` relevant grounded tips + optional bounded private note snippets."""
        if limit <= 0:
            return []

        your_norm = _norm(your_archetype)
        opp_norm = _norm(opp_archetype)
        query_tokens = _tokenize(your_archetype) | _tokenize(opp_archetype)
        tag_set = {_norm(t) for t in (situation_tags or ()) if str(t).strip()}
        for t in tag_set:
            query_tokens |= _tokenize(t)

        scored: list[tuple[float, int, dict[str, Any]]] = []
        for idx, tip in enumerate(self.public_tips):
            score = 1.0 if str(tip.get("rank_tier", "A")) == "S" else 0.6
            arch_list = [_norm(a) for a in (tip.get("archetypes") or [])]
            tip_tags = {_norm(t) for t in (tip.get("tags") or [])}

            if your_norm and any(a != "all" and (a in your_norm or your_norm in a) for a in arch_list):
                score += 4.5
            if opp_norm and any(a != "all" and (a in opp_norm or opp_norm in a) for a in arch_list):
                score += 3.5
            if "all" in arch_list:
                score += 1.0

            overlap_tags = len(tag_set & tip_tags)
            score += 2.2 * overlap_tags

            adv_tokens = _tokenize(str(tip.get("advice", "")))
            score += 0.4 * len(query_tokens & adv_tokens)

            scored.append(
                (
                    score,
                    -idx,
                    {
                        "expert": str(tip.get("expert", "Master")),
                        "rank_tier": str(tip.get("rank_tier", "A")),
                        "topic": str(tip.get("topic", "strategy")),
                        "advice": str(tip.get("advice", "")),
                        "source": str(tip.get("source", "")),
                        "date": str(tip.get("date", "")),
                        "format": str(tip.get("format", self.active_format_id)),
                        "is_private": False,
                    },
                )
            )

        private_snippets = self._read_private_snippets()
        for idx, snip in enumerate(private_snippets):
            adv_tokens = _tokenize(snip["advice"]) | _tokenize(snip["expert"])
            overlap = len(query_tokens & adv_tokens)
            # Unrelated private notes (overlap == 0) stay < 1.0 so they never outscore public tips
            p_score = 0.5 if overlap == 0 else (2.5 + 1.5 * overlap)
            scored.append((p_score, -(1000 + idx), snip))

        scored.sort(key=lambda item: (-item[0], -item[1]))
        selected = [item[2] for item in scored[:limit]]
        if limit >= 2 and private_snippets and not any(t.get("is_private") for t in selected):
            best_priv: dict[str, Any] | None = None
            best_ov = 0
            for snip in private_snippets:
                ov = len(query_tokens & (_tokenize(snip["advice"]) | _tokenize(snip["expert"])))
                if ov > best_ov:
                    best_ov = ov
                    best_priv = snip
            if best_priv is not None and best_ov >= 1:
                selected = selected[: limit - 1] + [best_priv]
        return selected
