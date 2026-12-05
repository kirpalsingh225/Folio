"""Local passage retrieval over the whole extracted page, without model calls."""

import math
import re
from collections import Counter


STOP_WORDS = frozenset(
    "a an and are as at be by for from how in is it of on or that the this to was were what when where which who with".split()
)


def terms(text):
    return [word for word in re.findall(r"\w+", text.casefold()) if word not in STOP_WORDS]


class WebDocument:
    """Retain all extracted text; response limits never destroy the cached document.

    Small overlapping passages fit a three-page tool response even for Unicode.
    Offsets are Python character offsets into the retained extraction, not raw HTML.
    """

    def __init__(self, text):
        self.text = text.strip()
        self.passages = []
        self.seen = set()
        start = 0
        while start < len(self.text):
            fragment = self.text[start : start + 512].encode("utf-8")[:512].decode("utf-8", errors="ignore")
            end = start + len(fragment)
            if end < len(self.text):
                boundary = max(fragment.rfind("\n"), fragment.rfind(". "), fragment.rfind(" "))
                if boundary > len(fragment) // 2:
                    end = start + boundary + 1
            self.passages.append({"id": len(self.passages) + 1, "start": start, "end": end})
            if end >= len(self.text):
                break
            overlap = self.text[start:end].encode("utf-8")[-80:].decode("utf-8", errors="ignore")
            start = max(start + 1, end - len(overlap))
        self.counts = [Counter(terms(self.content(p))) for p in self.passages]
        self.frequencies = Counter(term for counts in self.counts for term in counts)
        self.average_length = sum(sum(c.values()) for c in self.counts) / max(1, len(self.counts))

    def content(self, passage):
        return self.text[passage["start"] : passage["end"]]

    def select(self, focus=None, find=None, start_passage=1, passage_ids=None):
        if passage_ids:
            return list(dict.fromkeys(passage_ids)), "selected"
        if find:
            # Escaped regex retains original character offsets for Unicode case-insensitive matches.
            spans = iter(re.finditer(re.escape(find), self.text, re.I))
            match = next(spans, None)
            matches = []
            for passage in self.passages:
                while match and match.end() <= passage["start"]:
                    match = next(spans, None)
                if match and match.start() < passage["end"]:
                    matches.append(passage["id"])
            return matches, "find"
        if focus:
            query = set(terms(focus))
            ranked = []
            count = len(self.passages)
            for passage, frequencies in zip(self.passages, self.counts):
                length = sum(frequencies.values())
                score = 0.0
                for term in query & frequencies.keys():
                    frequency = frequencies[term]
                    inverse = math.log(1 + (count - self.frequencies[term] + 0.5) / (self.frequencies[term] + 0.5))
                    score += (
                        inverse
                        * frequency
                        * 2.2
                        / (frequency + 1.2 * (0.25 + 0.75 * length / max(1, self.average_length)))
                    )
                if focus.casefold() in self.content(passage).casefold():
                    score += 5
                if score:
                    ranked.append((score, passage["id"]))
            return [identifier for _, identifier in sorted(ranked, key=lambda item: (-item[0], item[1]))], "relevant"
        return list(range(start_passage, len(self.passages) + 1)), "sequential"

    def coverage(self, additional=()):
        seen = self.seen | set(additional)
        intervals = sorted((self.passages[i - 1]["start"], self.passages[i - 1]["end"]) for i in seen)
        covered, last = 0, 0
        for start, end in intervals:
            covered += max(0, end - max(start, last))
            last = max(last, end)
        return {"seen_passages": len(seen), "covered_characters": covered, "complete": covered == len(self.text)}
