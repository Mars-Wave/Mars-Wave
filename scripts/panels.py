import datetime as dt
import json
import os
import subprocess
import sys
from collections import Counter
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER = os.environ.get("PROFILE_USER") or os.environ.get("GITHUB_REPOSITORY_OWNER") or sys.exit("set PROFILE_USER to a GitHub login")
OUTPUT = Path(os.environ.get("PROFILE_PANELS", ROOT / "panels"))
IGNORED_LANGUAGES = {"HTML", "CSS", "CMake", "Makefile", "Roff", "AIDL", "VBScript", "Batchfile", "Dockerfile"}
TOP_LANGUAGES = 8
LIST_ROWS = 6
MONTHS_SHOWN = 12
MONTHLY_LANGUAGES = 5
SMOOTHING_MONTHS = 3
PANEL_MONTHS = MONTHS_SHOWN + SMOOTHING_MONTHS - 1
RELEASES_PER_REPOSITORY = 20
ASSETS_PER_RELEASE = 20
LANGUAGE_ROW = 22
LIST_ROW = 40
DAYS_PER_MONTH = 31
PAGE_SIZE = 100
SEARCH_RESULT_LIMIT = 1000
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

FULL_WIDTH = 820
HALF_WIDTH = 400
PADDING = 20
HEADER = 52
TITLE_SIZE = 14
TEXT_SIZE = 12
SMALL_SIZE = 11
CHARACTER_WIDTH = 0.6

CELL = 11
CELL_STEP = 14
MONTH_LABEL_GAP = 3
LEGEND_GAP = 6
WEEKDAY_LABELS = {1: "Mon", 3: "Wed", 5: "Fri"}

SHARE_GUTTER = 36
SHARE_HEIGHT = 170
KEY_GUTTER = 110
KEY_SWATCH = 14
KEY_SPACING = 16
MARKER_RADIUS = 3.5
SHARE_TICKS = (0, 0.5, 1)

THEMES = {
    "light": {
        "text": "#1f2328", "muted": "#59636e", "border": "#d0d7de", "rule": "#d0d7de", "bar": "#0969da",
        "calendar": ["#eff2f5", "#aceebb", "#4ac26b", "#2da44e", "#116329"],
        "surface": "#ffffff", "series": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"], "other": "#afb8c1",
    },
    "dark": {
        "text": "#f0f6fc", "muted": "#9198a1", "border": "#3d444d", "rule": "#3d444d", "bar": "#4493f8",
        "calendar": ["#151b23", "#033a16", "#196c2e", "#2ea043", "#56d364"],
        "surface": "#0d1117", "series": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"], "other": "#656c76",
    },
}

REPOSITORY_FIELDS = "nameWithOwner isPrivate isFork stargazerCount primaryLanguage { name } owner { login }"
PROJECT_FIELDS = f"""{REPOSITORY_FIELDS} name url description homepageUrl pushedAt isArchived parent {{ nameWithOwner }}
    repositoryTopics(first: 20) {{ nodes {{ topic {{ name }} }} }}
    languages(first: 20, orderBy: {{field: SIZE, direction: DESC}}) {{ edges {{ size node {{ name }} }} }}"""


