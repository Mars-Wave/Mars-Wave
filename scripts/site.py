import datetime as dt
import json
import os
import pickle
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

import card
import panels

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "site" / "template.html"
OUTPUT = Path(os.environ.get("PROFILE_SITE", ROOT / "docs")) / "index.html"
CACHE = os.environ.get("PROFILE_CACHE")
SUPPLEMENT_CACHE = Path(CACHE).with_name(f"{Path(CACHE).stem}-supplement.pickle") if CACHE else None
DATA_PLACEHOLDER = "PROFILE_DATA"
FONTS = ROOT / "site" / "fonts"
LOCAL_DAY_SHIFT = dt.timedelta(hours=12)
CONTRIBUTION_KINDS = ("commitContributionsByRepository", "issueContributionsByRepository",
                      "pullRequestContributionsByRepository", "pullRequestReviewContributionsByRepository")
RATE_LIMIT_RESERVE = 200
LAST_YEAR = "lastYear"
SOCIAL_ACCOUNTS = 4
LINKEDIN = "LINKEDIN"
SITE_MONTHS = panels.MONTHS_SHOWN + panels.SMOOTHING_MONTHS + 1
HISTORY_REPOSITORY_FIELDS = "nameWithOwner url isPrivate isFork stargazerCount owner { login }"
QUARTERS = (("01-01", "03-31"), ("04-01", "06-30"), ("07-01", "09-30"), ("10-01", "12-31"))
PROFILE_FIELDS = ("login", "name", "url", "websiteUrl", "location")
QUOTES = ROOT / "site" / "quotes.json"
QUOTE_FIELDS = ("text", "by", "cite", "status")


def profile():
    return panels.graphql(f"""{{ user(login: {panels.quoted(panels.USER)}) {{
        {" ".join(PROFILE_FIELDS)}
    }} }}""")["user"]


def social_accounts():
    try:
        nodes = panels.graphql(f"""{{ user(login: {panels.quoted(panels.USER)}) {{
            socialAccounts(first: {SOCIAL_ACCOUNTS}) {{ nodes {{ provider url }} }}
        }} }}""")["user"]["socialAccounts"]["nodes"]
    except SystemExit as error:
        print(f"Social accounts not read; header shows GitHub only\n{error}", file=sys.stderr)
        return None
    shown = [node for node in nodes if node["url"].startswith("https://")]
    return sorted(shown, key=lambda node: node["provider"] != LINKEDIN)


def accepted_quotes():
    text = QUOTES.read_text(encoding="utf-8") if QUOTES.exists() else ""
    if not text.strip():
        return []
    try:
        entries = json.loads(text)
    except json.JSONDecodeError as error:
        print(f"Quotes not read, {QUOTES.name} is not valid JSON: {error}", file=sys.stderr)
        return []
    if not isinstance(entries, list):
        print(f"Quotes not read, {QUOTES.name} is not a JSON list", file=sys.stderr)
        return []
    well_formed = lambda entry: isinstance(entry, dict) and all(
        isinstance(entry.get(field), str) and entry[field].strip() for field in ("text", "by"))
    quotes = [entry for entry in entries if well_formed(entry)]
    for entry in entries:
        if not well_formed(entry):
            print(f'Quote skipped, it needs a non-empty "text" and "by": {entry!r}', file=sys.stderr)
    optional = lambda entry, field: isinstance(entry.get(field), str) and entry[field].strip()
    return [{field: entry[field] for field in QUOTE_FIELDS if field in ("text", "by") or optional(entry, field)}
            for entry in quotes]


def public_organizations():
    return {organization["login"].lower() for organization in panels.gh(f"users/{panels.USER}/orgs")}


def contribution_day(occurred_at):
    return (dt.datetime.fromisoformat(occurred_at.replace("Z", "+00:00")) + LOCAL_DAY_SHIFT).date().isoformat()


