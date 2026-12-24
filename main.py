import os
import csv
import sys
import json
import gzip
import time
import httpx
import asyncio
import tempfile
import urllib.request
from aiolimiter import AsyncLimiter
from datetime import date
from pathlib import Path
from dotenv import load_dotenv


class FatalError(Exception):
    """Errors that make further requests pointless"""


def init():
    load_dotenv()
    Path("data").mkdir(exist_ok=True)

    tmdb_client = httpx.AsyncClient(
        base_url="https://api.themoviedb.org/3",
        params={"api_key": load_tmdb_key()},
        timeout=10,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=20),
    )

    limiter = AsyncLimiter(max_rate=37, time_period=1)

    fred_client = httpx.Client(
        base_url="https://api.stlouisfed.org/fred/",
        params={"api_key": load_fred_key()},
        timeout=10,
    )

    return tmdb_client, limiter, fred_client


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


RETRYABLE = {429, 500, 502, 503, 504}


def get_with_retry(client: httpx.Client, url: str, *, max_retries: int = 4, **kwargs):
    for attempt in range(max_retries + 1):
        try:
            r = client.get(url, **kwargs)
        except httpx.TransportError:
            if attempt == max_retries:
                raise
            wait = 2 ** attempt
            time.sleep(wait)
            continue

        if r.status_code not in RETRYABLE or attempt == max_retries:
            return r

        wait = float(r.headers.get("Retry-After", 2 ** attempt))
        time.sleep(wait)


async def async_get_with_retry(client: httpx.AsyncClient, limiter: AsyncLimiter, url: str, *, max_retries: int = 4, **kwargs):
    for attempt in range(max_retries + 1):
        backoff = 2 ** attempt
        try:
            async with limiter:
                r = await client.get(url, **kwargs)
        except httpx.TransportError:
            if attempt == max_retries:
                raise
            await asyncio.sleep(backoff)
            continue

        if r.status_code not in RETRYABLE or attempt == max_retries:
            return r

        await asyncio.sleep(float(r.headers.get("Retry-After", backoff)))


def fetch_observations(client: httpx.Client):
    r = get_with_retry(client, "series/observations", params={
        "series_id": "CPIAUCNS",
        "frequency": "a",
        "aggregation_method": "avg",
        "file_type": "json",
    })
    if r.status_code == 400:
        raise FatalError("FRED rejected the key")
    body = r.json()
    if "observations" not in body:
        raise RuntimeError(f"FRED error: {body.get('error_message', body)}")
    return body["observations"]


def build_cpi_dict(client: httpx.Client, d: date):
    obs = fetch_observations(client=client)

    cpi = {}
    for i in obs:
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


def get_cpi_coef_dict(client: httpx.Client, d: date):
    cpi_cache = Path("data/cpi_cache.csv")
    # Check if a cache exists
    if cpi_cache.exists():
        with open(cpi_cache, "r", encoding="UTF-8") as f:
            cpi = {
                int(a): float(b)
                for a, b in csv.reader(f)
                if int(a) < d.year
            }
        # Check if it is up to date
        if max(cpi.keys()) != d.year - 1:
            # Build a new one
            cpi = build_cpi_dict(client, d)

            with open(cpi_cache, "w", newline="", encoding="UTF-8") as f:
                csv.writer(f).writerows(cpi.items())

    else:
        # Build a new one
        cpi = build_cpi_dict(client, d)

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
        tmp = json_path.with_suffix(".part")
        # Download and decompress file
        with urllib.request.urlopen(url, timeout=60) as response:
            data = gzip.decompress(response.read())

        tmp.write_bytes(data)
        tmp.replace(json_path)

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

    return json_path


async def async_fetch_movie(client: httpx.AsyncClient, limiter: AsyncLimiter, id: int):
    r = await async_get_with_retry(client, limiter, f"movie/{id}")
    if r.status_code in (401, 403):
        raise FatalError("TMDB rejected the key")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        raise RuntimeError(f"TMDB sent non-JSON for movie {id}")


