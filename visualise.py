import pandas as pd
import matplotlib.pyplot as plt


def load_data(file_name):
    movies = pd.read_csv("data/movies.csv")
    return movies


def budget_vs_revenue(movies):
    # keep only the movies that have both numbers
    data = movies.dropna(subset=["budget", "revenue"])

    plt.scatter(data["budget"], data["revenue"])  # one dot per movie

    # dashed line where revenue equals budget: dots above it earned more than they cost
    biggest = data["budget"].max()
    plt.plot([0, biggest], [0, biggest], "r--")

    plt.title("Budget vs revenue")
    plt.xlabel("Budget")
    plt.ylabel("Revenue")
    plt.show()


def movies_per_genre(movies):
    # turn "Drama|Crime" into the list ["Drama", "Crime"]
    genre_lists = movies["genres"].str.split("|")
    # give every genre in every list its own line, then count them
    counts = genre_lists.explode().value_counts()

    plt.barh(counts.index, counts.values)  # horizontal bars
    plt.title("Movies per genre")
    plt.xlabel("Number of movies")
    plt.tight_layout()  # make room for long genre names
    plt.show()


def rating_histogram(movies):
    plt.hist(movies["vote_avg"], bins=10)  # split the ratings into 10 groups
    plt.title("Ratings")
    plt.xlabel("Average vote")
    plt.ylabel("Number of movies")
    plt.show()


def votes_vs_rating(movies):
    plt.scatter(movies["vote_count"], movies["vote_avg"])
    plt.title("Vote count vs rating")
    plt.xlabel("Vote count")
    plt.ylabel("Average vote")
    plt.show()


def movies_per_year(movies):
    # count movies in each year and put the years in order
    counts = movies["release_year"].value_counts().sort_index()

    plt.bar(counts.index, counts.values)
    plt.title("Movies per year")
    plt.xlabel("Year")
    plt.ylabel("Number of movies")
    plt.show()


def main():
    movies = load_data()
    budget_vs_revenue(movies)
    movies_per_genre(movies)
    rating_histogram(movies)
    votes_vs_rating(movies)
    movies_per_year(movies)


main()