def calendar_days(data, private):
    repositories_by_day, languages = defaultdict(Counter), {}
    for entry in data["last_year"]["commitContributionsByRepository"]:
        repository = entry["repository"]
        if panels.is_shown(repository):
            languages[repository["nameWithOwner"]] = panels.commit_language(repository)
            for node in entry["contributions"]["nodes"]:
                repositories_by_day[contribution_day(node["occurredAt"])][repository["nameWithOwner"]] += node["commitCount"]
    calendar = data["last_year"]["contributionCalendar"]
    days = [day for week in calendar["weeks"] for day in week["contributionDays"]]
    level = panels.calendar_levels(days)
    return {
        "total": calendar["totalContributions"], "private": min(private, calendar["totalContributions"]),
        "days": [{"date": day["date"], "count": day["contributionCount"], "level": level(day["contributionCount"]),
                  "repositories": [[name, commits, languages[name]] for name, commits in repositories_by_day[day["date"]].most_common()]}
                 for day in days],
    }


def language_activity(months, summary, history=None):
    days = defaultdict(Counter)
    for entries in months.values():
        for entry in entries:
            if not entry["repository"]["isPrivate"]:
                language = panels.commit_language(entry["repository"])
                for node in entry["contributions"]["nodes"]:
                    days[contribution_day(node["occurredAt"])][language] += node["commitCount"]
    since = min(months).isoformat()
    if history:
        for date, counts in history["languages"].items():
            if date < since:
                days[date].update(counts)
        since = min([since, *history["days"]])
    return {
        "since": since,
        "smoothing": panels.SMOOTHING_MONTHS,
        "periods": panels.MONTHS_SHOWN,
        "series": panels.monthly_series({start: commits for start, (commits, _) in summary["months"].items()}),
        "days": {day: dict(counts) for day, counts in sorted(days.items())},
    }


def code_languages(data):
    sizes, repositories = Counter(), Counter()
    for repository in data["repositories"]:
        for edge in repository["languages"]["edges"]:
            name = edge["node"]["name"]
            if name not in panels.IGNORED_LANGUAGES:
                sizes[name] += edge["size"]
                repositories[name] += 1
    return [{"name": name, "bytes": size, "repositories": repositories[name]} for name, size in sizes.most_common()]


def merged_repositories(data):
    return {pull["repository"]["nameWithOwner"] for pull in data["merged"] if panels.is_shown(pull["repository"])}


def is_pull_request_copy(repository, merged):
    name = repository["nameWithOwner"]
    parent = (repository.get("parent") or {}).get("nameWithOwner")
    same_name = name.split("/")[1].lower() in {merged_name.split("/")[1].lower() for merged_name in merged}
    return name not in merged and (parent in merged or same_name)


def latest_activity(data):
    activity = defaultdict(str)
    for name, authored in data["external_commits"]:
        activity[name] = max(activity[name], authored)
    for pull in data["merged"]:
        name = pull["repository"]["nameWithOwner"]
        activity[name] = max(activity[name], pull["mergedAt"])
    for kind in ("commitContributionsByRepository", "pullRequestContributionsByRepository"):
        for entry in data["last_year"][kind]:
            name = entry["repository"]["nameWithOwner"]
            activity[name] = max(activity[name], panels.latest(entry))
    return activity


def project(repository, role, active):
    return {
        "name": repository["name"] if role == "owner" else repository["nameWithOwner"],
        "owner": repository["owner"]["login"], "role": role, "active": active,
        "url": repository["url"], "description": repository["description"] or "", "homepage": repository["homepageUrl"] or "",
        "stars": repository["stargazerCount"], "archived": repository["isArchived"],
        "language": (repository["primaryLanguage"] or {}).get("name", ""),
        "topics": [node["topic"]["name"] for node in repository["repositoryTopics"]["nodes"]],
        "languages": [[edge["node"]["name"], edge["size"]] for edge in repository["languages"]["edges"]],
    }


def projects(data, organizations, upstream_releases):
    activity, merged = latest_activity(data), merged_repositories(data)
    released = {repository["nameWithOwner"] for repository in upstream_releases}
    rows = [project(repository, "owner", max(repository["pushedAt"], activity[repository["nameWithOwner"]]))
            for repository in data["repositories"] if repository["name"] != panels.USER]
    for name, repository in data["metadata"].items():
        if not repository or not panels.is_shown(repository) or is_pull_request_copy(repository, merged):
            continue
        if repository["owner"]["login"].lower() in organizations:
            role = "member"
        elif name in released:
            role = "maintainer"
        else:
            role = "contributor"
        rows.append(project(repository, role, activity[name] or repository["pushedAt"]))
    return sorted(rows, key=lambda row: row["active"], reverse=True)


