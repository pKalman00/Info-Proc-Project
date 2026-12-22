import os
import csv
import sys
import json
import requests
from dotenv import load_dotenv


def load_tmdb_key():
    load_dotenv()

    try:
        key = os.environ["TMDB_API_KEY"]
    except KeyError:
        print("ERROR: TMDB_API_KEY is missing from .env")
        sys.exit(1)

    return key


def load_fred_key():
    load_dotenv()

    try:
        key = os.environ["FRED_API_KEY"]
    except KeyError:
        print("ERROR: FRED_API_KEY is missing from .env")
        sys.exit(1)

    return key


def tmdb_api_call(path: str, params: dict, api_key: str):
    base = "https://api.themoviedb.org/3"

    li = []
    for i in params.items():
        li.append("=".join(i))
    params_str = "&".join(li)

    url = base + path + "?" + params_str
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


def build_cpi_dict(api_key: str):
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
        try:
            value = float(i["value"])
        except ValueError:
            # print(f"Skipping {year}")
            continue
        cpi[year] = value

    return cpi


def get_cpi_coef_dict():
    cpi_cache = "cpi_cache.csv"
    # Check if a cache exists
    if os.path.isfile(cpi_cache):
        with open(cpi_cache, "r") as f:
            cpi = {int(a): float(b) for a, b in csv.reader(f)}
        # TODO check if it is up to date
    else:
        # Build a new one
        cpi = build_cpi_dict(load_fred_key())

        with open(cpi_cache, "w", newline="") as f:
            csv.writer(f).writerows(cpi.items())

    # convert the funny values to coefficients
    reference = cpi[max(cpi)]
    cpi_coef = {}
    for i, j in cpi.items():
        cpi_coef[i] = round(reference / j, 6)

    return cpi_coef


def main() -> None:
    pass


if __name__ == "__main__":
    main()
