import os
import sys
import json
import requests
from dotenv import load_dotenv


def load_key():
    load_dotenv()

    try:
        key = os.environ["TMDB_API_KEY"]
    except KeyError:
        print("ERROR: TMDB_API_KEY is missing from .env")
        sys.exit(1)

    return key


def api_call(path: str, params: dict, api_key: str):
    base = "https://api.themoviedb.org/3"

    li = []
    for i in params.items():
        li.append("=".join(i))
    params_str = "&".join(li)

    url = base + path + "?" + params_str
    try:
        result = requests.get(
            url, params={"api_key": api_key, "language": "en-US"})
    except Exception as e:
        print(e)
        sys.exit(1)

    return result


def main() -> None:
    API_KEY = load_key()
    call = api_call(path="/discover/movie",
                    params={
                        "sort_by": "vote_count.desc",
                        "include_adult": "false",
                        "page": "1"
                    },
                    api_key=API_KEY)
    for i in call.json().get("results"):
        print(i["title"])


if __name__ == "__main__":
    main()