def is_own_project(repository):
    return (panels.is_shown(repository) and not repository["isFork"]
            and repository["owner"]["login"].lower() == panels.USER.lower())


def public_history(years):
    commits, created = {}, []
    try:
        for year in years:
            collection = panels.graphql(f"""{{ user(login: {panels.quoted(panels.USER)}) {{
                contributionsCollection{panels.year_span(year)} {{
                  commitContributionsByRepository(maxRepositories: 100) {{
                    repository {{ {HISTORY_REPOSITORY_FIELDS} }}
                    contributions(first: {panels.PAGE_SIZE}, orderBy: {{field: OCCURRED_AT, direction: DESC}}) {{
                      totalCount nodes {{ occurredAt commitCount }}
                    }}
                  }}
                  repositoryContributions(first: {panels.PAGE_SIZE}) {{ nodes {{ occurredAt repository {{ {HISTORY_REPOSITORY_FIELDS} }} }} }}
                }}
            }} }}""")["user"]["contributionsCollection"]
            for entry in collection["commitContributionsByRepository"]:
                repository = entry["repository"]
                if not is_own_project(repository):
                    continue
                if entry["contributions"]["totalCount"] > panels.PAGE_SIZE:
                    print(f"{year}: only the latest {panels.PAGE_SIZE} commit days of {repository['nameWithOwner']} are in the timeline",
                          file=sys.stderr)
                days = commits.setdefault(repository["nameWithOwner"], {
                    "url": repository["url"], "stars": repository["stargazerCount"], "days": Counter()})["days"]
                for node in entry["contributions"]["nodes"]:
                    days[contribution_day(node["occurredAt"])] += node["commitCount"]
            created += [{"repository": node["repository"]["nameWithOwner"], "url": node["repository"]["url"],
                         "stars": node["repository"]["stargazerCount"], "date": node["occurredAt"][:10]}
                        for node in collection["repositoryContributions"]["nodes"] if is_own_project(node["repository"])]
    except SystemExit as error:
        print(f"Public history not read; the timeline uses the last cached history, if any\n{error}", file=sys.stderr)
        return None
    return {"commits": {name: {**entry, "days": dict(entry["days"])} for name, entry in commits.items()}, "created": created}


def calendar_history(data):
    counts, named, languages, active = {}, defaultdict(Counter), defaultdict(Counter), defaultdict(set)
    commit_languages = {}

    def span(year, start, end):
        return f"(from: {panels.quoted(f'{year}-{start}T00:00:00Z')}, to: {panels.quoted(f'{year}-{end}T23:59:59Z')})"

    try:
        for year in sorted(data["years"]):
            quarters = "\n".join(f"""q{index}: contributionsCollection{span(year, start, end)} {{
                  commitContributionsByRepository(maxRepositories: 100) {{
                    repository {{ {panels.REPOSITORY_FIELDS} }}
                    contributions(first: {panels.PAGE_SIZE}, orderBy: {{field: OCCURRED_AT, direction: DESC}}) {{
                      totalCount nodes {{ occurredAt commitCount }}
                    }}
                  }}
                }}""" for index, (start, end) in enumerate(QUARTERS))
            user = panels.graphql(f"""{{ user(login: {panels.quoted(panels.USER)}) {{
                calendar: contributionsCollection{panels.year_span(year)} {{
                  contributionCalendar {{ weeks {{ contributionDays {{ date contributionCount }} }} }}
                }}
                {quarters}
            }} }}""")["user"]
            for week in user["calendar"]["contributionCalendar"]["weeks"]:
                for entry in week["contributionDays"]:
                    if entry["date"].startswith(str(year)):
                        counts[entry["date"]] = entry["contributionCount"]
            for index in range(len(QUARTERS)):
                for entry in user[f"q{index}"]["commitContributionsByRepository"]:
                    repository, name = entry["repository"], entry["repository"]["nameWithOwner"]
                    if entry["contributions"]["totalCount"] > panels.PAGE_SIZE:
                        print(f"{year} Q{index + 1}: only the latest {panels.PAGE_SIZE} commit days of a repository are in the calendar",
                              file=sys.stderr)
                    language = panels.commit_language(repository)
                    for node in entry["contributions"]["nodes"]:
                        date = contribution_day(node["occurredAt"])
                        active[name].add(date)
                        if not repository["isPrivate"]:
                            languages[date][language] += node["commitCount"]
                        if panels.is_shown(repository):
                            named[date][name] += node["commitCount"]
                            commit_languages[name] = language
    except SystemExit as error:
        print(f"Calendar history not read; the page uses the last cached history, if any\n{error}", file=sys.stderr)
        return None
    code = []
    for repository in data["repositories"]:
        sizes = {edge["node"]["name"]: edge["size"] for edge in repository["languages"]["edges"]
                 if edge["node"]["name"] not in panels.IGNORED_LANGUAGES}
        if sizes:
            code.append({"languages": sizes, "days": sorted(active.get(repository["nameWithOwner"], ()))})
    return {
        "days": dict(sorted(counts.items())),
        "named": {date: [[name, commits, commit_languages[name]] for name, commits in repositories.most_common()]
                  for date, repositories in named.items()},
        "languages": {date: dict(by_language) for date, by_language in languages.items()},
        "code": code,
    }