def gh(*arguments):
    result = subprocess.run(["gh", "api", *arguments], capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        sys.exit(f"GitHub query failed; panels left unchanged\n{result.stderr}")
    return json.loads(result.stdout)


def graphql(query):
    return gh("graphql", "-f", f"query={query}")["data"]


def quoted(value):
    return json.dumps(value)


def year_span(year):
    return f"(from: {quoted(f'{year}-01-01T00:00:00Z')}, to: {quoted(f'{year}-12-31T23:59:59Z')})"


def is_shown(repository):
    return not repository["isPrivate"] and repository["nameWithOwner"] != f"{USER}/{USER}"


def is_own_fork(repository):
    return repository["isFork"] and repository["owner"]["login"].lower() == USER.lower()


def latest(entry):
    nodes = entry["contributions"]["nodes"]
    return nodes[0]["occurredAt"] if nodes else ""


def fetch(months=PANEL_MONTHS):
    user = graphql(f"""{{ user(login: {quoted(USER)}) {{ contributionsCollection {{
        contributionYears
        contributionCalendar {{ totalContributions weeks {{ contributionDays {{ date contributionCount }} }} }}
        commitContributionsByRepository(maxRepositories: 100) {{
          repository {{ {REPOSITORY_FIELDS} }}
          contributions(first: {PAGE_SIZE}, orderBy: {{field: OCCURRED_AT, direction: DESC}}) {{
            totalCount nodes {{ occurredAt commitCount }}
          }}
        }}
        pullRequestContributionsByRepository(maxRepositories: 100) {{
          repository {{ {REPOSITORY_FIELDS} }}
          contributions(first: 1, orderBy: {{direction: DESC}}) {{ totalCount nodes {{ occurredAt }} }}
        }}
    }} }} }}""")["user"]["contributionsCollection"]
    commits, merged = external_commits(), merged_pull_requests()
    contributed = {entry["repository"]["nameWithOwner"]
                   for kind in ("commitContributionsByRepository", "pullRequestContributionsByRepository")
                   for entry in user[kind] if entry["repository"]["owner"]["login"].lower() != USER.lower()}
    external = {name for name, _ in commits} | {pull["repository"]["nameWithOwner"] for pull in merged} | contributed
    return {
        "last_year": user,
        "years": yearly_totals(user["contributionYears"]),
        "repositories": own_repositories(),
        "merged": merged,
        "external_commits": commits,
        "metadata": repository_metadata(sorted(external)),
        "months": monthly_commits(months),
    }


def rolling_months(months):
    return {
        start: (commits, sum((counts for _, counts in months[index - SMOOTHING_MONTHS + 1:index + 1]), Counter()))
        for index, (start, commits) in enumerate(months)
        if index >= SMOOTHING_MONTHS - 1
    }


def month_start(month_index):
    return dt.date(month_index // 12, month_index % 12 + 1, 1)


def monthly_commits(count):
    today = dt.datetime.now(dt.timezone.utc).date()
    current = today.year * 12 + today.month - 1
    spans = [(month_start(index), month_start(index + 1) - dt.timedelta(days=1))
             for index in range(current - count + 1, current + 1)]
    aliases = "\n".join(
        f"""m{index}: contributionsCollection(from: {quoted(f"{start}T00:00:00Z")}, to: {quoted(f"{end}T23:59:59Z")}) {{
          commitContributionsByRepository(maxRepositories: 100) {{
            repository {{ isPrivate primaryLanguage {{ name }} }}
            contributions(first: {DAYS_PER_MONTH}) {{ totalCount nodes {{ occurredAt commitCount }} }}
          }}
        }}"""
        for index, (start, end) in enumerate(spans)
    )
    months = graphql(f"{{ user(login: {quoted(USER)}) {{ {aliases} }} }}")["user"]
    return {start: months[f"m{index}"]["commitContributionsByRepository"] for index, (start, _) in enumerate(spans)}


def commit_language(repository):
    language = (repository["primaryLanguage"] or {}).get("name")
    return language if language and language not in IGNORED_LANGUAGES else "Other"


def language_commits(entries):
    commits = Counter()
    for entry in entries:
        if not entry["repository"]["isPrivate"]:
            commits[commit_language(entry["repository"])] += entry["contributions"]["totalCount"]
    return commits


def yearly_totals(years):
    aliases = "\n".join(
        f"""y{year}: contributionsCollection{year_span(year)} {{
          contributionCalendar {{ totalContributions }}
          commitContributionsByRepository(maxRepositories: 100) {{
            repository {{ isPrivate primaryLanguage {{ name }} }}
            contributions(first: 1) {{ totalCount }}
          }}
        }}"""
        for year in years
    )
    totals = graphql(f"{{ user(login: {quoted(USER)}) {{ {aliases} }} }}")["user"]
    return {
        year: {
            "total": totals[f"y{year}"]["contributionCalendar"]["totalContributions"],
            "languages": language_commits(totals[f"y{year}"]["commitContributionsByRepository"]),
        }
        for year in sorted(years)
    }


def own_repositories():
    repositories, cursor = [], None
    while True:
        after = f", after: {quoted(cursor)}" if cursor else ""
        page = graphql(f"""{{ user(login: {quoted(USER)}) {{
            repositories(first: {PAGE_SIZE}, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC{after}) {{
              pageInfo {{ hasNextPage endCursor }}
              nodes {{
                {PROJECT_FIELDS}
                releases(first: {RELEASES_PER_REPOSITORY}, orderBy: {{field: CREATED_AT, direction: DESC}}) {{
                  nodes {{ name tagName url publishedAt releaseAssets(first: {ASSETS_PER_RELEASE}) {{ nodes {{ downloadCount }} }} }}
                }}
              }}
            }}
        }} }}""")["user"]["repositories"]
        repositories += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return repositories
        cursor = page["pageInfo"]["endCursor"]


def merged_pull_requests():
    search = graphql(f"""{{ search(query: {quoted(f"is:pr is:merged author:{USER} -user:{USER}")}, type: ISSUE, first: {PAGE_SIZE}) {{
        issueCount
        nodes {{ ... on PullRequest {{ title url mergedAt additions deletions repository {{ {REPOSITORY_FIELDS} url }} }} }}
    }} }}""")["search"]
    if search["issueCount"] > PAGE_SIZE:
        print(f"only the first {PAGE_SIZE} of {search['issueCount']} merged pull requests are counted", file=sys.stderr)
    return search["nodes"]


def external_commits():
    commits, page = [], 1
    while True:
        result = gh("-X", "GET", "search/commits", "-f", f"q=author:{USER} -user:{USER}",
                    "-f", f"per_page={PAGE_SIZE}", "-f", f"page={page}")
        if result["incomplete_results"]:
            sys.exit("GitHub returned incomplete commit search results; panels left unchanged")
        commits += [(item["repository"]["full_name"], item["commit"]["author"]["date"]) for item in result["items"]]
        if len(result["items"]) < PAGE_SIZE or page * PAGE_SIZE >= SEARCH_RESULT_LIMIT:
            return commits
        page += 1


def repository_metadata(names):
    if not names:
        return {}
    aliases = "\n".join(
        f"r{index}: repository(owner: {quoted(name.split('/')[0])}, name: {quoted(name.split('/')[1])}) {{ {PROJECT_FIELDS} }}"
        for index, name in enumerate(names)
    )
    data = graphql(f"{{ {aliases} }}")
    return {name: data[f"r{index}"] for index, name in enumerate(names)}


def summarize(data):
    last_year = data["last_year"]

    recent = {}
    for kind in ("commitContributionsByRepository", "pullRequestContributionsByRepository"):
        for entry in last_year[kind]:
            repository = entry["repository"]
            if not is_shown(repository) or is_own_fork(repository):
                continue
            row = recent.setdefault(repository["nameWithOwner"], {"repository": repository, "commits": 0, "pulls": 0, "last": ""})
            row["last"] = max(row["last"], latest(entry))
            row["pulls" if kind.startswith("pullRequest") else "commits"] = entry["contributions"]["totalCount"]

    external = {}
    for name, count in Counter(name for name, _ in data["external_commits"]).items():
        repository = data["metadata"].get(name)
        if repository and is_shown(repository):
            external[name] = {"repository": repository, "merged": 0, "commits": count}
    for pull_request in data["merged"]:
        repository = pull_request["repository"]
        name = repository["nameWithOwner"]
        if is_shown(repository):
            external.setdefault(name, {"repository": repository, "merged": 0, "commits": 0})["merged"] += 1
    for name in external.keys() & recent.keys():
        external[name]["commits"] = max(external[name]["commits"], recent[name]["commits"])

    languages = Counter()
    for repository in data["repositories"]:
        for edge in repository["languages"]["edges"]:
            if edge["node"]["name"] not in IGNORED_LANGUAGES:
                languages[edge["node"]["name"]] += edge["size"]

    return {
        "months": rolling_months([(start, language_commits(entries)) for start, entries in list(data["months"].items())[-PANEL_MONTHS:]]),
        "calendar": last_year["contributionCalendar"],
        "years": {year: entry["total"] for year, entry in data["years"].items()},
        "languages": languages,
        "recent": sorted(recent.values(), key=lambda row: row["last"], reverse=True)[:LIST_ROWS],
        "external": sorted(external.values(), key=lambda row: (-row["repository"]["stargazerCount"], -row["commits"]))[:LIST_ROWS],
    }


def text_width(content, size):
    return len(content) * size * CHARACTER_WIDTH


def fit(text, size, width):
    limit = int(width / (size * CHARACTER_WIDTH))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def plural(count, word):
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def short_number(value):
    return f"{value / 1000:.1f}k".replace(".0k", "k") if value >= 1000 else str(value)


def day_month_year(timestamp):
    return f"{int(timestamp[8:10])} {MONTHS[int(timestamp[5:7]) - 1]} {timestamp[:4]}"


def short_name(repository):
    owner, name = repository["nameWithOwner"].split("/")
    return name if owner.lower() == USER.lower() else repository["nameWithOwner"]


def text(x, y, content, size=TEXT_SIZE, fill="text", anchor="start", weight=400):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}" '
            f'class="{fill}">{escape(content)}</text>')


