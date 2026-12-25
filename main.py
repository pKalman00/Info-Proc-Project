import os
import csv
import sys
import json
import gzip
import time
import httpx
import asyncio
import logging
import urllib.request
from collections import Counter
from aiolimiter import AsyncLimiter
from datetime import date, datetime
from pathlib import Path
from dotenv import load_dotenv

log = logging.getLogger("movies")


class FatalError(Exception):
    """Errors that make further requests pointless"""


class PermanentError(Exception):
    """Errors that will be the same on every retry"""


class Pause:
    def __init__(self):
        self._until = 0.0

    def hold(self, seconds: float):
        self._until = max(self._until, time.monotonic() + seconds)

    async def wait(self):
        while (remaining := self._until - time.monotonic()) > 0:
            await asyncio.sleep(remaining)


pause = Pause()


def retry_after_seconds(r: httpx.Response, default: float):
    try:
        return float(r.headers.get("Retry-After", default))
    except ValueError:
        return default


def setup_logging(log_dir: Path = Path("logs")) -> Path:
    log_dir.mkdir(exist_ok=True)
    log_file = log_dir / f"build_{datetime.now():%Y-%m-%d_%H-%M-%S}.log"

    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file, encoding="UTF-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(fmt)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(fmt)

    log.setLevel(logging.DEBUG)
    log.addHandler(file_handler)
    log.addHandler(console_handler)
    return log_file


def init():
    load_dotenv()
    Path("data").mkdir(exist_ok=True)

    fred_client = httpx.Client(
        base_url="https://api.stlouisfed.org/fred/",
        params={"api_key": load_fred_key()},
        timeout=10,
    )

    return fred_client


def make_tmdb_client():
    client = httpx.AsyncClient(
        base_url="https://api.themoviedb.org/3",
        params={"api_key": load_tmdb_key()},
        timeout=10,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=20),
    )

    return client, AsyncLimiter(max_rate=37, time_period=1)


def load_tmdb_key():
    try:
        key = os.environ["TMDB_API_KEY"]
    except KeyError:
        log.error("TMDB_API_KEY is missing from .env")
        sys.exit(EXIT_CONFIG)

    return key


def load_fred_key():
    try:
        key = os.environ["FRED_API_KEY"]
    except KeyError:
        log.error("FRED_API_KEY is missing from .env")
        sys.exit(EXIT_CONFIG)

    return key


RETRYABLE = {429, 500, 502, 503, 504}


def get_with_retry(client: httpx.Client, url: str, *, max_retries: int = 4, **kwargs):
    for attempt in range(max_retries + 1):
        try:
            r = client.get(url, **kwargs)
        except httpx.TransportError as e:
            if attempt == max_retries:
                log.error("GET %s failed after %d attempts: %r",
                          url, attempt + 1, e)
                raise
            wait = 2 ** attempt
            log.warning(
                "GET %s transport error %r, retrying in %ss", url, e, wait)
            time.sleep(wait)
            continue

        if r.status_code not in RETRYABLE or attempt == max_retries:
            return r

        wait = retry_after_seconds(r, 2 ** attempt)
        log.warning("GET %s returned HTTP %d, retrying in %ss",
                    url, r.status_code, wait)
        time.sleep(wait)


async def async_get_with_retry(client: httpx.AsyncClient, limiter: AsyncLimiter, url: str, *, max_retries: int = 4, **kwargs):
    for attempt in range(max_retries + 1):
        backoff = 2 ** attempt
        await pause.wait()
        try:
            async with limiter:
                r = await client.get(url, **kwargs)
        except httpx.TransportError as e:
            if attempt == max_retries:
                log.error("GET %s failed after %d attempts: %r",
                          url, attempt + 1, e)
                raise
            log.warning(
                "GET %s transport error %r, retrying in %ss", url, e, backoff)
            await asyncio.sleep(backoff)
            continue

        if r.status_code not in RETRYABLE or attempt == max_retries:
            return r

        wait = min(retry_after_seconds(r, backoff), 300)
        log.warning("GET %s returned HTTP %d, retrying in %ss",
                    url, r.status_code, wait)
        if r.status_code == 429:
            pause.hold(wait)
        else:
            await asyncio.sleep(wait)