def history_days(history, calendar):
    first = calendar["days"][0]["date"]
    return [{"date": date, "count": count, "repositories": history["named"].get(date, [])}
            for date, count in history["days"].items() if date < first]


def month_ranges(dates):
    months = defaultdict(list)
    for date in dates:
        months[date[:7]].append(date)
    return months


def upstream(data, history):
    entries, merged = [], merged_repositories(data)
    for pull_request in data["merged"]:
        repository = pull_request["repository"]
        if panels.is_shown(repository):
            entries.append({
                "kind": "pull", "date": pull_request["mergedAt"], "title": pull_request["title"], "url": pull_request["url"],
                "repository": repository["nameWithOwner"], "repositoryUrl": repository["url"], "stars": repository["stargazerCount"],
                "additions": pull_request["additions"], "deletions": pull_request["deletions"],
            })
    dates = defaultdict(list)
    for name, authored in data["external_commits"]:
        dates[name].append(authored)
    for name, authored in dates.items():
        repository = data["metadata"].get(name)
        if (repository and panels.is_shown(repository) and name not in merged
                and not is_pull_request_copy(repository, merged)):
            entries += [{"kind": "commits", "date": max(month), "first": min(month), "commits": len(month),
                         "repository": name, "repositoryUrl": repository["url"], "stars": repository["stargazerCount"]}
                        for month in month_ranges(authored).values()]
    for name, repository in (history or {}).get("commits", {}).items():
        days = repository["days"]
        entries += [{"kind": "own", "date": max(month), "first": min(month), "commits": sum(days[date] for date in month),
                     "repository": name, "repositoryUrl": repository["url"], "stars": repository["stars"]}
                    for month in month_ranges(days).values()]
    entries += [{"kind": "created", "date": repository["date"], "repository": repository["repository"],
                 "repositoryUrl": repository["url"], "stars": repository["stars"]}
                for repository in (history or {}).get("created", [])]
    return sorted(entries, key=lambda entry: entry["date"], reverse=True)


def authored_releases(names):
    if not names:
        return []
    aliases = "\n".join(
        f"""r{index}: repository(owner: {panels.quoted(name.split("/")[0])}, name: {panels.quoted(name.split("/")[1])}) {{
          nameWithOwner url stargazerCount isPrivate
          releases(first: {panels.RELEASES_PER_REPOSITORY}, orderBy: {{field: CREATED_AT, direction: DESC}}) {{
            nodes {{ name tagName url publishedAt author {{ login }} releaseAssets(first: {panels.ASSETS_PER_RELEASE}) {{ nodes {{ downloadCount }} }} }}
          }}
        }}"""
        for index, name in enumerate(names)
    )
    result = panels.graphql(f"{{ {aliases} }}")
    repositories = []
    for index in range(len(names)):
        repository = result[f"r{index}"]
        if repository and not repository["isPrivate"]:
            nodes = [node for node in repository["releases"]["nodes"]
                     if node["publishedAt"] and (node["author"] or {}).get("login", "").lower() == panels.USER.lower()]
            if nodes:
                repositories.append({**repository, "name": repository["nameWithOwner"], "releases": {"nodes": nodes}})
    return repositories


