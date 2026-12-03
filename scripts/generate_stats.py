#!/usr/bin/env python3
"""Generate static GitHub stats and top-languages SVG cards via GitHub GraphQL API.

Uses only the Python standard library and works with the built-in GITHUB_TOKEN
in GitHub Actions (no external services or third-party rate limits).
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

GRAPHQL_URL = "https://api.github.com/graphql"
DEFAULT_USERNAME = "Chang-LeHung"
TOP_LANG_LIMIT = 8
# Exclude non-programming / markup noise if desired (keep empty to match github-readme-stats default)
EXCLUDE_LANGS: set[str] = set()


def graphql_query(token: str, query: str, variables: dict | None = None) -> dict:
    payload = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Chang-LeHung-profile-stats",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {body}") from exc
    if "errors" in data:
        raise RuntimeError(f"GitHub GraphQL errors: {data['errors']}")
    return data["data"]


def fetch_user_summary(token: str, username: str) -> dict:
    query = """
    query($login: String!) {
      user(login: $login) {
        login
        createdAt
        followers { totalCount }
        pullRequests { totalCount }
        issues { totalCount }
        repositoriesContributedTo(
          contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]
        ) {
          totalCount
        }
      }
    }
    """
    return graphql_query(token, query, {"login": username})["user"]


def fetch_all_time_commits(token: str, username: str, created_year: int) -> int:
    current_year = dt.datetime.now(dt.timezone.utc).year
    years = list(range(created_year, current_year + 1))
    aliases = []
    for y in years:
        aliases.append(
            f'y{y}: contributionsCollection(from: "{y}-01-01T00:00:00Z", '
            f'to: "{y}-12-31T23:59:59Z") {{ totalCommitContributions restrictedContributionsCount }}'
        )
    query = f"""
    query($login: String!) {{
      user(login: $login) {{
        {' '.join(aliases)}
      }}
    }}
    """
    user_data = graphql_query(token, query, {"login": username})["user"]
    total = 0
    for y in years:
        bucket = user_data.get(f"y{y}") or {}
        total += int(bucket.get("totalCommitContributions", 0))
        total += int(bucket.get("restrictedContributionsCount", 0))
    return total


def fetch_repos_and_languages(token: str, username: str) -> tuple[int, int, list[tuple[str, str, int]]]:
    query = """
    query($login: String!, $cursor: String) {
      user(login: $login) {
        repositories(
          first: 100
          after: $cursor
          ownerAffiliations: OWNER
          orderBy: { field: STARGAZERS, direction: DESC }
        ) {
          pageInfo {
            hasNextPage
            endCursor
          }
          nodes {
            name
            isFork
            stargazerCount
            forkCount
            languages(first: 10, orderBy: { field: SIZE, direction: DESC }) {
              edges {
                size
                node {
                  name
                  color
                }
              }
            }
          }
        }
      }
    }
    """
    total_stars = 0
    total_forks = 0
    lang_bytes: dict[str, int] = {}
    lang_colors: dict[str, str] = {}
    cursor: str | None = None

    while True:
        data = graphql_query(token, query, {"login": username, "cursor": cursor})
        repos = data["user"]["repositories"]
        for node in repos["nodes"]:
            total_stars += int(node.get("stargazerCount", 0))
            total_forks += int(node.get("forkCount", 0))
            if node.get("isFork"):
                continue
            for edge in (node.get("languages") or {}).get("edges", []):
                lang = edge["node"]["name"]
                if lang in EXCLUDE_LANGS:
                    continue
                size = int(edge.get("size", 0))
                if size <= 0:
                    continue
                lang_bytes[lang] = lang_bytes.get(lang, 0) + size
                if lang not in lang_colors:
                    lang_colors[lang] = edge["node"].get("color") or "#858585"
        if not repos["pageInfo"]["hasNextPage"]:
            break
        cursor = repos["pageInfo"]["endCursor"]

    ranked = sorted(
        ((name, lang_colors[name], size) for name, size in lang_bytes.items()),
        key=lambda item: item[2],
        reverse=True,
    )
    return total_stars, total_forks, ranked


def fmt_compact(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}m"
    if n >= 10_000:
        return f"{n / 1_000:.1f}k"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def fmt_comma(n: int) -> str:
    return f"{n:,}"


def render_stats_svg(
    *,
    stars: int,
    commits: int,
    prs: int,
    issues: int,
    contributed: int,
) -> str:
    width = 430
    height = 160

    # Crisp 16x16 Octicon paths
    icons = {
        "star": "M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.751.751 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z",
        "commit": "M11.93 8.5a4.002 4.002 0 0 1-7.86 0H.75a.75.75 0 0 1 0-1.5h3.32a4.002 4.002 0 0 1 7.86 0h3.32a.75.75 0 0 1 0 1.5Zm-1.43-.75a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0Z",
        "pr": "M1.5 3.25a2.25 2.25 0 1 1 3 2.122v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.25 2.25 0 0 1 1.5 3.25Zm5.677-.177L9.573.677A.25.25 0 0 1 10 .854V2.5h1A2.5 2.5 0 0 1 13.5 5v5.628a2.251 2.251 0 1 1-1.5 0V5a1 1 0 0 0-1-1h-1v1.646a.25.25 0 0 1-.427.177L7.177 3.427a.25.25 0 0 1 0-.354ZM3.75 2.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm0 9.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm8.25.75a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Z",
        "issue": "M8 9.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3Z M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0ZM1.5 8a6.5 6.5 0 1 0 13 0 6.5 6.5 0 0 0-13 0Z",
        "repo": "M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8Z",
    }

    rows = [
        ("star", "Total Stars Earned", fmt_comma(stars)),
        ("commit", "Total Commits", fmt_comma(commits)),
        ("pr", "Total PRs", fmt_comma(prs)),
        ("issue", "Total Issues", fmt_comma(issues)),
        ("repo", "Contributed to", fmt_comma(contributed)),
    ]

    row_svg = []
    start_y = 32
    row_step = 26
    for idx, (icon_key, label, value) in enumerate(rows):
        y = start_y + idx * row_step
        row_svg.append(
            f'  <g transform="translate(22, {y - 12})">\n'
            f'    <svg width="15" height="15" viewBox="0 0 16 16" fill="#24292f" opacity="0.88">\n'
            f'      <path d="{icons[icon_key]}"/>\n'
            f'    </svg>\n'
            f'    <text x="23" y="12" class="label">{html.escape(label)}:</text>\n'
            f'    <text x="242" y="12" text-anchor="end" class="value">{html.escape(value)}</text>\n'
            f'  </g>'
        )

    cx, cy, r = 348, 80, 44
    circumference = 2 * 3.14159265 * r
    dash_filled = circumference * 0.82
    star_badge = fmt_compact(stars)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="GitHub Stats">
  <title>GitHub Stats</title>
  <defs>
    <linearGradient id="statsBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#f7b2a6"/>
      <stop offset="35%" stop-color="#f9dc9c"/>
      <stop offset="70%" stop-color="#f8f4a6"/>
      <stop offset="100%" stop-color="#b5f4b8"/>
    </linearGradient>
  </defs>
  <style>
    .label {{
      font: 600 13px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: #1f2328;
    }}
    .value {{
      font: 700 13px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: #1f2328;
      font-variant-numeric: tabular-nums;
    }}
    .ring-num {{
      font: 800 21px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: #1f2328;
      font-variant-numeric: tabular-nums;
    }}
    .ring-sub {{
      font: 600 10.5px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: #3d444d;
      letter-spacing: 0.4px;
    }}
  </style>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="8" fill="url(#statsBg)" stroke="rgba(31,35,40,0.12)"/>
{chr(10).join(row_svg)}
  <g>
    <circle cx="{cx}" cy="{cy}" r="{r}" fill="rgba(255,255,255,0.45)" stroke="rgba(31,35,40,0.14)" stroke-width="5.5"/>
    <circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#1f2328" stroke-width="5.5" stroke-linecap="round"
            stroke-dasharray="{dash_filled:.1f} {circumference:.1f}" transform="rotate(-90 {cx} {cy})"/>
    <text x="{cx}" y="{cy + 3}" text-anchor="middle" class="ring-num">{html.escape(star_badge)}</text>
    <text x="{cx}" y="{cy + 19}" text-anchor="middle" class="ring-sub">STARS</text>
  </g>
</svg>
"""


