import argparse
import sqlite3
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "db.sqlite3"
PHOTOS_DIR = BASE_DIR / "static" / "photos"
COOKIDOO_RECIPE_URL = "https://cookidoo.pl/recipes/recipe/pl/r{}"
REQUEST_DELAY_SECONDS = 0.5
REQUEST_TIMEOUT_SECONDS = 20


class RecipeImageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.image_url: Optional[str] = None

    def handle_starttag(
        self, tag: str, attrs: List[Tuple[str, Optional[str]]]
    ) -> None:
        if tag != "img":
            return

        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if "recipe-card__image" not in classes:
            return

        self.image_url = attributes.get("src")
        if not self.image_url:
            srcset = attributes.get("srcset")
            if srcset:
                candidates = srcset.split(",", 1)[0].strip().split()
                if candidates:
                    self.image_url = candidates[0]


def get_cookidoo_image_url(recipe_id: int) -> str:
    page_url = COOKIDOO_RECIPE_URL.format(recipe_id)
    request = Request(
        page_url,
        headers={"User-Agent": "Cookbook recipe photo downloader"},
    )
    with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        html = response.read().decode("utf-8", errors="replace")

    parser = RecipeImageParser()
    parser.feed(html)
    if not parser.image_url:
        raise ValueError("nie znaleziono obrazu recipe-card__image")

    return urljoin(page_url, parser.image_url)


def download_photo(recipe_id: int, destination: Path) -> None:
    image_url = get_cookidoo_image_url(recipe_id)
    request = Request(
        image_url,
        headers={"User-Agent": "Cookbook recipe photo downloader"},
    )
    with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        image_data = response.read()

    if not image_data.startswith(b"\xff\xd8\xff"):
        raise ValueError("pobrany plik nie jest obrazem JPEG")

    destination.write_bytes(image_data)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Pobiera zdjęcia przepisów Cookidoo z bazy Cookbook."
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=REQUEST_DELAY_SECONDS,
        help=f"przerwa między przepisami w sekundach (domyślnie: {REQUEST_DELAY_SECONDS})",
    )
    args = parser.parse_args()
    if args.delay < 0:
        parser.error("--delay nie może być ujemne")

    if not DATABASE_PATH.is_file():
        raise FileNotFoundError(f"Nie znaleziono bazy danych: {DATABASE_PATH}")

    with sqlite3.connect(DATABASE_PATH) as connection:
        recipe_ids = [
            row[0]
            for row in connection.execute(
                "SELECT file FROM Cookbook_app_recipe ORDER BY id"
            )
        ]

    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    skipped = 0
    failed = 0

    for index, recipe_id in enumerate(recipe_ids):
        destination = PHOTOS_DIR / f"r{recipe_id}.jpg"
        if destination.exists():
            skipped += 1
            continue

        try:
            download_photo(recipe_id, destination)
            downloaded += 1
            print(f"Pobrano {destination.name}")
        except (URLError, TimeoutError, OSError, ValueError) as error:
            failed += 1
            print(f"Błąd dla r{recipe_id}: {error}", file=sys.stderr)

        if index < len(recipe_ids) - 1 and args.delay:
            time.sleep(args.delay)

    print(
        f"Zakończono: pobrano {downloaded}, pominięto {skipped}, "
        f"błędów {failed} z {len(recipe_ids)} przepisów."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