def releases(data, upstream_releases, roles):
    published, reach = [], []
    for repository in [*data["repositories"], *upstream_releases]:
        if repository["name"] == panels.USER:
            continue
        nodes = [node for node in repository["releases"]["nodes"] if node["publishedAt"]]
        downloads = [sum(asset["downloadCount"] for asset in node["releaseAssets"]["nodes"]) for node in nodes]
        role = roles.get(repository["name"], "maintainer")
        published += [{"repository": repository["name"], "repositoryUrl": repository["url"], "name": node["name"] or node["tagName"],
                       "tag": node["tagName"], "url": node["url"], "date": node["publishedAt"], "downloads": count,
                       "role": role}
                      for node, count in zip(nodes, downloads)]
        if nodes or repository["stargazerCount"]:
            reach.append({"repository": repository["name"], "url": repository["url"], "stars": repository["stargazerCount"],
                          "releases": len(nodes), "downloads": sum(downloads), "role": role})
    return {
        "releases": sorted(published, key=lambda release: release["date"], reverse=True),
        "reach": sorted(reach, key=lambda row: (-row["downloads"], -row["stars"], row["repository"].lower())),
    }


def window_start(data):
    return data["last_year"]["contributionCalendar"]["weeks"][0]["contributionDays"][0]["date"]


def private_contributions(years):
    by_repository = " ".join(f"{kind}(maxRepositories: 100) {{ repository {{ isPrivate }} contributions {{ totalCount }} }}"
                             for kind in CONTRIBUTION_KINDS)
    windows = {LAST_YEAR: "", **{f"y{year}": panels.year_span(year) for year in years}}
    aliases = "\n".join(f"""{alias}: contributionsCollection{span} {{
          restrictedContributionsCount {by_repository}
          repositoryContributions(first: 100) {{ nodes {{ repository {{ isPrivate }} }} }}
        }}""" for alias, span in windows.items())
    collections = panels.graphql(f"{{ user(login: {panels.quoted(panels.USER)}) {{ {aliases} }} }}")["user"]

    def private(collection):
        visible = sum(entry["contributions"]["totalCount"] for kind in CONTRIBUTION_KINDS
                      for entry in collection[kind] if entry["repository"]["isPrivate"])
        created = sum(node["repository"]["isPrivate"] for node in collection["repositoryContributions"]["nodes"])
        return collection["restrictedContributionsCount"] + visible + created

    return {LAST_YEAR: private(collections[LAST_YEAR]), **{year: private(collections[f"y{year}"]) for year in years}}


def stargazers(repositories, since):
    names = [repository["name"] for repository in repositories if repository["stargazerCount"]]
    stars, cursors = {name: [] for name in names}, {name: None for name in names}
    complete = True
    while cursors:
        aliases = "\n".join(
            f"""r{index}: repository(owner: {panels.quoted(panels.USER)}, name: {panels.quoted(name)}) {{
              stargazers(first: {panels.PAGE_SIZE}, orderBy: {{field: STARRED_AT, direction: DESC}}{f", after: {panels.quoted(cursor)}" if cursor else ""}) {{
                pageInfo {{ hasNextPage endCursor }} edges {{ starredAt }}
              }}
            }}"""
            for index, (name, cursor) in enumerate(cursors.items()))
        result = panels.graphql(f"{{ {aliases} rateLimit {{ remaining }} }}")
        following = {}
        for index, name in enumerate(cursors):
            page = result[f"r{index}"]["stargazers"]
            stars[name] += [edge["starredAt"] for edge in page["edges"]]
            if page["pageInfo"]["hasNextPage"] and stars[name] and stars[name][-1][:10] >= since:
                following[name] = page["pageInfo"]["endCursor"]
        if following and result["rateLimit"]["remaining"] < RATE_LIMIT_RESERVE:
            print(f"GitHub rate limit low; stars before the last page of {', '.join(following)} are not counted", file=sys.stderr)
            complete = False
            break
        cursors = following
    return stars, complete


