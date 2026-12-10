import argparse
import json
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup


BASE_URL = "https://em-canada.com/"
AREAS = ("TO", "MO", "CA", "BA", "VA", "VI", "YY")
POST_URL = re.compile(r"https://em-canada\.com/classified/(\d+)")
USER_AGENT = "LisaJobSearch/0.1 (e-Maple public hiring listings)"


def parse_listings(html):
    page = BeautifulSoup(html, "html.parser")
    if not page.select_one('form[role="search"] input[name="cat"][value="WO"]'):
        raise ValueError("expected the e-Maple hiring search page")

    urls = []
    for card in page.select("a.item-card[href]"):
        url = urljoin(BASE_URL, card["href"])
        if POST_URL.fullmatch(url) and card.select_one(".cat-WO"):
            urls.append(url)

    if not urls and "条件に合う広告はありません。" not in page.get_text():
        raise ValueError("hiring search page has no recognizable job posts")

    return urls, page.select_one('a[rel="next"]') is not None


def field_text(element):
    if element is None:
        return None
    return element.get_text(" ", strip=True) or None


def parse_post(html, url):
    page = BeautifulSoup(html, "html.parser")
    article = page.select_one("main article:has(.cat-WO)")
    if article is None:
        raise ValueError("expected an e-Maple hiring post")

    title = article.select_one("p.break-words.text-lg")
    if title is None:
        raise ValueError("post title field is missing")

    fields = {
        field_text(label): field_text(label.find_next_sibling("dd"))
        for label in article.select("dl > dt")
    }
    body = article.select_one(".whitespace-pre-line")
    if body is not None:
        for line_break in body.find_all("br"):
            line_break.replace_with("\n")
        description = "\n".join(line.rstrip() for line in body.get_text().splitlines()).strip()
    else:
        description = ""

    return {
        "id": POST_URL.fullmatch(url).group(1),
        "url": url,
        "title": field_text(title),
        "area": field_text(article.select_one(".area-badge")),
        "category": field_text(article.select_one(".cat-badge")),
        "subcategory": field_text(article.select_one(".cat-badge + span.text-stone-500")),
        "posted_by": fields.get("投稿者"),
        "updated_at": fields.get("更新日"),
        "contact": fields.get("連絡先"),
        "description": description or None,
    }


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=20) as response:
        return response.read().decode("utf-8")


def scrape(area, keyword, pages, limit):
    search = {"cat": "WO"}
    if area:
        search["area"] = area
    if keyword:
        search["keyword"] = keyword

    jobs = []
    seen = set()
    page_number = 1
    while True:
        list_url = BASE_URL + "?" + urlencode({**search, "page": page_number})
        urls, has_next_page = parse_listings(fetch(list_url))
        new_urls = [url for url in dict.fromkeys(urls) if url not in seen]
        if not new_urls and has_next_page:
            raise ValueError(f"page {page_number} has a next page but no new job posts")

        for url in new_urls:
            seen.add(url)
            time.sleep(1)
            try:
                jobs.append(parse_post(fetch(url), url))
            except HTTPError as error:
                if error.code not in (404, 410):
                    raise
                print(f"Post no longer available: {url}", file=sys.stderr)
            except ValueError as error:
                raise ValueError(f"{url}: {error}") from error
            if len(jobs) == limit:
                return jobs

        if not has_next_page or page_number == pages:
            return jobs
        page_number += 1
        time.sleep(1)


def positive_integer(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main():
    parser = argparse.ArgumentParser(description="Read full job posts from e-Maple Canada.")
    parser.add_argument("--area", choices=AREAS, type=str.upper, help="filter by area code")
    parser.add_argument("--keyword", help="filter using e-Maple's keyword search")
    pagination = parser.add_mutually_exclusive_group()
    pagination.add_argument("--pages", type=positive_integer, default=1, help="listing pages to read (default: 1)")
    pagination.add_argument("--all-pages", action="store_true", help="read every result page")
    parser.add_argument("--limit", type=positive_integer, help="maximum number of job posts to read")
    args = parser.parse_args()

    pages = None if args.all_pages else args.pages
    try:
        jobs = scrape(args.area, args.keyword, pages, args.limit)
    except (URLError, OSError, ValueError) as error:
        parser.exit(1, f"e-Maple scrape failed: {error}\n")
    json.dump(jobs, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