def render_top_langs_svg(
    *,
    ranked_langs: list[tuple[str, str, int]],
) -> str:
    width = 408
    height = 160
    top = ranked_langs[:TOP_LANG_LIMIT]
    total_bytes = sum(size for _, _, size in top) or 1

    bar_x = 22
    bar_y = 22
    bar_w = width - 44
    bar_h = 10

    # Build stacked progress bar segments
    bar_segments = []
    cur_x = float(bar_x)
    for idx, (name, color, size) in enumerate(top):
        seg_w = bar_w * (size / total_bytes)
        if idx == len(top) - 1:
            seg_w = max(0.0, (bar_x + bar_w) - cur_x)
        bar_segments.append(
            f'    <rect x="{cur_x:.2f}" y="{bar_y}" width="{seg_w:.2f}" height="{bar_h}" fill="{html.escape(color)}"/>'
        )
        cur_x += seg_w

    # 2-column legend (up to 4 rows x 2 cols = 8 languages)
    legend_items = []
    col_x = [22, 214]
    start_y = 58
    row_step = 26
    for idx, (name, color, size) in enumerate(top):
        col = idx % 2
        row = idx // 2
        x = col_x[col]
        y = start_y + row * row_step
        pct = 100.0 * size / total_bytes
        display_name = name if len(name) <= 16 else name[:15] + "…"
        legend_items.append(
            f'  <g transform="translate({x}, {y})">\n'
            f'    <circle cx="5" cy="-4" r="4.5" fill="{html.escape(color)}" stroke="rgba(31,35,40,0.2)" stroke-width="0.7"/>\n'
            f'    <text x="15" y="0" class="lang-name">{html.escape(display_name)}</text>\n'
            f'    <text x="172" y="0" text-anchor="end" class="lang-pct">{pct:.1f}%</text>\n'
            f'  </g>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Top Languages">
  <title>Top Languages</title>
  <defs>
    <linearGradient id="langsBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#b5f4b8"/>
      <stop offset="50%" stop-color="#b4f5fb"/>
      <stop offset="100%" stop-color="#dfbbfb"/>
    </linearGradient>
    <clipPath id="barClip">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="5"/>
    </clipPath>
  </defs>
  <style>
    .lang-name {{
      font: 600 12px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: #1f2328;
    }}
    .lang-pct {{
      font: 500 11.5px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: #3d444d;
      font-variant-numeric: tabular-nums;
    }}
  </style>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="8" fill="url(#langsBg)" stroke="rgba(31,35,40,0.12)"/>
  <g clip-path="url(#barClip)">
    <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" fill="rgba(255,255,255,0.5)"/>
{chr(10).join(bar_segments)}
  </g>
  <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="5" fill="none" stroke="rgba(31,35,40,0.12)"/>
{chr(10).join(legend_items)}
</svg>
"""


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("Error: GITHUB_TOKEN environment variable is required.", file=sys.stderr)
        return 1

    username = os.environ.get("GITHUB_USERNAME", DEFAULT_USERNAME)
    repo_root = Path(__file__).resolve().parent.parent
    out_dir = repo_root / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = fetch_user_summary(token, username)
    created_year = int(summary["createdAt"][:4])
    total_commits = fetch_all_time_commits(token, username, created_year)
    total_stars, _total_forks, ranked_langs = fetch_repos_and_languages(token, username)

    stats_svg = render_stats_svg(
        stars=total_stars,
        commits=total_commits,
        prs=int(summary["pullRequests"]["totalCount"]),
        issues=int(summary["issues"]["totalCount"]),
        contributed=int(summary["repositoriesContributedTo"]["totalCount"]),
    )
    langs_svg = render_top_langs_svg(
        ranked_langs=ranked_langs,
    )

    (out_dir / "stats.svg").write_text(stats_svg, encoding="utf-8")
    (out_dir / "top-langs.svg").write_text(langs_svg, encoding="utf-8")

    print(
        f"Generated stats.svg & top-langs.svg for {username}: "
        f"stars={total_stars}, commits={total_commits}, "
        f"prs={summary['pullRequests']['totalCount']}, "
        f"issues={summary['issues']['totalCount']}, "
        f"contributed={summary['repositoriesContributedTo']['totalCount']}, "
        f"top_langs={[name for name, _, _ in ranked_langs[:TOP_LANG_LIMIT]]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
