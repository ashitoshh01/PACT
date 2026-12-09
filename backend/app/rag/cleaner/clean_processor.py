from __future__ import annotations

import re
from typing import Any

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]+")


class CleanProcessor:
    """Dify CleanProcessor adapted with PACT zero-width / bidi sanitization."""

    @classmethod
    def clean(
        cls,
        text: str,
        process_rule: dict[str, Any] | None = None,
        *,
        strip_zero_width: bool = True,
    ) -> str:
        s = text or ""
        s = re.sub(r"<\|", "<", s)
        s = re.sub(r"\|>", ">", s)
        s = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", s)
        s = s.replace("\ufffe", "")

        if strip_zero_width:
            s = _ZERO_WIDTH_RE.sub("", s)

        rules = (process_rule or {}).get("rules") if process_rule and "rules" in process_rule else (process_rule or {})
        pre_rules = rules.get("pre_processing_rules") if isinstance(rules, dict) else None
        if isinstance(pre_rules, list):
            for rule in pre_rules:
                if not isinstance(rule, dict) or not rule.get("enabled"):
                    continue
                rid = rule.get("id")
                if rid == "remove_extra_spaces":
                    s = re.sub(r"\n{3,}", "\n\n", s)
                    s = re.sub(r"[\t\f\r\x20\u00a0\u1680\u180e\u2000-\u200a\u202f\u205f\u3000]{2,}", " ", s)
                elif rid == "remove_urls_emails":
                    md_links: list[tuple[str, str, str]] = []

                    def _keep_link(m: re.Match[str]) -> str:
                        ph = f"__MD_PH_{len(md_links)}__"
                        md_links.append(("link", m.group(1), m.group(2)))
                        return ph

                    def _keep_img(m: re.Match[str]) -> str:
                        ph = f"__MD_PH_{len(md_links)}__"
                        md_links.append(("image", m.group(1), m.group(2)))
                        return ph

                    s = re.sub(r"\[([^\]]*)\]\((https?://[^)]+)\)", _keep_link, s)
                    s = re.sub(r"!\[([^\]]*)\]\((https?://[^)]+)\)", _keep_img, s)
                    s = re.sub(r"([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)", "", s)
                    s = re.sub(r"https?://\S+", "", s)
                    for idx, (kind, label, url) in enumerate(md_links):
                        ph = f"__MD_PH_{idx}__"
                        s = s.replace(ph, f"[{label}]({url})" if kind == "link" else f"![{label}]({url})")
        return s.strip()

    @staticmethod
    def has_zero_width(text: str) -> bool:
        return bool(_ZERO_WIDTH_RE.search(text or ""))