def panel(width, height, title, summary, body, theme):
    colors = THEMES[theme]
    style = (f'text{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans",Helvetica,Arial,sans-serif}}'
             f'.text{{fill:{colors["text"]}}}.muted{{fill:{colors["muted"]}}}')
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{escape(title)}: {escape(summary)}">',
        f"<style>{style}</style>",
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="6" fill="none" stroke="{colors["border"]}"/>',
        text(PADDING, 32, title, TITLE_SIZE, weight=600),
        text(width - PADDING, 32, summary, TEXT_SIZE, "muted", "end"),
        *body,
        "</svg>",
    ])


def calendar_levels(days):
    active = sorted(day["contributionCount"] for day in days if day["contributionCount"])
    if not active:
        return lambda count: 0
    quartiles = [active[len(active) * step // 4] for step in (1, 2, 3)]
    return lambda count: 0 if not count else 1 + sum(count > quartile for quartile in quartiles)


def calendar_panel(calendar, theme):
    colors = THEMES[theme]
    weeks = calendar["weeks"]
    days = [day for week in weeks for day in week["contributionDays"]]
    level = calendar_levels(days)
    grid_right = FULL_WIDTH - PADDING
    left, top = grid_right - (len(weeks) * CELL_STEP - (CELL_STEP - CELL)), HEADER + 18
    body, month_labels = [], []
    for column, week in enumerate(weeks):
        month = int(week["contributionDays"][0]["date"][5:7])
        if not month_labels or month_labels[-1][1] != month:
            if month_labels and column - month_labels[-1][0] < MONTH_LABEL_GAP:
                month_labels.pop()
            month_labels.append((column, month))
        for day in week["contributionDays"]:
            row = dt.date.fromisoformat(day["date"]).isoweekday() % 7
            body.append(f'<rect x="{left + column * CELL_STEP}" y="{top + row * CELL_STEP}" width="{CELL}" height="{CELL}" '
                        f'rx="2" fill="{colors["calendar"][level(day["contributionCount"])]}"/>')
    for column, month in month_labels:
        if column <= len(weeks) - MONTH_LABEL_GAP:
            body.append(text(left + column * CELL_STEP, top - 8, MONTHS[month - 1], SMALL_SIZE, "muted"))
    for row, label in WEEKDAY_LABELS.items():
        body.append(text(PADDING, top + row * CELL_STEP + CELL - 1, label, SMALL_SIZE, "muted"))
    legend_y = top + 7 * CELL_STEP + 14
    swatches_left = grid_right - text_width("More", SMALL_SIZE) - LEGEND_GAP - (len(colors["calendar"]) * CELL_STEP - (CELL_STEP - CELL))
    body.append(text(swatches_left - LEGEND_GAP, legend_y + CELL - 1, "Less", SMALL_SIZE, "muted", "end"))
    for index, color in enumerate(colors["calendar"]):
        body.append(f'<rect x="{round(swatches_left + index * CELL_STEP, 1)}" y="{legend_y}" width="{CELL}" height="{CELL}" rx="2" fill="{color}"/>')
    body.append(text(grid_right, legend_y + CELL - 1, "More", SMALL_SIZE, "muted", "end"))
    height = legend_y + CELL + PADDING
    return panel(FULL_WIDTH, height, "Contributions", f"{calendar['totalContributions']:,} in the last year", body, theme)


def rounded_column(x, baseline, width, height, fill):
    radius = min(4, width / 2, height)
    return (f'<path d="M{x},{baseline} V{baseline - height + radius} Q{x},{baseline - height} {x + radius},{baseline - height} '
            f'H{x + width - radius} Q{x + width},{baseline - height} {x + width},{baseline - height + radius} V{baseline} Z" fill="{fill}"/>')


def years_panel(years, theme, height):
    colors = THEMES[theme]
    plot_top, baseline = HEADER + 22, height - PADDING - 22
    step = (HALF_WIDTH - 2 * PADDING) / len(years)
    width = min(32, step * 0.6)
    peak = max(years.values()) or 1
    body = []
    for index, (year, total) in enumerate(sorted(years.items())):
        x = PADDING + index * step + (step - width) / 2
        column = (baseline - plot_top) * total / peak
        if column:
            body.append(rounded_column(round(x, 1), baseline, round(width, 1), round(column, 1), colors["bar"]))
        body.append(text(round(x + width / 2, 1), round(baseline - column - 6, 1), short_number(total), SMALL_SIZE, "muted", "middle"))
        body.append(text(round(x + width / 2, 1), baseline + 16, str(year), SMALL_SIZE, "muted", "middle"))
    body.append(f'<line x1="{PADDING}" x2="{HALF_WIDTH - PADDING}" y1="{baseline + 0.5}" y2="{baseline + 0.5}" stroke="{colors["rule"]}"/>')
    return panel(HALF_WIDTH, height, "Contributions per year", f"{sum(years.values()):,} since {min(years)}", body, theme)


def monthly_series(months):
    totals = sum(months.values(), Counter())
    shown = [language for language, _ in totals.most_common() if language != "Other"][:MONTHLY_LANGUAGES]
    return shown + (["Other"] if set(totals) - set(shown) else [])


def folded(counts, series):
    named = {language: counts[language] for language in series if language != "Other"}
    return {**named, "Other": sum(counts.values()) - sum(named.values())} if "Other" in series else named


def spread(targets, top, bottom):
    order = sorted(range(len(targets)), key=lambda index: targets[index])
    placed = [targets[index] for index in order]
    for position in range(1, len(placed)):
        placed[position] = max(placed[position], placed[position - 1] + KEY_SPACING)
    placed[-1] = min(placed[-1], bottom)
    for position in range(len(placed) - 2, -1, -1):
        placed[position] = min(placed[position], placed[position + 1] - KEY_SPACING)
    placed = [max(value, top) for value in placed]
    result = [0.0] * len(targets)
    for position, index in enumerate(order):
        result[index] = placed[position]
    return result


def runs(points):
    current, result = [], []
    for point in points:
        if point is None:
            result, current = result + ([current] if current else []), []
        else:
            current.append(point)
    return result + ([current] if current else [])


def monthly_languages_panel(months, theme):
    colors = THEMES[theme]
    series = monthly_series({start: commits for start, (commits, _) in months.items()})
    strokes = {language: colors["series"][index] for index, language in enumerate(series) if language != "Other"}
    strokes["Other"] = colors["other"]
    plot_left, plot_right = PADDING + SHARE_GUTTER, FULL_WIDTH - PADDING - KEY_GUTTER
    plot_top = HEADER + 24
    baseline = plot_top + SHARE_HEIGHT
    body = []
    for tick in SHARE_TICKS:
        y = round(baseline - tick * SHARE_HEIGHT, 1) + 0.5
        body.append(f'<line x1="{plot_left}" x2="{plot_right}" y1="{y}" y2="{y}" stroke="{colors["rule"]}" '
                    f'stroke-opacity="{1 if tick == 0 else 0.5}"/>')
        body.append(text(plot_left - 8, round(y + 4, 1), f"{tick:.0%}", SMALL_SIZE, "muted", "end"))
    step = (plot_right - plot_left) / (len(months) - 1)
    points = {language: [] for language in series}
    for index, (start, (commits, window)) in enumerate(months.items()):
        x = round(plot_left + index * step, 1)
        total = sum(window.values())
        shares = folded(window, series)
        for language in series:
            points[language].append((x, round(baseline - SHARE_HEIGHT * shares[language] / total, 1), shares[language]) if total else None)
        body.append(text(x, plot_top - 14, f"{sum(commits.values()):,}", SMALL_SIZE, "muted", "middle"))
        label = f"{MONTHS[start.month - 1]} {start.year}" if index == 0 or start.month == 1 else MONTHS[start.month - 1]
        body.append(text(x, baseline + 18, label, SMALL_SIZE, "muted", "middle"))
    for language in reversed(series):
        for run in runs(points[language]):
            if len(run) > 1:
                path = " ".join(f"{x},{y}" for x, y, _ in run)
                body.append(f'<polyline points="{path}" fill="none" stroke="{strokes[language]}" stroke-width="2" '
                            f'stroke-linejoin="round" stroke-linecap="round"/>')
            body += [f'<circle cx="{x}" cy="{y}" r="{MARKER_RADIUS}" fill="{strokes[language]}" stroke="{colors["surface"]}" stroke-width="2"/>'
                     for x, y, share in run if share]
    last = max((index for index, (_, window) in enumerate(months.values()) if sum(window.values())), default=None)
    targets = [points[language][last][1] if last is not None else baseline for language in series]
    key_left = plot_right + 16
    for language, y in zip(series, spread(targets, plot_top, baseline)):
        y = round(y, 1)
        body.append(f'<line x1="{key_left}" x2="{key_left + KEY_SWATCH}" y1="{y}" y2="{y}" stroke="{strokes[language]}" '
                    f'stroke-width="3" stroke-linecap="round"/>')
        body.append(text(key_left + KEY_SWATCH + 6, round(y + 4, 1), language, SMALL_SIZE))
    height = baseline + 18 + PADDING
    summary = "share of commits by language · commits per month on top"
    return panel(FULL_WIDTH, height, "Languages over time", summary, body, theme)


def ranked_languages(languages):
    total = sum(languages.values())
    top = languages.most_common(TOP_LANGUAGES)
    rest = total - sum(size for _, size in top)
    rows = [(name, size / total) for name, size in top]
    return rows + ([("Other", rest / total)] if rest else [])


def languages_panel(languages, theme, height):
    colors = THEMES[theme]
    rows = ranked_languages(languages)
    label_width, value_width = 92, 44
    bar_left, bar_right = PADDING + label_width, HALF_WIDTH - PADDING - value_width
    peak = max(share for _, share in rows)
    body = []
    for index, (name, share) in enumerate(rows):
        y = HEADER + 8 + index * LANGUAGE_ROW
        length = max(2, (bar_right - bar_left) * share / peak)
        body.append(text(PADDING, y + 10, name, TEXT_SIZE))
        body.append(f'<rect x="{bar_left}" y="{y}" width="{round(length, 1)}" height="12" rx="2" fill="{colors["bar"]}"/>')
        body.append(text(HALF_WIDTH - PADDING, y + 10, f"{share:.0%}" if share >= 0.01 else "<1%", TEXT_SIZE, "muted", "end"))
    summary = f"{len(languages)} languages by code size"
    return panel(HALF_WIDTH, height, "Languages", summary, body, theme)


def list_panel(title, summary, rows, theme, height):
    body = []
    for index, (name, details) in enumerate(rows):
        y = HEADER + 12 + index * LIST_ROW
        body.append(text(PADDING, y, fit(name, TEXT_SIZE, HALF_WIDTH - 2 * PADDING), TEXT_SIZE, weight=600))
        body.append(text(PADDING, y + 17, fit(details, SMALL_SIZE, HALF_WIDTH - 2 * PADDING), SMALL_SIZE, "muted"))
    return panel(HALF_WIDTH, height, title, summary, body, theme)


def recent_rows(recent):
    rows = []
    for row in recent:
        repository = row["repository"]
        details = [repository["primaryLanguage"]["name"]] if repository["primaryLanguage"] else []
        details += [plural(row["commits"], "commit")] if row["commits"] else []
        details += [plural(row["pulls"], "pull request")] if row["pulls"] else []
        details += [day_month_year(row["last"])] if row["last"] else []
        rows.append((short_name(repository), " · ".join(details)))
    return rows


def external_rows(external):
    rows = []
    for row in external:
        repository = row["repository"]
        details = [f"★ {short_number(repository['stargazerCount'])}"]
        details += [plural(row["merged"], "merged pull request")] if row["merged"] else []
        details += [plural(row["commits"], "commit")] if row["commits"] else []
        rows.append((repository["nameWithOwner"], " · ".join(details)))
    return rows


def list_height(rows):
    return HEADER + 12 + rows * LIST_ROW + 2


def main():
    write_panels(summarize(fetch()))


def write_panels(summary):
    if not summary["years"] or not summary["languages"]:
        sys.exit("GitHub returned no contributions or languages; panels left unchanged")
    stats_height = max(HEADER + 8 + len(ranked_languages(summary["languages"])) * LANGUAGE_ROW + 6, 220)
    activity_height = list_height(max(len(summary["recent"]), len(summary["external"]), 1))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for theme in THEMES:
        rendered = {
            "contributions": calendar_panel(summary["calendar"], theme),
            "languages": languages_panel(summary["languages"], theme, stats_height),
            "years": years_panel(summary["years"], theme, stats_height),
            "language-months": monthly_languages_panel(summary["months"], theme),
            "recent": list_panel("Recently active", "last 12 months", recent_rows(summary["recent"]), theme, activity_height),
            "contributed": list_panel("Contributed to", "public repositories", external_rows(summary["external"]), theme, activity_height),
        }
        for name, svg in rendered.items():
            (OUTPUT / f"{name}-{theme}.svg").write_text(svg + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