def supplement(data, fresh):
    made_for = {"window": window_start(data), "years": sorted(data["years"])}
    stored = pickle.loads(SUPPLEMENT_CACHE.read_bytes()) if SUPPLEMENT_CACHE and SUPPLEMENT_CACHE.exists() else {}
    cached = stored if not fresh and stored.get("made_for") == made_for else {}
    fetched, complete = {}, True
    if "private" not in cached:
        fetched["private"] = private_contributions(made_for["years"])
    if "stargazers" not in cached:
        fetched["stargazers"], complete = stargazers(data["repositories"], made_for["window"])
    if "social" not in cached:
        fetched["social"] = social_accounts()
    if "history" not in cached:
        fetched["history"] = public_history(made_for["years"])
    if "calendar_history" not in cached:
        fetched["calendar_history"] = calendar_history(data)
    keep = {key: value for key, value in fetched.items()
            if (key != "stargazers" or complete) and (key not in ("social", "history", "calendar_history") or value is not None)}
    if keep and SUPPLEMENT_CACHE:
        SUPPLEMENT_CACHE.write_bytes(pickle.dumps({**cached, **keep, "made_for": made_for}))
    found = {**cached, **fetched}
    return {"private": found["private"], "stargazers": found["stargazers"], "social": found["social"] or [],
            "history": found["history"] or stored.get("history"),
            "calendar_history": found["calendar_history"] or stored.get("calendar_history")}


def gather():
    fresh = not (CACHE and Path(CACHE).exists())
    if not fresh:
        gathered = pickle.loads(Path(CACHE).read_bytes())
    else:
        data = panels.fetch(SITE_MONTHS)
        gathered = {
            "data": data, "profile": profile(), "organizations": public_organizations(),
            "upstream_releases": authored_releases(sorted(name for name, repository in data["metadata"].items() if repository)),
        }
        if CACHE:
            Path(CACHE).write_bytes(pickle.dumps(gathered))
    return {**gathered, **supplement(gathered["data"], fresh)}


def stars_gained(data, stargazers):
    since = window_start(data)
    gained = Counter({name: sum(starred[:10] >= since for starred in dates)
                      for name, dates in stargazers.items() if name != panels.USER})
    return {"gained": sum(gained.values()), "repositories": [[name, count] for name, count in gained.most_common() if count]}


def site_data(gathered, summary):
    data, upstream_releases, private = gathered["data"], gathered["upstream_releases"], gathered["private"]
    project_rows = projects(data, gathered["organizations"], upstream_releases)
    generated = dt.datetime.now(dt.timezone.utc)
    calendar, history = calendar_days(data, private[LAST_YEAR]), gathered["calendar_history"]
    return {
        "generated": generated.isoformat(timespec="minutes"),
        "profile": {key: gathered["profile"].get(key) for key in PROFILE_FIELDS},
        "quotes": accepted_quotes(),
        "social": gathered["social"],
        "themes": panels.THEMES,
        "calendar": calendar,
        "calendarHistory": history_days(history, calendar) if history else [],
        "codeActivity": history["code"] if history else [],
        "languageActivity": language_activity(data["months"], summary, history),
        "years": [{"year": year, "total": entry["total"], "private": min(private.get(year, 0), entry["total"]),
                   "languages": dict(entry["languages"])}
                  for year, entry in data["years"].items()],
        "stars": stars_gained(data, gathered["stargazers"]),
        "languages": code_languages(data),
        "projects": project_rows,
        "upstream": upstream(data, gathered["history"]),
        **releases(data, upstream_releases, {row["name"]: row["role"] for row in project_rows}),
    }


def write_site(content):
    template = TEMPLATE.read_text(encoding="utf-8")
    if DATA_PLACEHOLDER not in template:
        sys.exit(f"{TEMPLATE} is missing its data placeholder; page left unchanged")
    payload = json.dumps(content, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(template.replace(DATA_PLACEHOLDER, payload), encoding="utf-8", newline="\n")
    shutil.copytree(FONTS, OUTPUT.parent / "fonts", dirs_exist_ok=True)


def main():
    gathered = gather()
    summary = panels.summarize(gathered["data"])
    panels.write_panels(summary)
    content = site_data(gathered, summary)
    write_site(content)
    card.write(content)


if __name__ == "__main__":
    main()
