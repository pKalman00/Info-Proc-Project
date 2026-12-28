import pandas as pd
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

font_manager.fontManager.addfont("fonts/SourceSansPro-Regular.ttf")
font_manager.fontManager.addfont("fonts/SourceSansPro-Bold.ttf")
plt.rcParams["font.family"] = "Source Sans Pro"
plt.rcParams["axes.titleweight"] = "bold"
plt.rcParams["axes.titlesize"] = "14"

BREAK_EVEN = 1
TOP_GENRES = 5    # genre count in the boxplots
MIN_VOTES = 10    # fewer votes than this would mean rating isn't reliable
MIN_MONEY = 1000  # smaller values are most likely missing or wrong

def load_data():
    movies = pd.read_csv("data/movies.csv")
    return movies


def rated_movies(movies):
    return movies[movies["vote_count"] >= MIN_VOTES]


def money_movies(movies):
    return movies[(movies["budget"] >= MIN_MONEY) & (movies["revenue"] >= MIN_MONEY)]


def split_genres(movies):
    # one row for each genre of each movie
    data = movies.copy()
    data["genre"] = data["genres"].str.split("|")
    return data.explode("genre", ignore_index=True)


def budget_vs_revenue(movies):
    data = movies.dropna(subset=["budget", "revenue"])
    plt.figure("Budget vs revenue")
    plt.scatter(data["budget"], data["revenue"], alpha=0.2)

    budgets = [data["budget"].min(), data["budget"].max()]
    line = [budgets[0] * BREAK_EVEN, budgets[1] * BREAK_EVEN]
    plt.plot(budgets, line, "r--", label=f"revenue = {BREAK_EVEN} x budget")

    plt.xscale("log")
    plt.yscale("log")
    plt.title("Budget vs revenue", fontsize="14")
    plt.xlabel("Budget")
    plt.ylabel("Revenue")
    plt.legend()
    plt.show()


def median_rating_per_year(movies):
    ratings = movies.groupby("release_year")["vote_avg"].median()

    plt.figure("Median rating per year")
    plt.plot(ratings.index, ratings.values, marker="o", linestyle="None", alpha=0.7)

    
    plt.title("Median rating per year")
    plt.xlabel("Year")
    plt.ylabel("Median rating")
    plt.show()


def ratings_by_genre(movies):
    data = split_genres(movies)
    top = data["genre"].value_counts().head(TOP_GENRES).index

    ratings = []
    medians = []
    for genre in top:
        values = data[data["genre"] == genre]["vote_avg"].dropna()
        ratings.append(values)
        medians.append(values.median())

    order = np.argsort(medians)[::-1]
    labels = [top[i] for i in order]
    ratings = [ratings[i] for i in order]

    plt.figure("Ratings of the most common genres", figsize=(8, 5))
    plot = plt.boxplot(
        ratings,
        patch_artist=True,
        medianprops={"color": "white", "linewidth": 2},
        whiskerprops={"color": "#555555", "linewidth": 1.2},
        capprops={"color": "#555555", "linewidth": 1.2},
        flierprops={"marker": "o", "markersize": 5, "markerfacecolor": "red", "markeredgecolor": "None", "alpha": 0.3},
    )

    plt.grid(axis="y", linestyle="--", alpha=0.4)
    plt.gca().set_axisbelow(True)
    plt.gca().spines["top"].set_visible(False)
    plt.gca().spines["right"].set_visible(False)

    plt.xticks(range(1, len(labels) + 1), labels)
    plt.title("Ratings of the most common genres")
    plt.ylabel("Average vote")
    plt.tight_layout()
    plt.show()


def genre_heatmap(movies):
    data = split_genres(movies)
    counts = pd.crosstab(data["genre"], data["release_year"])  # movies per genre and year
    
    all_years = range(counts.columns.min(), counts.columns.max() + 1) # fills in year gaps 
    counts = counts.reindex(columns=all_years, fill_value=0)
    
    totals = movies["release_year"].value_counts() # movies per year
    percent = (counts / totals.reindex(all_years) * 100).fillna(0)

    plt.figure("Genres by year", figsize=(10, 6))
    plt.imshow(percent, aspect="auto")  # each value becomes a coloured square
    plt.colorbar(label="% of that year's movies")
    
    positions = [i for i, year in enumerate(percent.columns) if year % 5 == 0]
    labels = [year for year in percent.columns if year % 5 == 0]
    plt.xticks(positions, labels, rotation=90)
    
    plt.yticks(range(len(percent.index)), percent.index)
    plt.title("Genres by year")
    plt.tight_layout()
    plt.show()


def rating_histogram(movies):
    # split the movies into three groups, one colour each
    over = movies[movies["revenue"] >= movies["budget"] * BREAK_EVEN]
    under = movies[movies["revenue"] < movies["budget"] * BREAK_EVEN]

    groups = [over["vote_avg"], under["vote_avg"]]

    plt.figure("Ratings")
    plt.hist(groups, bins=10, stacked=True,
             range=(movies["vote_avg"].min(), movies["vote_avg"].max()),
             color=["green", "red"],
             label=["Over break-even", "Under break-even"])
    plt.title("Ratings")
    plt.xlabel("Average vote")
    plt.ylabel("Number of movies")
    plt.legend()
    plt.show()


def votes_vs_rating(movies):
    plt.figure("Vote count vs rating")
    plt.scatter(movies["vote_count"], movies["vote_avg"], alpha=0.1)
    plt.title("Vote count vs rating")
    plt.xlabel("Vote count")
    plt.ylabel("Average vote")
    plt.show()


def votes_vs_rating_log(movies):
    plt.figure("Vote count vs rating")
    plt.scatter(movies["vote_count"], movies["vote_avg"], alpha=0.1)
    plt.title("Vote count vs rating")
    plt.xscale("log")
    plt.xlabel("Vote count (log scale)")
    plt.ylabel("Average vote")
    plt.show()


def movies_per_year(movies):
    # count movies in each year and put the years in order
    counts = movies["release_year"].value_counts().sort_index()

    plt.figure("Movies per year")
    plt.bar(counts.index, counts.values)
    plt.title("Movies per year", fontsize="16")
    plt.xlabel("Year")
    plt.ylabel("Number of movies")
    plt.show()


def main():
    movies = load_data()
    rated = rated_movies(movies)

    budget_vs_revenue(money_movies(movies))
    median_rating_per_year(rated)
    ratings_by_genre(rated)
    genre_heatmap(movies)
    rating_histogram(money_movies(rated))
    votes_vs_rating(rated)
    votes_vs_rating_log(rated)
    movies_per_year(movies)


main()