def fetch_observations(client: httpx.Client):
    log.info("Fetching FRED CPI annual observations")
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
    log.info("FRED returned %d observations", len(body["observations"]))
    return body["observations"]


def build_cpi_dict(client: httpx.Client, d: date):
    obs = fetch_observations(client=client)

    cpi = {}
    for i in obs:
        year = int(i["date"][:4])
        if year >= d.year:
            log.debug("CPI year %d ignored (not before %d)", year, d.year)
            continue
        try:
            value = float(i["value"])
        except ValueError:
            # print(f"Skipping {year}")
            log.debug("CPI year %d has no value (%r), skipped",
                      year, i["value"])
            continue
        cpi[year] = value

    log.info("CPI table built: %d years (%d-%d)", len(cpi), min(cpi), max(cpi))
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
        log.info("CPI cache found at %s (%d years)", cpi_cache, len(cpi))
        # Check if it is up to date
        if max(cpi.keys()) != d.year - 1:
            log.info("CPI cache is stale (latest year %d), rebuilding", max(cpi))
            # Build a new one
            cpi = build_cpi_dict(client, d)

            with open(cpi_cache, "w", newline="", encoding="UTF-8") as f:
                csv.writer(f).writerows(cpi.items())
            log.info("CPI cache rewritten to %s", cpi_cache)

    else:
        log.info("No CPI cache found, building one")
        # Build a new one
        cpi = build_cpi_dict(client, d)

        with open(cpi_cache, "w", newline="", encoding="UTF-8") as f:
            csv.writer(f).writerows(cpi.items())
        log.info("CPI cache written to %s", cpi_cache)

    # convert the funny values to coefficients
    reference = cpi[max(cpi)]
    cpi_coef = {}
    for i, j in cpi.items():
        cpi_coef[i] = round(reference / j, 6)

    return cpi_coef


def get_movie_ids(d: date):
    # TMDB publishes daily exports of its database freely available on the web
    # it has an original title and id fields which interest us
    dstr = d.strftime('%m_%d_%Y')
    gz_path = Path(f"data/movie_ids_{dstr}.json.gz")
    filtered_path = Path(f"data/movie_ids_{dstr}.json")

    if not gz_path.exists():
        url = f"https://files.tmdb.org/p/exports/movie_ids_{dstr}.json.gz"
        log.info("Downloading TMDB export from %s", url)
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        tmp_gz = gz_path.with_suffix(".part")
        tmp_gz.write_bytes(data)
        tmp_gz.replace(gz_path)
        log.info("Export saved to %s (%.1f MB)", gz_path, len(data) / 1e6)
    else:
        log.info("Using existing export %s", gz_path)

    # Remove entries which aren't movies or likely wouldn't provide useful
    # information to the dataset
    stats = Counter()
    tmp_flt = filtered_path.with_suffix(".part")
    with gzip.open(gz_path, "rt", encoding="UTF-8") as src, open(tmp_flt, "w", encoding="UTF-8") as dst:
        for line in src:
            stats["total"] += 1
            entry = json.loads(line)
            if entry["video"]:
                stats["dropped_video"] += 1
            elif entry["popularity"] == 0.0:
                stats["dropped_zero_popularity"] += 1
            else:
                dst.write(line)
                stats["kept"] += 1

    tmp_flt.replace(filtered_path)

    log.info(
        "Export filtered: %d total, %d kept, %d dropped (video), "
        "%d dropped (zero popularity)",
        stats["total"], stats["kept"], stats["dropped_video"],
        stats["dropped_zero_popularity"],
    )

    return filtered_path


async def async_fetch_movie(client: httpx.AsyncClient, limiter: AsyncLimiter, id: int):
    r = await async_get_with_retry(client, limiter, f"movie/{id}")
    if r.status_code in (401, 403):
        raise FatalError("TMDB rejected the key")
    if r.status_code == 404:
        return None
    if r.status_code in (408, 429) or r.status_code >= 500:
        raise RuntimeError(f"HTTP {r.status_code} for movie {id}")
    if r.status_code >= 400:
        raise PermanentError(f"HTTP {r.status_code} for movie {id}")
    try:
        return r.json()
    except ValueError:
        raise RuntimeError(f"TMDB sent non-JSON for movie {id}")


