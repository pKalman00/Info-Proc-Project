import os
import csv
import sys
import json
import gzip
import tempfile
import requests
import urllib.request
from datetime import date
from pathlib import Path
from dotenv import load_dotenv


def init():
    load_dotenv()
    Path("data").mkdir(exist_ok=True)


def load_tmdb_key():
    try:
        key = os.environ["TMDB_API_KEY"]
    except KeyError:
        print("ERROR: TMDB_API_KEY is missing from .env")
        sys.exit(1)

    return key


def load_fred_key():
    try:
        key = os.environ["FRED_API_KEY"]
    except KeyError:
        print("ERROR: FRED_API_KEY is missing from .env")
        sys.exit(1)

    return key


def tmdb_api_call(url_path: str, api_key: str, params: dict = {}):
    base = "https://api.themoviedb.org/3"

    li = []
    for i in params.items():
        li.append("=".join(i))
    params_str = "&".join(li)

    url = base + url_path + "?" + params_str
    try:
        result = requests.get(
            url, params={"api_key": api_key})  # , "language": "en-US"
    except Exception as e:
        print(e)
        sys.exit(1)

    return result


def fred_api_call(series_id: str, aggregation_method: str, api_key: str):
    base = "https://api.stlouisfed.org/fred/series/observations"

    url = base + "?series_id=" + series_id + "&frequency=a&aggregation_method=" + \
        aggregation_method + "&file_type=json&api_key=" + api_key
    try:
        result = requests.get(url)
    except Exception as e:
        print(e)
        sys.exit(1)

    return result


def build_cpi_dict(api_key: str, d: date):
    call = fred_api_call(series_id="CPIAUCNS",
                         aggregation_method="avg", api_key=api_key)
    try:
        observations = call.json().get("observations")
    except Exception as e:
        print(e)
        sys.exit(1)

    cpi = {}
    for i in observations:
        year = int(i["date"][:4])
        if year >= d.year:
            continue
        try:
            value = float(i["value"])
        except ValueError:
            # print(f"Skipping {year}")
            continue
        cpi[year] = value

    return cpi


def get_cpi_coef_dict(d: date):
    cpi_cache = Path("data/cpi_cache.csv")
    # Check if a cache exists
    if cpi_cache.exists():
        with open(cpi_cache, "r", encoding="UTF-8") as f:
            cpi = {
                int(a): float(b)
                for a, b in csv.reader(f)
                if int(a) < d.year
            }
        # TODO check if it is up to date
    else:
        # Build a new one
        cpi = build_cpi_dict(load_fred_key())

        with open(cpi_cache, "w", newline="", encoding="UTF-8") as f:
            csv.writer(f).writerows(cpi.items())

    # convert the funny values to coefficients
    reference = cpi[max(cpi)]
    cpi_coef = {}
    for i, j in cpi.items():
        cpi_coef[i] = round(reference / j, 6)

    return cpi_coef


def get_movie_ids(d: date):
    # TMDB publishes daily exports of its database freely available on the web
    # it has an original title and id fields which interest us
    json_path = Path(f"data/movie_ids_{d.strftime('%m-%d-%Y')}.json")

    def dldc(url):
        # Download and decompress file
        with urllib.request.urlopen(url) as response:
            json_path.write_bytes(gzip.decompress(response.read()))

    if not json_path.exists():
        url = f"https://files.tmdb.org/p/exports/movie_ids_{d.strftime('%m_%d_%Y')}.json.gz"
        dldc(url)

    # Remove entries which aren't movies or likely wouldn't provide useful
    # information to the dataset
    def keep(line: str):
        line = json.loads(line)
        is_movie = not line["video"]
        non_zero_popularity = line["popularity"] != 0.0
        return is_movie and non_zero_popularity

    with open(json_path, "r", encoding="UTF-8") as src, tempfile.NamedTemporaryFile("w", encoding="UTF-8", dir=json_path.parent, delete=False) as tmp:
        for line in src:
            if keep(line):
                tmp.write(line)

        tmp_path = Path(tmp.name)

    tmp_path.replace(json_path)


def main() -> None:
    init()
    # current_date = date.today()
    # pinned for reproducibility
    current_date = date(year=2026, month=12, day=22)
    get_movie_ids(current_date)


if __name__ == "__main__":
    main()
