#!/usr/bin/env python3
"""Five kanji a day, optionally from your own study list."""

if __name__ == "__main__":
    from settings import use_local_venv

    use_local_venv()

import argparse
import random
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bon import Bon, options


@dataclass(frozen=True)
class Card:
    number: str
    kanji: str
    word: str
    reading: str
    meaning: str
    sentence: str
    translation: str
    kana: str = ""


def load_deck(path):
    deck = {}
    for number, line in enumerate(
        path.read_text(encoding="utf-8-sig").splitlines(), 1
    ):
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("|")
        if len(fields) not in (7, 8):
            raise ValueError(f"{path}, line {number}: expected 7 or 8 fields")
        card = Card(*fields)
        if (
            card.kanji in deck
            or card.kanji not in card.word
            or card.word not in card.sentence
        ):
            raise ValueError(f"{path}, line {number}: check this card")
        deck[card.kanji] = card
    return deck


def choose_cards(deck, args):
    keys = list(deck)
    if args.pool or args.only:
        raw = args.only or args.pool.read_text(encoding="utf8")
        chars = list(
            dict.fromkeys(c for c in raw if "\u3400" <= c <= "\u9fff")
        )
        missing = "".join(c for c in chars if c not in deck)
        if missing:
            print("Missing from the deck:", missing)
        keys = [c for c in chars if c in deck]
    if len(keys) < 5 or (args.only and len(keys) != 5):
        raise ValueError("Select five kanji from the deck.")
    if args.set is not None:
        if args.set < 1 or 5 * (args.set - 1) >= len(keys):
            raise ValueError("Set number out of range")
        offset = (args.set - 1) * 5
    else:
        if not args.only and not args.pool:
            random.Random(64).shuffle(keys)
        offset = 5 * (args.day - date(2026, 12, 30)).days % len(keys)
    chosen = (keys * 2)[offset : offset + 5]
    return [deck[key] for key in chosen]


def handout(cards, day):
    page = Bon("KANJI   /   " + day.strftime("%d.%m.%Y"))
    for card in cards:
        title = f"{card.kanji}　{card.word}   #{card.number}"
        page.line(title, 32, jp=True)
        page.line(card.sentence, 23, jp=True)
        page.rule()
    page.line("Readings and meanings", 20, bold=True)
    for card in cards:
        page.line(f"{card.kanji}   {card.reading}", 22, jp=True)
        if card.kana:
            page.line(card.kana, 22, jp=True)
        page.line(f"{card.meaning}  ·  {card.translation}", 17)
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options(parser)
    parser.add_argument(
        "--pool",
        type=Path,
        help="UTF-8 study list in your preferred order",
    )
    parser.add_argument(
        "--deck",
        type=Path,
        default=Path(__file__).with_suffix(".txt"),
        help="path to the kanji deck",
    )
    parser.add_argument(
        "--day",
        type=date.fromisoformat,
        default=datetime.now(ZoneInfo("Europe/Berlin")).date(),
        help="study date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--set",
        type=int,
        help="select a group of five in deck order, starting at 1",
    )
    parser.add_argument("--only", help="choose exactly five kanji")
    args = parser.parse_args()
    try:
        deck = load_deck(args.deck)
        cards = choose_cards(deck, args)
        handout(cards, args.day).output(args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