def transform(response: dict, cpi_coef_dict: dict, d: date):
    """Return (row, None) if the movie is kept, or (None, reason) if skipped."""
    if not response:
        return None, "not found on TMDB (404)"
    release_date = response.get("release_date") or ""
    if len(release_date) < 4:
        return None, f"no usable release date ({release_date!r})"
    release_year = int(release_date[:4])
    if release_year > d.year - 1:
        return None, f"release year {release_year} is after {d.year - 1}"
    if release_year < 1913:
        return None, f"release year {release_year} is before 1913"

    row = {
        "id": response["id"],
        "title": response["title"],
        "genres": "|".join([genre["name"] for genre in response["genres"]]),
        "release_year": release_year,
        "vote_avg": response["vote_average"],
        "vote_count": response["vote_count"],
        "budget": round(response["budget"] * cpi_coef_dict[release_year]) if response["budget"] > 0 else None,
        "revenue": round(response["revenue"] * cpi_coef_dict[release_year]) if response["revenue"] > 0 else None,
        "budget_pre_transform": response["budget"],
        "revenue_pre_transform": response["revenue"],
    }
    return row, None


def build_movie_dataset(fred_client: httpx.Client, d: date):
    ds = Path("data/movies.csv")
    processed = Path("data/processed_ids.txt")
    fields = ["id", "title", "genres", "release_year", "vote_avg", "vote_count",
              "budget", "revenue", "budget_pre_transform", "revenue_pre_transform"]
    all_ids = set()
    with open(get_movie_ids(d), "r", encoding="UTF-8") as dsf:
        for i in dsf:
            all_ids.add(int(json.loads(i)["id"]))
    log.info("Export contains %d movie ids", len(all_ids))

    if processed.exists():
        with open(processed, "r", encoding="UTF-8") as dsf:
            processed_ids = {int(x) for x in dsf if x.strip()}
        ids = all_ids - processed_ids
        log.info("%d ids already processed in earlier runs", len(processed_ids))
    else:
        ids = all_ids
        log.info("No processed-ids file found, starting fresh")
    log.info("%d ids left to process", len(ids))

    cpi_coef_dict = get_cpi_coef_dict(fred_client, d)

    write_header = not ds.exists() or ds.stat().st_size == 0
    log.info("Appending to %s (header: %s)", ds, write_header)

    tmdb_client, limiter = make_tmdb_client()
    with open(ds, "a", newline="", encoding="UTF-8") as dsf, open(processed, "a", encoding="UTF-8") as pf, gzip.open("data/tmdb_movies_raw.jsonl.gz", "at", encoding="UTF-8") as raw_f:
        writer = csv.DictWriter(dsf, fieldnames=fields)
        if write_header:
            writer.writeheader()

        return asyncio.run(async_run(ids, cpi_coef_dict, d, writer, dsf,
                                     pf, raw_f, client=tmdb_client, limiter=limiter))