def transform(response: dict, cpi_coef_dict: dict, d: date):
    if not response:
        return None
    release_date = response.get("release_date") or ""
    if len(release_date) < 4:
        return None
    release_year = int(release_date[:4])
    if release_year > d.year - 1 or release_year < 1913:
        return None

    return {
        "id": response["id"],
        "title": response["title"],
        "genres": "|".join([genre["name"] for genre in response["genres"]]),
        "release_year": release_year,
        "vote_avg": response["vote_average"],
        "vote_count": response["vote_count"],
        "budget": round(response["budget"] * cpi_coef_dict[release_year]) if response["budget"] > 0 else None,
        "revenue": round(response["revenue"] * cpi_coef_dict[release_year]) if response["revenue"] > 0 else None,
    }


def build_movie_dataset(tmdb_client: httpx.AsyncClient, limiter: AsyncLimiter, fred_client: httpx.Client, d: date):
    ds = Path("data/movies.csv")
    processed = Path("data/processed_ids.txt")
    fields = ["id", "title", "genres", "release_year",
              "vote_avg", "vote_count", "budget", "revenue"]
    all_ids = set()
    with open(get_movie_ids(d), "r", encoding="UTF-8") as dsf:
        for i in dsf:
            all_ids.add(int(json.loads(i)["id"]))

    if processed.exists():
        with open(processed, "r", encoding="UTF-8") as dsf:
            processed_ids = {int(x) for x in dsf if x.strip()}
        ids = all_ids - processed_ids
    else:
        ids = all_ids

    cpi_coef_dict = get_cpi_coef_dict(fred_client, d)

    write_header = not ds.exists() or ds.stat().st_size == 0

    with open(ds, "a", newline="", encoding="UTF-8") as dsf, open(processed, "a", encoding="UTF-8") as pf:
        writer = csv.DictWriter(dsf, fieldnames=fields)
        if write_header:
            writer.writeheader()

        asyncio.run(async_run(ids, cpi_coef_dict, d, writer, dsf,
                    pf, client=tmdb_client, limiter=limiter))

    return ds


async def async_run(ids: set, cpi_coef_dict: dict, d: date, writer: csv.DictWriter, dsf, pf, *, client: httpx.AsyncClient, limiter: AsyncLimiter, num_workers: int = 10):
    batch = tuple(ids)[:20000]  # FOR TESTING ONLY
    ids_q, results_q = asyncio.Queue(), asyncio.Queue()
    # for movie_id in ids:
    for movie_id in batch:  # FOR TESTING ONLY
        ids_q.put_nowait(movie_id)

    workers = [asyncio.create_task(
        worker(client, limiter, ids_q, results_q)) for _ in range(num_workers)]

    try:
        # for _ in range(len(ids)):
        for _ in range(len(batch)):  # FOR TESTING ONLY
            movie_id, data, err = await results_q.get()
            if isinstance(err, FatalError):
                raise err
            if err is not None:
                print(f"{movie_id} failed: {err!r}")
                continue
            try:
                transformed = transform(data, cpi_coef_dict, d)
            except Exception:
                continue
            if transformed is not None:
                writer.writerow(transformed)
                dsf.flush()
                print(f"[{transformed['title']}] saved")
            pf.write(f"{movie_id}\n")
            pf.flush()
    finally:
        for w in workers:
            w.cancel()
        await client.aclose()


async def worker(client: httpx.AsyncClient, limiter: AsyncLimiter, ids_q: asyncio.Queue, results_q: asyncio.Queue):
    while True:
        movie_id = await ids_q.get()
        try:
            data = await async_fetch_movie(client, limiter, movie_id)
            await results_q.put((movie_id, data, None))
        except Exception as e:
            await results_q.put((movie_id, None, e))


def main() -> None:
    tmdb_client, limiter, fred_client = init()
    # current_date = date.today()
    # pinned for reproducibility
    current_date = date(year=2026, month=12, day=22)

    build_movie_dataset(d=current_date, tmdb_client=tmdb_client, limiter=limiter,
                        fred_client=fred_client)

    fred_client.close()


if __name__ == "__main__":
    main()
