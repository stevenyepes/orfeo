"""List English words that sound close to "Orfeo", for the adversarial negatives.

Runs in the *train* venv, from the work directory. openWakeWord's own
generate_adversarial_texts() needs "orfeo" in CMUdict (it is not) or falls back to a
DeepPhonemizer checkpoint; here the ARPAbet is written by hand instead and the same
phoneme-replacement search is run against CMUdict.

    python adversarial.py data/adversarial_en.txt
"""

import argparse
import logging
import re
import sys
from pathlib import Path

import pronouncing
from openwakeword.data import phoneme_replacement

# or-FAY-oh and OR-fee-oh, the two English readings.
TARGETS = ["AO R F EY OW", "AO R F IY OW"]
VOWELS = frozenset(
    {"AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY", "OW", "OY", "UH", "UW"}
)

log = logging.getLogger("adversarial")


def neighbours(arpabet: str) -> set[str]:
    phones = [p + "[012]" if p in VOWELS else p for p in arpabet.split()]
    exact = re.compile("^" + " ".join(phones) + "$")
    queries = phoneme_replacement(phones, max_replace=len(phones) - 2, replace_char="(.){1,3}")
    words = set()
    for query in queries:
        for word in pronouncing.search("^" + query + "$"):
            if not any(exact.match(p) for p in pronouncing.phones_for_word(word)):
                words.add(word.lower())
    return words


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    words: set[str] = set()
    for target in TARGETS:
        found = neighbours(target)
        log.info("%s: %d neighbours", target, len(found))
        words |= found
    words = {w for w in words if re.fullmatch(r"[a-z']+", w) and not w.startswith("orfe")}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(f"{w}\n" for w in sorted(words)))
    log.info("wrote %d words to %s", len(words), args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