async def async_run(ids: set, cpi_coef_dict: dict, d: date, writer: csv.DictWriter, dsf, pf, raw_f, *, client: httpx.AsyncClient, limiter: AsyncLimiter, num_workers: int = 20):
    batch = tuple(ids)
    total = len(batch)
    log.info("Queuing %d ids for %d workers", total, num_workers)

    ids_q, results_q = asyncio.Queue(), asyncio.Queue()
    for movie_id in batch:
        ids_q.put_nowait(movie_id)

    workers = [asyncio.create_task(
        worker(client, limiter, ids_q, results_q)) for _ in range(num_workers)]

    t0 = last_success = time.monotonic()
    stats = Counter()
    try:
        for done in range(1, total + 1):
            movie_id, data, err = await results_q.get()

            if done % 10000 == 0 or done == total:
                rate = done / (time.monotonic() - t0)
                eta = (total - done) / rate / 3600
                log.info("progress %d/%d | %.1f/s | ETA %.1fh | saved=%d skipped=%d failed=%d",
                         done, total, rate, eta, stats["saved"], stats["skipped"], stats["failed"])

            if isinstance(err, FatalError):
                stats["failed"] += 1
                log.critical(
                    "movie %s: fatal error, stopping: %s", movie_id, err)
                raise err

            if isinstance(err, PermanentError):
                # Retrying won't help, so mark it done and move on
                last_success = time.monotonic()
                stats["skipped"] += 1
                log.warning("movie %s: %s, marking processed", movie_id, err)
                pf.write(f"{movie_id}\n")
                pf.flush()
                continue

            if err is not None:
                stats["failed"] += 1
                if time.monotonic() - last_success > 300:  # 300s = 5min
                    raise RuntimeError(
                        "no successful fetch in 5 min, network or API is probably down")
                log.error("movie %s: fetch failed, NOT marked as processed "
                          "(will retry next run): %r", movie_id, err)
                continue

            raw_f.write(json.dumps(data, ensure_ascii=False) + "\n")
            raw_f.flush()

            last_success = time.monotonic()

            try:
                row, reason = transform(data, cpi_coef_dict, d)
            except Exception:
                stats["skipped"] += 1
                log.exception(
                    "movie %s: transform crashed, marking as processed", movie_id)
                pf.write(f"{movie_id}\n")
                pf.flush()
                continue

            if row is None:
                stats["skipped"] += 1
                log.debug("movie %s skipped: %s", movie_id, reason)
            else:
                stats["saved"] += 1
                writer.writerow(row)
                dsf.flush()
                log.debug("movie %s saved: %r (%d)", movie_id, row["title"],
                          row["release_year"])

            # Skipped movies are marked processed so later runs ignore them
            pf.write(f"{movie_id}\n")
            pf.flush()
    finally:
        for w in workers:
            w.cancel()
        await client.aclose()
        log.info("run summary: saved=%d skipped=%d failed=%d",
                 stats["saved"], stats["skipped"], stats["failed"])

    return stats["failed"]


async def worker(client: httpx.AsyncClient, limiter: AsyncLimiter, ids_q: asyncio.Queue, results_q: asyncio.Queue):
    while True:
        movie_id = await ids_q.get()
        try:
            data = await async_fetch_movie(client, limiter, movie_id)
            await results_q.put((movie_id, data, None))
        except Exception as e:
            await results_q.put((movie_id, None, e))


MAX_STALLED_PASSES = 12


def count_processed():
    p = Path("data/processed_ids.txt")
    if not p.exists():
        return 0
    with open(p, "r", encoding="UTF-8") as f:
        return sum(1 for _ in f)


# Exit codes, according to a unix standard
EXIT_OK = 0
EXIT_GAVE_UP = 75       # EX_TEMPFAIL: transient failure, rerun later
EXIT_CONFIG = 78        # EX_CONFIG: bad or missing key
EXIT_INTERRUPTED = 130  # 128 + SIGINT(2), the usual shell convention


def main():
    log_file = setup_logging()
    log.info("Logging to %s", log_file)

    fred_client = init()
    # current_date = date.today()
    # pinned for reproducibility
    current_date = date(year=2026, month=12, day=22)

    stalled = 0

    try:
        while stalled < MAX_STALLED_PASSES:
            before = count_processed()
            try:
                failed = build_movie_dataset(
                    d=current_date, fred_client=fred_client)
                if failed == 0:
                    log.info("Run finished cleanly")
                    return EXIT_OK
                log.warning("%d ids failed this pass, will retry", failed)
            except FatalError as e:
                log.critical("Run aborted: %s", e)
                return EXIT_CONFIG
            except Exception:
                log.exception("Pass crashed")

            if count_processed() > before:
                stalled = 0
            else:
                stalled += 1
                log.warning("%d/%d passes in a row without progress",
                            stalled, MAX_STALLED_PASSES)

            if stalled >= MAX_STALLED_PASSES:
                break

            wait = min(60 * 2 ** stalled, 300)
            log.info("next pass in %ds", wait)
            time.sleep(wait)

        log.critical("Giving up: no progress in %d passes", stalled)
        return EXIT_GAVE_UP
    finally:
        fred_client.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log.warning("Interrupted by user; progress is saved, rerun to resume")
        sys.exit(EXIT_INTERRUPTED)
